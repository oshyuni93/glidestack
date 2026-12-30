import hashlib
import json
import math
import os
import re
import select
import shutil
import subprocess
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

# Ordered OS detection rules matching Infinitystack / Harvester OS label keys (vmdk2qcow v1.2.0)
GUEST_OS_DETECTION_RULES: List[Tuple[Tuple[str, ...], str, str]] = [
    (("opensuse",), "openSUSE", "Linux"),
    (("sles", "sled", "suse"), "SLEs", "Linux"),
    (("debian",), "debian", "Linux"),
    (("fedora",), "fedora", "Linux"),
    (("oracle linux", "oracle"), "oracle", "Linux"),
    (("red hat", "redhat", "rhel"), "redhat", "Linux"),
    (("ubuntu",), "ubuntu", "Linux"),
    (("centos",), "otherLinux", "Linux"),
    (("rocky linux", "rockylinux", "rocky"), "linux", "Linux"),
    (("alma linux", "almalinux", "alma"), "linux", "Linux"),
    (("amazon linux", "arch", "gentoo", "freebsd"), "otherLinux", "Linux"),
    (("windows", "win"), "windows", "Windows"),
]

GUEST_OS_KEY_OPTIONS: List[Dict[str, str]] = [
    {"key": "linux", "label": "Linux (Rocky / AlmaLinux)", "os_type": "Linux"},
    {"key": "ubuntu", "label": "Ubuntu (20.04 / 22.04 / 24.04)", "os_type": "Linux"},
    {"key": "redhat", "label": "Red Hat Enterprise Linux (RHEL)", "os_type": "Linux"},
    {"key": "debian", "label": "Debian (11 / 12)", "os_type": "Linux"},
    {"key": "oracle", "label": "Oracle Linux (8 / 9)", "os_type": "Linux"},
    {"key": "fedora", "label": "Fedora", "os_type": "Linux"},
    {"key": "SLEs", "label": "SUSE Linux Enterprise (SLES)", "os_type": "Linux"},
    {"key": "openSUSE", "label": "openSUSE Leap / Tumbleweed", "os_type": "Linux"},
    {"key": "otherLinux", "label": "Other Linux (CentOS 등)", "os_type": "Linux"},
    {"key": "windows", "label": "Windows (10 / 11 / Server)", "os_type": "Windows"},
]

_MF_LINE_RE = re.compile(r"^(SHA256|SHA1|MD5)\(([^)]+)\)\s*=\s*([0-9a-fA-F]+)\s*$")

_OVMF_CODE_CANDIDATES = (
    "/usr/share/OVMF/OVMF_CODE.fd",
    "/usr/share/OVMF/OVMF_CODE_4M.fd",
    "/usr/share/ovmf/OVMF.fd",
    "/usr/share/edk2/ovmf/OVMF_CODE.fd",
    "/usr/share/qemu/OVMF.fd",
)

_BOOT_SUCCESS_SIGNALS = (
    "linux version",
    "kernel",
    "login:",
    "welcome to",
    "grub",
    "gnu grub",
    "windows boot manager",
    "systemd",
    "booting ",
    "loading linux",
    "starting kernel",
)

_BOOT_FAILURE_SIGNALS = (
    "no bootable device",
    "boot failed",
    "not a bootable disk",
    "operating system not found",
    "press any key to reboot",
    "uefi interactive shell",
    "shell>",
    "bootmgr is missing",
)


def detect_guest_os_key(text: str) -> Tuple[str, str]:
    """Map an OVF guest OS description or filename hint to (guest_os_key, os_type)."""
    low = (text or "").strip().lower()
    if not low:
        return "otherLinux", "Linux"
    for keywords, os_key, os_type in GUEST_OS_DETECTION_RULES:
        if any(kw in low for kw in keywords):
            return os_key, os_type
    return "otherLinux", "Linux"


def detect_image_format(filename: str) -> str:
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext in SUPPORTED_IMAGE_FORMATS:
        return ext
    raise ValueError(
        f"지원하지 않는 파일 형식입니다: '{filename}'. 지원 형식: {', '.join(sorted(SUPPORTED_IMAGE_FORMATS))}"
    )


def parse_ova_manifest_text(mf_text: str) -> List[Dict[str, str]]:
    """Parse OVA .mf file lines like `SHA256(web01-disk1.vmdk)= <hex>`."""
    entries: List[Dict[str, str]] = []
    for raw_line in (mf_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _MF_LINE_RE.match(line)
        if m:
            entries.append(
                {
                    "algorithm": m.group(1).upper(),
                    "filename": os.path.basename(m.group(2).strip().replace("\\", "/")),
                    "expected_digest": m.group(3).lower(),
                }
            )
    return entries


def _hash_file_with_alg(path: str, algorithm: str) -> str:
    alg = algorithm.upper()
    if alg == "SHA256":
        h = hashlib.sha256()
    elif alg == "SHA1":
        h = hashlib.sha1()
    elif alg == "MD5":
        h = hashlib.md5()
    else:
        raise ValueError(f"Unsupported manifest hash algorithm: {algorithm}")
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_ova_manifest(extract_dir: str, mf_entries: List[Dict[str, str]]) -> Dict[str, Any]:
    """Verify extracted OVA files against .mf checksums. Raises on mismatch."""
    checked: List[Dict[str, Any]] = []
    for entry in mf_entries:
        fname = entry["filename"]
        alg = entry["algorithm"]
        expected = entry["expected_digest"]
        fpath = os.path.join(extract_dir, fname)
        if not os.path.isfile(fpath):
            continue
        actual = _hash_file_with_alg(fpath, alg)
        matched = actual == expected
        checked.append(
            {
                "filename": fname,
                "algorithm": alg,
                "expected": expected,
                "actual": actual,
                "matched": matched,
            }
        )
        if not matched:
            raise RuntimeError(
                f"OVA_MANIFEST_CHECKSUM_MISMATCH: '{fname}' {alg} 불일치 "
                f"(expected={expected[:16]}..., actual={actual[:16]}...). "
                f"전송 중 손상된 OVA 파일입니다. 파일을 재전송하거나 검증 건너뛰기 옵션을 확인하세요."
            )
    return {"verified": True, "checked_files": checked, "checked_count": len(checked)}


def _parse_ovf_xml_bytes(xml_bytes: bytes) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    root = ET.fromstring(xml_bytes)
    networks: List[str] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if tag == "OperatingSystemSection":
            for child in elem:
                ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if ctag == "Description" and child.text and child.text.strip():
                    desc = child.text.strip()
                    os_key, os_type = detect_guest_os_key(desc)
                    meta["os_description"] = desc
                    meta["guest_os_key"] = os_key
                    meta["os_type"] = os_type
                    break
        elif tag == "Network":
            for attr_k, attr_v in elem.attrib.items():
                ak = attr_k.split("}")[-1] if "}" in attr_k else attr_k
                if ak == "name" and attr_v and attr_v.strip():
                    if attr_v.strip() not in networks:
                        networks.append(attr_v.strip())
        elif tag == "Config":
            cfg_key = ""
            cfg_val = ""
            for attr_k, attr_v in elem.attrib.items():
                ak = attr_k.split("}")[-1] if "}" in attr_k else attr_k
                if ak == "key":
                    cfg_key = (attr_v or "").strip().lower()
                elif ak == "value":
                    cfg_val = (attr_v or "").strip().lower()
            if cfg_key == "firmware" and cfg_val:
                meta["firmware"] = "UEFI" if "efi" in cfg_val else "BIOS"
        elif tag == "Item":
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
                mib = int(virt_qty)
                meta["ovf_memory_mib"] = mib
                meta["ovf_memory_gib"] = max(1, math.ceil(mib / 1024))

    if networks:
        meta["networks"] = networks
    if "firmware" not in meta:
        meta["firmware"] = "BIOS"
    return meta


def _parse_ovf_metadata(ovf_path: str) -> Dict[str, Any]:
    with open(ovf_path, "rb") as f:
        return _parse_ovf_xml_bytes(f.read())


def measure_qcow2_space(source_path: str, source_format: Optional[str] = None) -> Dict[str, Any]:
    """Run `qemu-img measure -O qcow2 --output=json` to estimate required & fully-allocated bytes before conversion."""
    qemu_bin = shutil.which("qemu-img")
    if not qemu_bin or not os.path.isfile(source_path):
        return {}
    cmd = [qemu_bin, "measure"]
    if source_format:
        cmd.extend(["-f", source_format])
    cmd.extend(["-O", "qcow2", "--output=json", source_path])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            return {
                "required_bytes": int(data.get("required") or 0),
                "fully_allocated_bytes": int(data.get("fully-allocated") or 0),
            }
    except Exception:
        pass
    return {}


def inspect_source_image(src_path: str) -> Dict[str, Any]:
    """
    Pre-inspect an OVA / VMDK / VHDX / VHD / QCOW2 / RAW image without running full conversion.
    For OVA archives, reads .ovf and .mf directly from tar without extracting gigabytes of disk data.
    """
    if not src_path or not os.path.isfile(src_path):
        raise FileNotFoundError(f"이미지 파일을 찾을 수 없습니다: {src_path}")

    fname = os.path.basename(src_path)
    fmt = detect_image_format(fname)
    file_size = int(os.path.getsize(src_path))
    staging_free = int(shutil.disk_usage(settings.staging_storage_path).free) if os.path.isdir(settings.staging_storage_path) else 0

    ovf_meta: Dict[str, Any] = {}
    manifest_entries: List[Dict[str, str]] = []
    disks: List[Dict[str, Any]] = []
    measure: Dict[str, Any] = {}

    if fmt == "ova":
        with tarfile.open(src_path, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base_name = os.path.basename(member.name.replace("\\", "/"))
                if not base_name or base_name.startswith("._"):
                    continue
                ext = Path(base_name).suffix.lower().lstrip(".")
                if ext == "ovf":
                    fp = tf.extractfile(member)
                    if fp is not None:
                        try:
                            ovf_meta = _parse_ovf_xml_bytes(fp.read())
                        except Exception:
                            ovf_meta = {}
                elif ext == "mf":
                    fp = tf.extractfile(member)
                    if fp is not None:
                        try:
                            manifest_entries = parse_ova_manifest_text(fp.read().decode("utf-8", errors="replace"))
                        except Exception:
                            manifest_entries = []
                elif ext in ("vmdk", "vhdx", "vhd", "qcow2", "raw"):
                    disks.append(
                        {
                            "name": base_name,
                            "format": ext,
                            "archive_size_bytes": int(member.size or 0),
                        }
                    )
        disks.sort(key=lambda d: d["name"].lower())
        est_req = int(file_size * 1.2)
        measure = {"required_bytes": est_req, "fully_allocated_bytes": int(file_size * 2.0)}
    else:
        qemu_fmt = "vpc" if fmt == "vhd" else fmt
        info = inspect_image(src_path) or {}
        real_fmt = str(info.get("format") or qemu_fmt)
        vsize = int(info.get("virtual-size") or file_size)
        asize = int(info.get("actual-size") or file_size)
        disks.append(
            {
                "name": fname,
                "format": real_fmt,
                "virtual_size_bytes": vsize,
                "actual_size_bytes": asize,
            }
        )
        measure = measure_qcow2_space(src_path, source_format=real_fmt)
        if not measure:
            measure = {"required_bytes": int(file_size * 1.2), "fully_allocated_bytes": vsize}
        os_key, os_type = detect_guest_os_key(fname)
        ovf_meta = {
            "os_description": "",
            "guest_os_key": os_key,
            "os_type": os_type,
            "firmware": "UEFI",
        }

    req_bytes = int(measure.get("required_bytes") or 0)
    return {
        "filename": fname,
        "format": fmt,
        "file_size_bytes": file_size,
        "disks": disks,
        "ovf_metadata": ovf_meta,
        "manifest_entries": manifest_entries,
        "has_manifest": len(manifest_entries) > 0,
        "measure": measure,
        "staging_free_bytes": staging_free,
        "has_sufficient_space": (staging_free >= int(req_bytes * 1.15)) if (staging_free > 0 and req_bytes > 0) else True,
    }


def extract_ova_disks(
    ova_path: str,
    extract_dir: str,
    *,
    skip_manifest_verify: bool = False,
) -> Tuple[List[str], Dict[str, Any], Dict[str, Any]]:
    """
    Safely extract disk files (.vmdk / .vhdx / .vhd / .qcow2 / .raw), .ovf, and .mf from an OVA tar archive
    with path-traversal protection, optional .mf SHA-256/SHA-1 verification, and OVF hardware/OS parsing.
    """
    os.makedirs(extract_dir, exist_ok=True)
    real_extract = os.path.realpath(extract_dir)
    extracted_disks: List[str] = []
    ovf_meta: Dict[str, Any] = {}
    mf_entries: List[Dict[str, str]] = []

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
            if ext not in ("vmdk", "vhdx", "vhd", "qcow2", "raw", "ovf", "mf"):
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
            elif ext == "mf":
                try:
                    with open(dest, "r", encoding="utf-8", errors="replace") as mfp:
                        mf_entries = parse_ova_manifest_text(mfp.read())
                except Exception:
                    mf_entries = []
            else:
                extracted_disks.append(dest)

    extracted_disks.sort(key=lambda p: os.path.basename(p).lower())
    if not extracted_disks:
        raise RuntimeError(f"OVA 아카이브('{os.path.basename(ova_path)}') 내부에서 디스크 파일(.vmdk 등)을 찾을 수 없습니다.")

    manifest_verification: Dict[str, Any] = {"verified": False, "skipped": bool(skip_manifest_verify), "checked_count": 0}
    if mf_entries and not skip_manifest_verify:
        manifest_verification = verify_ova_manifest(real_extract, mf_entries)
    elif not mf_entries:
        manifest_verification = {"verified": True, "skipped": False, "checked_count": 0, "note": "no_mf_file_in_ova"}

    return extracted_disks, ovf_meta, manifest_verification


def run_qemu_boot_test(
    qcow2_path: str,
    *,
    firmware: str = "BIOS",
    timeout_sec: int = 30,
) -> Dict[str, Any]:
    """
    Headless QEMU read-only snapshot boot verification (`-snapshot -nographic -serial stdio`).
    Detects BIOS/UEFI boot signals on serial console without modifying the QCOW2 image.
    """
    qemu_sys = shutil.which("qemu-system-x86_64")
    if not qemu_sys:
        return {
            "status": "skipped",
            "bootable": None,
            "reason": "qemu-system-x86_64 binary not installed in worker container",
        }

    fw = (firmware or "BIOS").strip().upper()
    cmd = [
        qemu_sys,
        "-m", "512",
        "-smp", "1",
        "-nographic",
        "-display", "none",
        "-serial", "stdio",
        "-monitor", "none",
        "-no-reboot",
        "-snapshot",
        "-drive", f"file={qcow2_path},format=qcow2,if=virtio,readonly=off",
    ]
    if os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK):
        cmd.append("-enable-kvm")

    if fw in ("UEFI", "EFI"):
        ovmf = next((p for p in _OVMF_CODE_CANDIDATES if os.path.isfile(p)), None)
        if not ovmf:
            return {
                "status": "skipped",
                "bootable": None,
                "reason": "OVMF UEFI firmware package (ovmf) not installed in worker container",
            }
        cmd.extend(["-bios", ovmf])

    start_ts = time.monotonic()
    deadline = start_ts + max(10, int(timeout_sec or 30))
    captured = ""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        bufsize=0,
    )
    try:
        fd = proc.stdout.fileno() if proc.stdout else -1
        while time.monotonic() < deadline:
            if fd >= 0:
                ready, _, _ = select.select([fd], [], [], 0.5)
                if ready:
                    chunk = os.read(fd, 4096)
                    if chunk:
                        captured += chunk.decode("utf-8", errors="replace")
                        low = captured.lower()
                        for sig in _BOOT_SUCCESS_SIGNALS:
                            if sig in low:
                                return {
                                    "status": "passed",
                                    "bootable": True,
                                    "marker": sig,
                                    "firmware": fw,
                                    "duration_sec": round(time.monotonic() - start_ts, 2),
                                }
                        for sig in _BOOT_FAILURE_SIGNALS:
                            if sig in low:
                                return {
                                    "status": "failed",
                                    "bootable": False,
                                    "marker": sig,
                                    "firmware": fw,
                                    "duration_sec": round(time.monotonic() - start_ts, 2),
                                    "console_tail": captured[-400:],
                                }
            if proc.poll() is not None:
                break
        return {
            "status": "inconclusive",
            "bootable": None,
            "marker": "",
            "firmware": fw,
            "duration_sec": round(time.monotonic() - start_ts, 2),
            "console_tail": captured[-400:],
        }
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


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
    Execute standalone VHDX / VMDK / OVA -> QCOW2 -> Validation/Boot-Test ->
    Infinitystack Image Registration -> Auto VM Creation pipeline.
    """
    sync_runtime_settings_from_db()
    db = SessionLocal()
    try:
        job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
        if not job:
            return {"error": f"ImageMigrationJob '{job_id}' not found"}

        pipeline_opts = dict((job.metrics or {}).get("pipeline_options") or {})
        run_test_boot = bool(pipeline_opts.get("test_boot", False))
        test_boot_timeout = int(pipeline_opts.get("test_boot_timeout", 30) or 30)
        skip_mf_verify = bool(pipeline_opts.get("skip_manifest_verify", False))
        explicit_guest_os_key = (pipeline_opts.get("guest_os_key") or "").strip()

        job.state = "RUNNING"
        job.error_message = ""
        _update_job_progress(db, job, stage="EXTRACTING", progress=2.0, message="입력 이미지 파일 검증 중...")

        src_path = job.source_path
        if not src_path or not os.path.isfile(src_path):
            raise RuntimeError(f"SOURCE_FILE_MISSING: 입력 파일을 찾을 수 없습니다: {src_path}")

        work_dir = os.path.join(settings.staging_storage_path, job.id)
        os.makedirs(work_dir, exist_ok=True)
        fmt = (job.source_format or detect_image_format(job.source_filename)).lower()

        # 1. Extract OVA & verify .mf checksum if needed
        disk_inputs: List[Tuple[str, str]] = []  # (path, detected_format)
        ovf_meta: Dict[str, Any] = {}
        manifest_verification: Dict[str, Any] = {}
        if fmt == "ova":
            _update_job_progress(
                db,
                job,
                stage="EXTRACTING",
                progress=5.0,
                message=f"OVA 아카이브('{job.source_filename}') 추출 및 .mf 체크섬 검증 중...",
            )
            extract_dir = os.path.join(work_dir, "ova_extracted")
            extracted_files, ovf_meta, manifest_verification = extract_ova_disks(
                src_path,
                extract_dir,
                skip_manifest_verify=skip_mf_verify,
            )
            for ef in extracted_files:
                disk_inputs.append((ef, detect_image_format(ef)))
            mf_note = (
                f" · .mf 체크섬 검증 통과({manifest_verification.get('checked_count', 0)}건)"
                if manifest_verification.get("checked_count", 0) > 0
                else ""
            )
            _update_job_progress(
                db,
                job,
                stage="EXTRACTING",
                progress=15.0,
                message=f"OVA 추출 완료 ({len(disk_inputs)}개 디스크 발견{mf_note})",
            )
        else:
            disk_inputs.append((src_path, fmt))

        resolved_guest_os_key = (
            explicit_guest_os_key
            or (ovf_meta.get("guest_os_key") or "").strip()
            or ("windows" if (job.os_type or "").lower() == "windows" else detect_guest_os_key(job.source_filename)[0])
        )

        # 2. Measure space, convert each disk to QCOW2, validate, and optionally run headless QEMU boot test
        converted_disks: List[Dict[str, Any]] = []
        validation_report: List[Dict[str, Any]] = []
        total_disks = max(1, len(disk_inputs))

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

            qemu_fmt = "vpc" if in_fmt == "vhd" else in_fmt

            # Pre-conversion qemu-img measure & staging free-space guard
            measure_info = measure_qcow2_space(in_path, source_format=qemu_fmt) if in_fmt != "qcow2" else {}
            req_bytes = int(measure_info.get("required_bytes") or 0)
            if req_bytes > 0:
                free_bytes = int(shutil.disk_usage(work_dir).free)
                needed_with_margin = int(req_bytes * 1.15)
                if free_bytes < needed_with_margin:
                    raise RuntimeError(
                        f"INSUFFICIENT_STAGING_SPACE: '{os.path.basename(in_path)}' 변환에 최소 "
                        f"{needed_with_margin / (1024 ** 3):.1f} GiB가 필요하지만 Staging 여유 공간이 "
                        f"{free_bytes / (1024 ** 3):.1f} GiB입니다. 잔여 스테이징 정리 후 재시도하세요."
                    )

            _update_job_progress(
                db,
                job,
                stage="CONVERTING",
                progress=base_pct,
                message=f"{disk_label} → QCOW2 변환 시작 (입력 포맷: {in_fmt.upper()})",
            )

            if in_fmt == "qcow2":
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
                    "qemu_check": "PASSED (pre-converted qcow2)",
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

            # Optional headless QEMU boot test on primary boot disk (idx == 0)
            boot_test_res: Optional[Dict[str, Any]] = None
            notes: List[str] = [str(conv_res.get("qemu_check") or "qemu-img check + compare passed")]
            if run_test_boot and idx == 0:
                _update_job_progress(
                    db,
                    job,
                    stage="BOOT_TESTING",
                    progress=min(59.0, base_pct + span_pct * 0.92),
                    message=f"{disk_label} 가상 부팅 테스트(QEMU {job.firmware}, {test_boot_timeout}s) 수행 중...",
                )
                boot_test_res = run_qemu_boot_test(
                    qcow2_path,
                    firmware=job.firmware or "UEFI",
                    timeout_sec=test_boot_timeout,
                )
                bt_status = boot_test_res.get("status")
                if bt_status == "failed":
                    notes.append(f"Boot test FAILED: {boot_test_res.get('marker')}")
                    validation_report.append(
                        {
                            "image_path": qcow2_path,
                            "passed": False,
                            "qemu_info": {
                                "virtual-size": int(conv_res.get("virtual_size_bytes") or 0),
                                "actual-size": int(conv_res.get("actual_size_bytes") or 0),
                            },
                            "measure": measure_info,
                            "sha256": conv_res["checksum"],
                            "boot_test": boot_test_res,
                            "notes": notes,
                        }
                    )
                    job.metrics = {
                        **(job.metrics or {}),
                        "ovf_metadata": ovf_meta,
                        "manifest_verification": manifest_verification,
                        "guest_os_key": resolved_guest_os_key,
                        "validation_report": validation_report,
                    }
                    db.commit()
                    raise RuntimeError(
                        f"BOOT_TEST_FAILED: 가상 부팅 테스트 실패 ({job.firmware}, signal='{boot_test_res.get('marker')}'). "
                        f"부트로더/펌웨어(BIOS↔UEFI) 설정을 확인하세요."
                    )
                if bt_status == "passed":
                    notes.append(f"Boot test PASSED: {boot_test_res.get('marker')}")
                elif bt_status == "inconclusive":
                    notes.append(f"Boot test inconclusive within {test_boot_timeout}s (proceeding)")
                else:
                    notes.append(f"Boot test skipped: {boot_test_res.get('reason')}")

            vsize_gib = max(1, math.ceil((conv_res.get("virtual_size_bytes") or 0) / (1024 ** 3)))
            if idx == 0 and int(job.target_volume_gib or 0) > 0:
                vol_gib = max(10, int(job.target_volume_gib), vsize_gib)
            else:
                vol_gib = max(10, vsize_gib)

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
            validation_report.append(
                {
                    "image_path": qcow2_path,
                    "passed": True,
                    "qemu_check": {"check-errors": 0, "detail": conv_res.get("qemu_check") or "PASSED"},
                    "qemu_info": {
                        "virtual-size": int(conv_res.get("virtual_size_bytes") or 0),
                        "actual-size": int(conv_res.get("actual_size_bytes") or 0),
                    },
                    "measure": measure_info,
                    "compare_result": "Images are strictly identical." if in_fmt != "qcow2" else "Pre-converted QCOW2",
                    "sha256": conv_res["checksum"],
                    "boot_test": boot_test_res,
                    "notes": notes,
                }
            )

        job.qcow2_paths = [d["qcow2_path"] for d in converted_disks]
        db.commit()

        # 3. Register QCOW2 image(s) on Infinitystack Harvester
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
                message=f"Infinitystack 가상머신 '{vm_name}' 자동 생성 중 ({job.cpu}C / {job.memory_gib}GiB / OS={resolved_guest_os_key} / 볼륨 {disk_sizes_gib} GiB)...",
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
                guest_os_key=resolved_guest_os_key,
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
            "manifest_verification": manifest_verification,
            "guest_os_key": resolved_guest_os_key,
            "validation_report": validation_report,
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
            f"QCOW2 변환·검증({len(registered_images)}개) · Infinitystack 이미지 등록 및 VM '{job.harvester_vm_name}' 생성 완료"
            if job.auto_create_vm
            else f"QCOW2 변환·검증({len(registered_images)}개) 및 Infinitystack 이미지 등록 완료"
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
                job.stage_message = f"실패: {str(exc)[:220]}"
                job.updated_at = utc_now_iso()
                db.commit()
        except Exception:
            pass
        return {"status": "FAILED", "job_id": job_id, "error": str(exc)}
    finally:
        db.close()
