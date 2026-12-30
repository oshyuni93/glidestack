import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.security import (
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    CurrentUserContext,
    get_current_user,
    require_roles,
)
from app.core.config import settings
from app.core.database import get_db
from app.models.entities import ImageMigrationJob, utc_now_iso
from app.services.audit import record_audit_log
from app.services.worker_lease import cleanup_job_staging_directory
from app.worker.harvester.client import sanitize_k8s_name
from app.worker.image_migration import (
    GUEST_OS_KEY_OPTIONS,
    SUPPORTED_IMAGE_FORMATS,
    detect_image_format,
    execute_image_migration_job,
    inspect_source_image,
)

router = APIRouter(prefix="/image-migrations", tags=["Image File Migration"])

DEFAULT_CHUNK_SIZE_BYTES = 8 * 1024 * 1024  # 8 MiB per chunk (safe under Nginx 64m limit)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _uploads_dir() -> str:
    d = os.path.join(settings.staging_storage_path, "uploads")
    os.makedirs(d, exist_ok=True)
    return d


def _safe_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        raise HTTPException(status_code=400, detail="유효한 파일 이름을 입력하세요.")
    return cleaned


def _serialize_image_job(job: ImageMigrationJob) -> Dict[str, Any]:
    return {
        "id": job.id,
        "name": job.name,
        "input_mode": job.input_mode,
        "source_filename": job.source_filename,
        "source_format": job.source_format,
        "source_path": job.source_path,
        "source_size_bytes": int(job.source_size_bytes or 0),
        "cluster_id": job.cluster_id,
        "namespace": job.namespace,
        "storage_class": job.storage_class,
        "network_name": job.network_name,
        "nic_model": job.nic_model,
        "disk_bus": job.disk_bus,
        "vm_name": job.vm_name,
        "os_type": job.os_type,
        "firmware": job.firmware,
        "cpu": int(job.cpu or 4),
        "memory_gib": int(job.memory_gib or 8),
        "target_volume_gib": int(job.target_volume_gib or 0),
        "auto_create_vm": bool(job.auto_create_vm),
        "virtio_container_disk_image": job.virtio_container_disk_image or "",
        "ssh_key_names": list(job.ssh_key_names or []),
        "state": job.state,
        "current_stage": job.current_stage,
        "progress": float(job.progress or 0.0),
        "speed_mbps": float(job.speed_mbps or 0.0),
        "stage_message": job.stage_message or "",
        "error_message": job.error_message or "",
        "qcow2_paths": list(job.qcow2_paths or []),
        "harvester_image_names": list(job.harvester_image_names or []),
        "harvester_vm_name": job.harvester_vm_name or "",
        "vm_manifest_yaml": job.vm_manifest_yaml or "",
        "metrics": job.metrics or {},
        "created_by": job.created_by,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "completed_at": job.completed_at or "",
    }


def _dispatch_image_migration(job_id: str, sync: Optional[bool] = None) -> None:
    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    if run_sync:
        execute_image_migration_job(job_id)
        return
    if settings.use_celery_broker:
        try:
            from app.worker.celery_app import execute_image_migration_task

            execute_image_migration_task.delay(job_id)
            return
        except Exception:
            pass
    t = threading.Thread(target=execute_image_migration_job, args=(job_id,), daemon=True)
    t.start()


class UploadInitRequest(BaseModel):
    filename: str
    file_size_bytes: int = Field(ge=1)


class ImageInspectRequest(BaseModel):
    input_mode: str = "staging_file"  # upload | staging_file
    upload_id: Optional[str] = None
    staging_filename: Optional[str] = None


class ImageMigrationCreateRequest(BaseModel):
    name: Optional[str] = None
    input_mode: str = "upload"  # upload | staging_file
    upload_id: Optional[str] = None
    staging_filename: Optional[str] = None
    cluster_id: str = "infinitystack-local"
    namespace: str = "default"
    storage_class: str = "harvester-longhorn"
    network_name: str = "management"
    nic_model: str = "virtio"
    disk_bus: str = "virtio"
    vm_name: str
    os_type: str = "Linux"
    guest_os_key: Optional[str] = None
    firmware: str = "UEFI"
    cpu: int = Field(default=4, ge=1, le=128)
    memory_gib: int = Field(default=8, ge=1, le=1024)
    target_volume_gib: int = Field(default=0, ge=0, le=4096)
    auto_create_vm: bool = True
    test_boot: bool = False
    test_boot_timeout: int = Field(default=30, ge=10, le=180)
    skip_manifest_verify: bool = False
    virtio_container_disk_image: Optional[str] = None
    ssh_key_names: List[str] = Field(default_factory=list)


@router.get("")
def list_image_migrations(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    rows = db.query(ImageMigrationJob).order_by(ImageMigrationJob.created_at.desc()).all()
    return [_serialize_image_job(r) for r in rows]


@router.get("/staging-files")
def list_staging_upload_files(
    user: CurrentUserContext = Depends(get_current_user),
):
    """List pre-staged VHDX / VMDK / OVA / QCOW2 / RAW files inside /var/lib/p2v/staging/uploads/."""
    up_dir = _uploads_dir()
    items: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(up_dir)):
        fpath = os.path.join(up_dir, fname)
        if not os.path.isfile(fpath) or fname.endswith(".uploading"):
            continue
        ext = Path(fname).suffix.lower().lstrip(".")
        if ext not in SUPPORTED_IMAGE_FORMATS:
            continue
        try:
            st = os.stat(fpath)
            items.append(
                {
                    "filename": fname,
                    "format": ext,
                    "size_bytes": int(st.st_size),
                    "path": fpath,
                }
            )
        except OSError:
            continue
    return {
        "uploads_dir": up_dir,
        "supported_formats": sorted(SUPPORTED_IMAGE_FORMATS),
        "guest_os_options": GUEST_OS_KEY_OPTIONS,
        "max_backup_image_gib": int(settings.max_backup_image_gib or 300),
        "max_vm_volume_gib": int(settings.max_vm_volume_gib or 500),
        "files": items,
    }


@router.post("/inspect")
def inspect_image_file(
    req: ImageInspectRequest,
    user: CurrentUserContext = Depends(get_current_user),
):
    """Pre-inspect an uploaded or staged OVA/VMDK/VHDX/QCOW2/RAW file without running full conversion."""
    up_dir = os.path.realpath(_uploads_dir())
    mode = (req.input_mode or "staging_file").strip().lower()
    if mode == "upload":
        if not req.upload_id or "/" in req.upload_id or "\\" in req.upload_id:
            raise HTTPException(status_code=400, detail="유효한 upload_id가 필요합니다.")
        matches = [f for f in os.listdir(up_dir) if f.startswith(f"{req.upload_id}_")]
        if not matches:
            raise HTTPException(status_code=404, detail=f"업로드 파일('{req.upload_id}')을 찾을 수 없습니다.")
        src_path = os.path.realpath(os.path.join(up_dir, matches[0]))
    elif mode == "staging_file":
        if not req.staging_filename:
            raise HTTPException(status_code=400, detail="사전 검사할 Staging 파일명을 선택하세요.")
        safe_fn = os.path.basename(req.staging_filename.replace("\\", "/"))
        src_path = os.path.realpath(os.path.join(up_dir, safe_fn))
        if not src_path.startswith(up_dir + os.sep) or not os.path.isfile(src_path):
            raise HTTPException(status_code=404, detail=f"Staging 파일을 찾을 수 없습니다: {safe_fn}")
    else:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 input_mode: {mode}")

    try:
        return inspect_source_image(src_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"이미지 사전 검사 실패: {exc}")


@router.post("/uploads/init")
def init_chunked_upload(
    req: UploadInitRequest,
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    safe_name = _safe_filename(req.filename)
    try:
        fmt = detect_image_format(safe_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    max_backup_gib = max(20, int(settings.max_backup_image_gib or 300))
    if req.file_size_bytes > max_backup_gib * (1024 ** 3):
        raise HTTPException(
            status_code=400,
            detail=(
                f"파일 크기({req.file_size_bytes / (1024 ** 3):.1f} GiB)가 설정된 백업 이미지 상한({max_backup_gib} GiB)을 초과합니다. "
                f"Settings에서 상한을 조정하거나 300 GiB 이내로 축소 후 업로드하세요."
            ),
        )

    upload_id = f"upl-{uuid.uuid4().hex[:12]}"
    up_dir = _uploads_dir()
    stored_name = f"{upload_id}_{safe_name}"
    target_path = os.path.join(up_dir, stored_name)
    # Create empty placeholder file
    with open(target_path, "wb"):
        pass

    return {
        "upload_id": upload_id,
        "stored_filename": stored_name,
        "original_filename": safe_name,
        "format": fmt,
        "file_size_bytes": req.file_size_bytes,
        "chunk_size_bytes": DEFAULT_CHUNK_SIZE_BYTES,
    }


@router.put("/uploads/{upload_id}/chunk")
async def upload_file_chunk(
    upload_id: str,
    request: Request,
    offset: int = Query(default=0, ge=0),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    if not upload_id.startswith("upl-") or "/" in upload_id or "\\" in upload_id:
        raise HTTPException(status_code=400, detail="유효하지 않은 upload_id입니다.")
    up_dir = _uploads_dir()
    matches = [f for f in os.listdir(up_dir) if f.startswith(f"{upload_id}_")]
    if not matches:
        raise HTTPException(status_code=404, detail=f"업로드 세션 '{upload_id}'을 찾을 수 없습니다.")
    target_path = os.path.join(up_dir, matches[0])

    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="빈 청크 데이터입니다.")

    with open(target_path, "r+b") as f:
        f.seek(offset)
        f.write(body)

    return {
        "upload_id": upload_id,
        "offset": offset,
        "written_bytes": len(body),
        "current_size_bytes": os.path.getsize(target_path),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_image_migration_job(
    req: ImageMigrationCreateRequest,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    up_dir = os.path.realpath(_uploads_dir())
    mode = (req.input_mode or "upload").strip().lower()
    if mode == "upload":
        if not req.upload_id or "/" in req.upload_id or "\\" in req.upload_id:
            raise HTTPException(status_code=400, detail="완료된 upload_id가 필요합니다.")
        matches = [f for f in os.listdir(up_dir) if f.startswith(f"{req.upload_id}_")]
        if not matches:
            raise HTTPException(status_code=404, detail=f"업로드 파일('{req.upload_id}')을 찾을 수 없습니다.")
        stored_name = matches[0]
        src_path = os.path.realpath(os.path.join(up_dir, stored_name))
        display_name = stored_name[len(req.upload_id) + 1 :]
    elif mode == "staging_file":
        if not req.staging_filename:
            raise HTTPException(status_code=400, detail="서버 Staging 파일명을 선택하세요.")
        safe_fn = os.path.basename(req.staging_filename.replace("\\", "/"))
        src_path = os.path.realpath(os.path.join(up_dir, safe_fn))
        if not src_path.startswith(up_dir + os.sep) or not os.path.isfile(src_path):
            raise HTTPException(status_code=404, detail=f"Staging 파일을 찾을 수 없습니다: {safe_fn}")
        display_name = safe_fn
    else:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 input_mode: {mode}")

    try:
        fmt = detect_image_format(display_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    file_size = os.path.getsize(src_path)
    max_backup_gib = max(20, int(settings.max_backup_image_gib or 300))
    if file_size > max_backup_gib * (1024 ** 3):
        raise HTTPException(
            status_code=400,
            detail=f"이미지 파일 크기({file_size / (1024 ** 3):.1f} GiB)가 백업 이미지 상한({max_backup_gib} GiB)을 초과합니다.",
        )

    max_vm_vol_gib = max(20, int(settings.max_vm_volume_gib or 500))
    if req.target_volume_gib > max_vm_vol_gib:
        raise HTTPException(
            status_code=400,
            detail=f"목표 VM 볼륨 크기({req.target_volume_gib} GiB)가 상한({max_vm_vol_gib} GiB)을 초과합니다.",
        )

    vm_name_clean = sanitize_k8s_name(req.vm_name)
    job_id = f"imgmig-{uuid.uuid4().hex[:8]}"
    now = utc_now_iso()
    job = ImageMigrationJob(
        id=job_id,
        name=(req.name or f"{display_name} -> {vm_name_clean}").strip()[:160],
        input_mode=mode,
        source_filename=display_name,
        source_format=fmt,
        source_path=src_path,
        source_size_bytes=file_size,
        cluster_id=req.cluster_id or "infinitystack-local",
        namespace=req.namespace or "default",
        storage_class=req.storage_class or settings.default_storage_class,
        network_name=req.network_name or "management",
        nic_model=req.nic_model or "virtio",
        disk_bus=req.disk_bus or "virtio",
        vm_name=vm_name_clean,
        os_type=req.os_type or "Linux",
        firmware=(req.firmware or "UEFI").upper(),
        cpu=req.cpu,
        memory_gib=req.memory_gib,
        target_volume_gib=req.target_volume_gib,
        auto_create_vm=req.auto_create_vm,
        virtio_container_disk_image=(req.virtio_container_disk_image or "").strip(),
        ssh_key_names=list(req.ssh_key_names or []),
        state="QUEUED",
        current_stage="QUEUED",
        progress=0.0,
        stage_message="작업 대기 중 (QCOW2 변환 및 Infinitystack 배포 큐 등록됨)",
        metrics={
            "pipeline_options": {
                "guest_os_key": (req.guest_os_key or "").strip(),
                "test_boot": bool(req.test_boot),
                "test_boot_timeout": int(req.test_boot_timeout or 30),
                "skip_manifest_verify": bool(req.skip_manifest_verify),
            }
        },
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="IMAGE_MIGRATION_CREATE",
        resource=f"/api/v1/image-migrations/{job_id}",
        details={
            "source_filename": display_name,
            "source_format": fmt,
            "vm_name": vm_name_clean,
            "auto_create_vm": req.auto_create_vm,
        },
    )
    db.commit()

    _dispatch_image_migration(job_id, sync=sync)
    db.refresh(job)
    return _serialize_image_job(job)


@router.post("/{job_id}/retry")
def retry_image_migration_job(
    job_id: str,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="이미지 마이그레이션 작업을 찾을 수 없습니다.")
    if job.state == "RUNNING":
        raise HTTPException(status_code=409, detail="현재 실행 중인 작업은 재시도할 수 없습니다.")
    if not os.path.isfile(job.source_path or ""):
        raise HTTPException(status_code=409, detail=f"원본 파일({job.source_path})이 존재하지 않아 재시도할 수 없습니다.")

    cleanup_job_staging_directory(job.id)
    job.state = "QUEUED"
    job.current_stage = "QUEUED"
    job.progress = 0.0
    job.error_message = ""
    job.stage_message = "임시 스테이징 정리 완료 — 재시도 대기 중"
    job.updated_at = utc_now_iso()
    db.commit()

    _dispatch_image_migration(job.id, sync=sync)
    db.refresh(job)
    return _serialize_image_job(job)


@router.delete("/{job_id}")
def delete_image_migration_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="이미지 마이그레이션 작업을 찾을 수 없습니다.")
    if job.state == "RUNNING":
        raise HTTPException(status_code=409, detail="실행 중인 작업은 삭제할 수 없습니다.")

    freed = cleanup_job_staging_directory(job.id)
    # Also remove browser-uploaded file under staging/uploads/
    uploads_root = os.path.realpath(_uploads_dir())
    if job.input_mode == "upload" and job.source_path:
        real_src = os.path.realpath(job.source_path)
        if real_src.startswith(uploads_root + os.sep) and os.path.isfile(real_src):
            try:
                freed += os.path.getsize(real_src)
                os.remove(real_src)
            except OSError:
                pass

    db.delete(job)
    db.commit()
    return {"deleted": True, "job_id": job_id, "freed_bytes": freed}


@router.get("/{job_id}/validation-report")
def download_validation_report(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Download structured validation-report.json (vmdk2qcow-compatible schema) for an image migration job."""
    job = db.query(ImageMigrationJob).filter(ImageMigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="이미지 마이그레이션 작업을 찾을 수 없습니다.")
    report = (job.metrics or {}).get("validation_report")
    if not report:
        raise HTTPException(status_code=404, detail="아직 생성된 검증 리포트가 없습니다.")
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    return Response(
        content=payload,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{job.id}-validation-report.json"'
        },
    )
