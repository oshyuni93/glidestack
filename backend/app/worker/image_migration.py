import hashlib
import json
import math
import os
import shutil
import tarfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_staging_download_token
from app.models.entities import ImageMigrationJob, utc_now_iso
from app.services.runtime_settings import sync_runtime_settings_from_db
from app.worker.conversion.qemu_img import convert_image_to_qcow2, inspect_image
from app.worker.harvester.client import HarvesterAdapter, sanitize_k8s_name

SUPPORTED_IMAGE_FORMATS = {"vhdx", "vhd", "vmdk", "ova", "qcow2", "raw"}


def detect_image_format(filename: str) -> str:
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext in SUPPORTED_IMAGE_FORMATS:
        return ext
    raise ValueError(
        f"지원하지 않는 파일 형식입니다: '{filename}'. 지원 형식: {', '.join(sorted(SUPPORTED_IMAGE_FORMATS))}"
    )


def extract_ova_disks(ova_path: str, extract_dir: str) -> Tuple[List[str], Dict[str, Any]]:
    """
    Safely extract disk files (.vmdk / .vhdx / .vhd / .qcow2 / .raw) from an OVA tar archive
    with path-traversal protection and parse optional OVF hardware metadata (CPU / memory).
    """
    os.makedirs(extract_dir, exist_ok=True)
    real_extract = os.path.realpath(extract_dir)
    extracted_disks: List[str] = []
    ovf_meta: Dict[str, Any] = {}

    with tarfile.open(ova_path, "r:*") as tf:
        members = tf.getmembers()
        for member in members:
            if not member.isfile():
                continue
            member_name = member.name.replace("\\", "/")
            base_name = os.path.basename(member_name)
            if not base_name or base_name.startswith("._"):
                continue
            ext = Path(base_name).suffix.lower().lstrip(".")
            if ext not in ("vmdk", "vhdx", "vhd", "qcow2", "raw", "ovf"):
                continue
            dest = os.path.realpath(os.path.join(real_extract, base_name))
            if not dest.startswith(real_extract + os.sep):
                raise RuntimeError(f"Unsafe path detected inside OVA archive: {member.name}")
            src_fp = tf.extractfile(member)
            if src_fp is None:
                continue
            with src_fp, open(dest, "wb") as out_fp:
                shutil.copyfileobj(src_fp, out_fp, length=8 * 1024 * 1024)
            if ext == "ovf":
                try:
                    ovf_meta = _parse_ovf_metadata(dest)
                except Exception:
                    ovf_meta = {}
            else:
                extracted_disks.append(dest)

    # Sort deterministically (disk1/disk0 first)
    extracted_disks.sort(key=lambda p: os.path.basename(p).lower())
    if not extracted_disks:
        raise RuntimeError(f"OVA 아카이브('{os.path.basename(ova_path)}') 내부에서 디스크 파일(.vmdk 등)을 찾을 수 없습니다.")
    return extracted_disks, ovf_meta


def _parse_ovf_metadata(ovf_path: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    tree = ET.parse(ovf_path)
    root = tree.getroot()
    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if tag == "Item":
            res_type = None
            virt_qty = None
            for child in elem:
                ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if ctag == "ResourceType" and child.text:
                    res_type = child.text.strip()
                elif ctag == "VirtualQuantity" and child.text:
                    virt_qty = child.text.strip()
            if res_type == "3" and virt_qty and virt_qty.isdigit():
                meta["ovf_cpu"] = int(virt_qty)
            elif res_type == "4" and virt_qty and virt_qty.isdigit():
                meta["ovf_memory_mib"] = int(virt_qty)
    return meta


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _update_job_progress(
    db,
    job: ImageMigrationJob,
    *,
    stage: str,
    progress: float,
    message: str,
    speed_mbps: float = 0.0,
) -> None:
    job.current_stage = stage
    job.progress = round(min(100.0, max(0.0, float(progress))), 1)
    job.speed_mbps = round(max(0.0, float(speed_mbps)), 2)
    job.stage_message = message
    job.updated_at = utc_now_iso()
    db.commit()


def execute_image_migration_job(job_id: str) -> Dict[str, Any]:
    """
    Execute standalone VHDX / VMDK / OVA -> QCOW2 -> Infinitystack Image Registration -> Auto VM Creation pipeline.
    """
    sync_runtime_settings_from_db()
    db = SessionLocal()
    try:
        job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
        if not job:
            return {"error": f"ImageMigrationJob '{job_id}' not found"}

        job.state = "RUNNING"
        job.error_message = ""
        _update_job_progress(db, job, stage="EXTRACTING", progress=2.0, message="입력 이미지 파일 검증 중...")

        src_path = job.source_path
        if not src_path or not os.path.isfile(src_path):
            raise RuntimeError(f"SOURCE_FILE_MISSING: 입력 파일을 찾을 수 없습니다: {src_path}")

        work_dir = os.path.join(settings.staging_storage_path, job.id)
        os.makedirs(work_dir, exist_ok=True)
        fmt = (job.source_format or detect_image_format(job.source_filename)).lower()

        # 1. Extract OVA if needed
        disk_inputs: List[Tuple[str, str]] = []  # (path, detected_format)
        ovf_meta: Dict[str, Any] = {}
        if fmt == "ova":
            _update_job_progress(
                db,
                job,
                stage="EXTRACTING",
                progress=5.0,
                message=f"OVA 아카이브('{job.source_filename}')에서 VMDK 디스크 추출 중...",
            )
            extract_dir = os.path.join(work_dir, "ova_extracted")
            extracted_files, ovf_meta = extract_ova_disks(src_path, extract_dir)
            for ef in extracted_files:
                disk_inputs.append((ef, detect_image_format(ef)))
            _update_job_progress(
                db,
                job,
                stage="EXTRACTING",
                progress=15.0,
                message=f"OVA 추출 완료 ({len(disk_inputs)}개 디스크 발견)",
            )
        else:
            disk_inputs.append((src_path, fmt))

        # 2. Convert each disk to QCOW2 (or verify if already QCOW2)
        converted_disks: List[Dict[str, Any]] = []
        total_disks = max(1, len(disk_inputs))
        max_vm_vol_gib = max(20, int(settings.max_vm_volume_gib or 500))

        for idx, (in_path, in_fmt) in enumerate(disk_inputs):
            disk_label = f"[{idx + 1}/{total_disks}] {os.path.basename(in_path)}"
            qcow2_fname = f"{job.id}-disk{idx + 1}.qcow2"
            qcow2_path = os.path.join(work_dir, qcow2_fname)

            base_pct = 15.0 + (idx / total_disks) * 45.0
            span_pct = 45.0 / total_disks

            last_emit_ts = [0.0]

            def _on_conv_progress(done_b: int, tot_b: int, spd: float, sub: str) -> None:
                now = time.monotonic()
                if now - last_emit_ts[0] < 1.5 and done_b < tot_b:
                    return
                last_emit_ts[0] = now
                frac = min(1.0, max(0.0, done_b / max(1, tot_b)))
                pct = base_pct + frac * span_pct
                _update_job_progress(
                    db,
                    job,
                    stage="CONVERTING",
                    progress=pct,
                    speed_mbps=spd,
                    message=f"{disk_label} → QCOW2 변환 중 ({frac * 100:.1f}% · {spd:.1f} MB/s)",
                )

            _update_job_progress(
                db,
                job,
                stage="CONVERTING",
                progress=base_pct,
                message=f"{disk_label} → QCOW2 변환 시작 (입력 포맷: {in_fmt.upper()})",
            )

            qemu_fmt = "vpc" if in_fmt == "vhd" else in_fmt
            if in_fmt == "qcow2":
                # Copy/link into job work dir so signed staging download URL works cleanly
                if os.path.realpath(in_path) != os.path.realpath(qcow2_path):
                    try:
                        os.link(in_path, qcow2_path)
                    except OSError:
                        shutil.copy2(in_path, qcow2_path)
                info = inspect_image(qcow2_path) or {}
                vsize = int(info.get("virtual-size") or os.path.getsize(qcow2_path))
                asize = os.path.getsize(qcow2_path)
                conv_res = {
                    "qcow2_path": qcow2_path,
                    "virtual_size_bytes": vsize,
                    "actual_size_bytes": asize,
                    "checksum": _sha256_file(qcow2_path),
                    "source_format": "qcow2",
                }
            else:
                info = inspect_image(in_path) or {}
                vsize_hint = int(info.get("virtual-size") or os.path.getsize(in_path))
                conv_res = convert_image_to_qcow2(
                    source_image_path=in_path,
                    target_qcow2_path=qcow2_path,
                    source_format=qemu_fmt,
                    virtual_size_bytes=vsize_hint,
                    snapshot_verified=True,
                    job_id=job.id,
                    progress_callback=_on_conv_progress,
                )

            # Determine capped target volume size (<= max_vm_volume_gib, default 500 GiB)
            vsize_gib = max(1, math.ceil((conv_res.get("virtual_size_bytes") or 0) / (1024 ** 3)))
            asize_gib = max(1, math.ceil((conv_res.get("actual_size_bytes") or 0) / (1024 ** 3)))
            if idx == 0 and int(job.target_volume_gib or 0) > 0:
                vol_gib = max(10, min(int(job.target_volume_gib), max_vm_vol_gib))
            elif vsize_gib <= max_vm_vol_gib:
                vol_gib = max(10, vsize_gib)
            else:
                vol_gib = max(20, min(max(asize_gib + 20, int(math.ceil(asize_gib * 1.25))), max_vm_vol_gib))

            converted_disks.append(
                {
                    "index": idx + 1,
                    "qcow2_path": qcow2_path,
                    "qcow2_fname": qcow2_fname,
                    "checksum": conv_res["checksum"],
                    "virtual_size_bytes": int(conv_res.get("virtual_size_bytes") or 0),
                    "actual_size_bytes": int(conv_res.get("actual_size_bytes") or 0),
                    "target_volume_gib": vol_gib,
                }
            )

        job.qcow2_paths = [d["qcow2_path"] for d in converted_disks]
        db.commit()

        # 3. Register QCOW2 image(s) on Infinitystack Harvester (prefer fast URL Download when configured)
        harvester = HarvesterAdapter.for_cluster(db, cluster_id=job.cluster_id)
        ns = job.namespace or settings.harvester_namespace or "default"
        vm_slug = sanitize_k8s_name(job.vm_name or job.name)[:36]
        registered_images: List[str] = []
        image_scs: List[str] = []
        disk_sizes_gib: List[int] = []

        for idx, cd in enumerate(converted_disks):
            h_img_name = sanitize_k8s_name(f"img-{vm_slug}-{job.id[-4:]}-d{idx + 1}")
            tok = create_staging_download_token(job.id, cd["qcow2_fname"])
            staging_url = f"{settings.staging_base_url.rstrip('/')}/{job.id}/{cd['qcow2_fname']}?token={tok}"

            base_pct = 60.0 + (idx / total_disks) * 25.0
            span_pct = 25.0 / total_disks
            last_reg_ts = [0.0]

            def _on_reg_progress(done_b: int, tot_b: int, spd: float, sub: str) -> None:
                now = time.monotonic()
                if now - last_reg_ts[0] < 1.5 and done_b < tot_b:
                    return
                last_reg_ts[0] = now
                frac = min(1.0, max(0.0, done_b / max(1, tot_b)))
                pct = base_pct + frac * span_pct
                _update_job_progress(
                    db,
                    job,
                    stage="REGISTERING_IMAGE",
                    progress=pct,
                    speed_mbps=spd,
                    message=f"[{idx + 1}/{total_disks}] Infinitystack 이미지 '{h_img_name}' 등록 중 ({frac * 100:.1f}%)",
                )

            _update_job_progress(
                db,
                job,
                stage="REGISTERING_IMAGE",
                progress=base_pct,
                message=f"[{idx + 1}/{total_disks}] Infinitystack QCOW2 이미지 '{h_img_name}' 등록 시작 (mode={settings.harvester_image_import_mode})",
            )
            reg_res = harvester.register_virtual_machine_image(
                image_name=h_img_name,
                namespace=ns,
                staging_url=staging_url,
                checksum=cd["checksum"],
                description=f"GlideStack Image Migration ({job.source_filename}, disk {idx + 1})",
                job_id=job.id,
                disk_id=f"img-disk-{idx + 1}",
                image_stage="final",
                local_file_path=cd["qcow2_path"],
                upload_mode=settings.harvester_image_import_mode,
                progress_callback=_on_reg_progress,
            )
            registered_images.append(h_img_name)
            image_scs.append((((reg_res.get("manifest") or {}).get("status") or {}).get("storageClassName") or ""))
            disk_sizes_gib.append(cd["target_volume_gib"])

        job.harvester_image_names = registered_images
        db.commit()

        # 4. Auto-provision VirtualMachine on Infinitystack Harvester
        if job.auto_create_vm:
            vm_name = sanitize_k8s_name(job.vm_name or f"vm-{job.id[-6:]}")
            _update_job_progress(
                db,
                job,
                stage="PROVISIONING_VM",
                progress=88.0,
                message=f"Infinitystack 가상머신 '{vm_name}' 자동 생성 중 ({job.cpu}C / {job.memory_gib}GiB / 볼륨 {disk_sizes_gib} GiB)...",
            )
            prov_res = harvester.provision_virtual_machine(
                vm_name=vm_name,
                namespace=ns,
                cpu_cores=int(job.cpu or 4),
                memory_gib=int(job.memory_gib or 8),
                firmware=(job.firmware or "UEFI").upper(),
                disk_bus=job.disk_bus or "virtio",
                nic_model=job.nic_model or "virtio",
                os_type=job.os_type or "Linux",
                image_names=registered_images,
                network_isolated=False,
                job_id=job.id,
                disk_sizes_gib=disk_sizes_gib,
                storage_class=job.storage_class or settings.default_storage_class,
                vm_stage="final",
                network_name=job.network_name or "management",
                ssh_key_names=list(job.ssh_key_names or []),
                image_storage_classes=image_scs,
                virtio_container_disk_image=(
                    job.virtio_container_disk_image
                    if (job.os_type or "").lower() == "windows"
                    else None
                ),
            )
            job.harvester_vm_name = prov_res.get("vm_name") or vm_name
            if prov_res.get("manifest"):
                job.vm_manifest_yaml = json.dumps(prov_res["manifest"], indent=2)

        # 5. Reclaim staging artifacts automatically if enabled
        freed_bytes = 0
        if settings.staging_auto_cleanup_intermediates:
            if os.path.isdir(work_dir):
                for dp, _dn, fns in os.walk(work_dir):
                    for fn in fns:
                        try:
                            freed_bytes += os.path.getsize(os.path.join(dp, fn))
                        except OSError:
                            pass
                shutil.rmtree(work_dir, ignore_errors=True)
            # Also clean browser-uploaded source file under staging/uploads/
            uploads_root = os.path.realpath(os.path.join(settings.staging_storage_path, "uploads"))
            if job.input_mode == "upload" and os.path.realpath(src_path).startswith(uploads_root + os.sep):
                try:
                    freed_bytes += os.path.getsize(src_path)
                    os.remove(src_path)
                except OSError:
                    pass

        job.state = "COMPLETED"
        job.completed_at = utc_now_iso()
        job.metrics = {
            **(job.metrics or {}),
            "ovf_metadata": ovf_meta,
            "converted_disks": [
                {
                    "index": d["index"],
                    "virtual_size_bytes": d["virtual_size_bytes"],
                    "actual_size_bytes": d["actual_size_bytes"],
                    "target_volume_gib": d["target_volume_gib"],
                    "checksum": d["checksum"],
                }
                for d in converted_disks
            ],
            "reclaimed_staging_bytes": freed_bytes,
            "import_mode": settings.harvester_image_import_mode,
        }
        done_msg = (
            f"QCOW2 변환({len(registered_images)}개) · Infinitystack 이미지 등록 및 VM '{job.harvester_vm_name}' 생성 완료"
            if job.auto_create_vm
            else f"QCOW2 변환({len(registered_images)}개) 및 Infinitystack 이미지 등록 완료"
        )
        _update_job_progress(db, job, stage="COMPLETED", progress=100.0, message=done_msg)
        return {"status": "COMPLETED", "job_id": job.id, "vm_name": job.harvester_vm_name}

    except Exception as exc:
        try:
            job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
            if job:
                job.state = "FAILED"
                job.current_stage = "FAILED"
                job.error_message = str(exc)
                job.stage_message = f"오류 발생: {str(exc)[:300]}"
                job.updated_at = utc_now_iso()
                db.commit()
        except Exception:
            db.rollback()
        return {"status": "FAILED", "job_id": job_id, "error": str(exc)}
    finally:
        db.close()
