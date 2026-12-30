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
    """Safely remove a completed/cancelled job's local staging & quarantine directories and return freed bytes."""
    if not job_id or "/" in job_id or "\\" in job_id or job_id in (".", ".."):
        return 0
    base = os.path.realpath(root_path or settings.staging_storage_path)
    freed = 0
    for rel_parts in ((job_id,), ("quarantine", job_id)):
        target = os.path.realpath(os.path.join(base, *rel_parts))
        if target.startswith(base + os.sep) and os.path.isdir(target):
            freed += get_staging_directory_used_bytes(target)
            shutil.rmtree(target, ignore_errors=True)
    return freed


def cleanup_orphan_staging_directories(
    protected_job_ids: Optional[set] = None,
    protected_upload_paths: Optional[set] = None,
    root_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Safely reclaim orphan staging storage that is no longer referenced by any active/retryable job:
      1. Top-level `job-*` / `img-*` directories not in `protected_job_ids`
      2. Entries under `quarantine/` not in `protected_job_ids`
      3. Files under `uploads/` not in `protected_upload_paths`
    """
    protected = {str(j) for j in (protected_job_ids or set()) if j}
    protected_uploads = {
        os.path.realpath(str(p))
        for p in (protected_upload_paths or set())
        if p
    }
    base = os.path.realpath(root_path or settings.staging_storage_path)
    cleaned: list[Dict[str, Any]] = []
    total_freed = 0

    if not os.path.isdir(base):
        return {"cleaned_orphans": cleaned, "freed_bytes": 0}

    def _remove_path(target_path: str, label: str, kind: str) -> None:
        nonlocal total_freed
        real_t = os.path.realpath(target_path)
        if not real_t.startswith(base + os.sep):
            return
        if os.path.isdir(real_t) and not os.path.islink(real_t):
            sz = get_staging_directory_used_bytes(real_t)
            shutil.rmtree(real_t, ignore_errors=True)
            total_freed += sz
            cleaned.append({"path": label, "kind": kind, "freed_bytes": sz})
        elif os.path.isfile(real_t) and not os.path.islink(real_t):
            try:
                sz = os.path.getsize(real_t)
                os.remove(real_t)
                total_freed += sz
                cleaned.append({"path": label, "kind": kind, "freed_bytes": sz})
            except OSError:
                pass

    # 1. Top-level orphan job-* / img-* directories
    try:
        top_entries = sorted(os.listdir(base))
    except OSError:
        top_entries = []
    for entry in top_entries:
        if not (entry.startswith("job-") or entry.startswith("img-")):
            continue
        if entry in protected:
            continue
        _remove_path(os.path.join(base, entry), entry, "orphan_job_dir")

    # 2. Orphan quarantine/<entry> directories or files
    q_root = os.path.realpath(os.path.join(base, "quarantine"))
    if q_root.startswith(base + os.sep) and os.path.isdir(q_root):
        try:
            q_entries = sorted(os.listdir(q_root))
        except OSError:
            q_entries = []
        for entry in q_entries:
            if entry in protected:
                continue
            _remove_path(os.path.join(q_root, entry), f"quarantine/{entry}", "quarantine")

    # 3. Orphan uploads/<entry> files
    u_root = os.path.realpath(os.path.join(base, "uploads"))
    if u_root.startswith(base + os.sep) and os.path.isdir(u_root):
        try:
            u_entries = sorted(os.listdir(u_root))
        except OSError:
            u_entries = []
        for entry in u_entries:
            full_u = os.path.realpath(os.path.join(u_root, entry))
            if full_u in protected_uploads:
                continue
            _remove_path(full_u, f"uploads/{entry}", "orphan_upload")

    return {"cleaned_orphans": cleaned, "freed_bytes": total_freed}


def reclaim_job_retry_staging_resources(
    job_id: str,
    root_path: Optional[str] = None,
    prune_superseded_gen1: bool = True,
) -> Dict[str, Any]:
    """
    Safely reclaim wasted staging space for a job before retry:
      1. Remove quarantine/<job_id>/ artifacts from previous failed attempts.
      2. Remove abandoned temp/partial files (*.tmp.qcow2, *.snapshot.tmp, *.partial, *.partial.raw, *.partial.vhdx).
      3. When prune_superseded_gen1=True and a committed non-empty generation 2 image
         (000002.vhdx or 000002.raw) exists for a disk, remove the superseded 000001.* image.
    Never removes active checkpoints, committed latest generation images, or work/test outputs.
    """
    result: Dict[str, Any] = {
        "total_freed_bytes": 0,
        "quarantine_freed_bytes": 0,
        "temp_freed_bytes": 0,
        "superseded_gen1_freed_bytes": 0,
        "removed_files": [],
    }
    if not job_id or "/" in job_id or "\\" in job_id or job_id in (".", ".."):
        return result

    base = os.path.realpath(root_path or settings.staging_storage_path)
    if not os.path.isdir(base):
        return result

    # 1. Remove quarantine/<job_id>/
    q_dir = os.path.realpath(os.path.join(base, "quarantine", job_id))
    if q_dir.startswith(base + os.sep) and os.path.isdir(q_dir):
        q_bytes = get_staging_directory_used_bytes(q_dir)
        shutil.rmtree(q_dir, ignore_errors=True)
        result["quarantine_freed_bytes"] += q_bytes
        result["removed_files"].append(q_dir)

    job_dir = os.path.realpath(os.path.join(base, job_id))
    if not job_dir.startswith(base + os.sep) or not os.path.isdir(job_dir):
        result["total_freed_bytes"] = result["quarantine_freed_bytes"]
        return result

    # 2. Remove abandoned temp / partial artifacts inside <staging>/<job_id>/
    temp_suffixes = (".tmp.qcow2", ".snapshot.tmp", ".partial", ".partial.raw", ".partial.vhdx")
    for dirpath, _dirnames, filenames in os.walk(job_dir):
        for fname in filenames:
            lower = fname.lower()
            is_temp = lower.endswith(temp_suffixes) or (
                lower.endswith(".tmp") and os.path.basename(dirpath) in ("generations", "maps")
            )
            if not is_temp:
                continue
            fpath = os.path.join(dirpath, fname)
            try:
                if os.path.islink(fpath):
                    continue
                sz = os.path.getsize(fpath)
                os.remove(fpath)
                result["temp_freed_bytes"] += sz
                result["removed_files"].append(fpath)
            except OSError:
                continue

    # 3. Prune superseded gen1 (000001.vhdx / 000001.raw) ONLY when non-empty gen2 (000002.*) exists
    if prune_superseded_gen1:
        try:
            entries = os.listdir(job_dir)
        except OSError:
            entries = []
        for entry in entries:
            gen_dir = os.path.join(job_dir, entry, "generations")
            if not os.path.isdir(gen_dir):
                continue
            has_gen2 = any(
                os.path.isfile(os.path.join(gen_dir, g2)) and os.path.getsize(os.path.join(gen_dir, g2)) > 0
                for g2 in ("000002.vhdx", "000002.raw")
            )
            if not has_gen2:
                continue
            for g1 in ("000001.vhdx", "000001.raw"):
                g1_path = os.path.join(gen_dir, g1)
                if os.path.isfile(g1_path) and not os.path.islink(g1_path):
                    try:
                        sz = os.path.getsize(g1_path)
                        os.remove(g1_path)
                        result["superseded_gen1_freed_bytes"] += sz
                        result["removed_files"].append(g1_path)
                    except OSError:
                        continue

    result["total_freed_bytes"] = (
        result["quarantine_freed_bytes"]
        + result["temp_freed_bytes"]
        + result["superseded_gen1_freed_bytes"]
    )
    return result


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
