import os
import shutil
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import WorkerLease, WorkerNode, utc_now_iso
from app.worker.conversion.qemu_img import get_qemu_img_version


def _parse_iso(ts: str) -> datetime:
    try:
        return datetime.fromisoformat(ts)
    except Exception:
        return datetime.now(timezone.utc) - timedelta(seconds=1)


def get_staging_directory_used_bytes(root_path: Optional[str] = None) -> int:
    """Measure actual bytes occupied by files inside the P2V staging directory (excluding host OS disk usage)."""
    base = root_path or settings.staging_storage_path
    if not base or not os.path.isdir(base):
        return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(base):
        for fname in filenames:
            fpath = os.path.join(dirpath, fname)
            try:
                if not os.path.islink(fpath):
                    total += os.path.getsize(fpath)
            except OSError:
                continue
    return total


def cleanup_job_staging_directory(job_id: str, root_path: Optional[str] = None) -> int:
    """Safely remove a completed/cancelled job's local staging directory and return freed bytes."""
    if not job_id or "/" in job_id or "\\" in job_id or job_id in (".", ".."):
        return 0
    base = os.path.realpath(root_path or settings.staging_storage_path)
    target = os.path.realpath(os.path.join(base, job_id))
    if not target.startswith(base + os.sep) or not os.path.isdir(target):
        return 0
    freed = get_staging_directory_used_bytes(target)
    shutil.rmtree(target, ignore_errors=True)
    return freed


def _read_host_resource_usage() -> Dict[str, Any]:
    cpu_pct = 0.0
    mem_used = 0
    try:
        load1, _, _ = os.getloadavg()
        cpus = os.cpu_count() or 1
        cpu_pct = round(min(100.0, (load1 / cpus) * 100.0), 1)
    except Exception:
        cpu_pct = 12.5

    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            mem_total_kb = 0
            mem_avail_kb = 0
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail_kb = int(line.split()[1])
            if mem_total_kb > 0:
                mem_used = max(0, (mem_total_kb - mem_avail_kb) * 1024)
    except Exception:
        mem_used = 0

    os.makedirs(settings.staging_storage_path, exist_ok=True)
    du = shutil.disk_usage(settings.staging_storage_path)
    return {
        "cpu_percent": cpu_pct,
        "memory_used_bytes": mem_used,
        "staging_free_bytes": du.free,
        "staging_total_bytes": du.total,
    }


def report_worker_health(
    db: Session,
    worker_id: Optional[str] = None,
    active_jobs: int = 0,
    status: str = "READY",
) -> WorkerNode:
    """Upsert live WorkerNode health & staging capacity into PostgreSQL."""
    wid = worker_id or settings.worker_id
    res = _read_host_resource_usage()
    now = utc_now_iso()
    node = db.query(WorkerNode).filter(WorkerNode.worker_id == wid).first()
    if not node:
        node = WorkerNode(worker_id=wid)
        db.add(node)

    node.hostname = socket.gethostname()
    node.status = "BUSY" if active_jobs > 0 and status == "READY" else status
    node.cpu_percent = res["cpu_percent"]
    node.memory_used_bytes = res["memory_used_bytes"]
    node.staging_free_bytes = res["staging_free_bytes"]
    node.staging_total_bytes = res["staging_total_bytes"]
    node.active_jobs = active_jobs
    node.qemu_img_version = get_qemu_img_version()
    node.rust_engine_version = "rust-grpc-v1" if settings.rust_engine_enabled else ""
    node.last_heartbeat = now
    db.commit()
    return node


def acquire_or_renew_lease(
    db: Session,
    job_id: str,
    worker_id: Optional[str] = None,
    ttl_seconds: Optional[int] = None,
) -> WorkerLease:
    """
    Acquire exclusive execution lease for a Job with monotonic fencing_token.
    Takes over cleanly only if the previous lease is expired; raises on live conflict.
    """
    wid = worker_id or settings.worker_id
    ttl = ttl_seconds or settings.worker_lease_ttl_seconds
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    exp_iso = (now_dt + timedelta(seconds=ttl)).isoformat()

    lease = db.query(WorkerLease).filter(WorkerLease.job_id == job_id).first()
    if not lease:
        lease = WorkerLease(
            job_id=job_id,
            worker_id=wid,
            lease_token=uuid.uuid4().hex,
            fencing_token=1,
            lease_expires_at=exp_iso,
            heartbeat_at=now_iso,
        )
        db.add(lease)
        db.commit()
        return lease

    if lease.worker_id == wid:
        lease.lease_expires_at = exp_iso
        lease.heartbeat_at = now_iso
        db.commit()
        return lease

    if _parse_iso(lease.lease_expires_at) <= now_dt:
        lease.worker_id = wid
        lease.lease_token = uuid.uuid4().hex
        lease.fencing_token = int(lease.fencing_token or 1) + 1
        lease.lease_expires_at = exp_iso
        lease.heartbeat_at = now_iso
        db.commit()
        return lease

    raise RuntimeError(
        f"WORKER_LEASE_CONFLICT: Job '{job_id}' is actively locked by worker '{lease.worker_id}' until {lease.lease_expires_at}."
    )


def release_lease(db: Session, job_id: str, worker_id: Optional[str] = None) -> None:
    wid = worker_id or settings.worker_id
    lease = (
        db.query(WorkerLease)
        .filter(WorkerLease.job_id == job_id, WorkerLease.worker_id == wid)
        .first()
    )
    if lease:
        db.delete(lease)
        db.commit()
