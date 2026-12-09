"""
PRD v1.2 Section 7.2 / 7.3 & Detailed Design v1.1 Section 4 / 8:
Immutable Generation Storage & Fixed-Block SHA-256 Hash-Delta Replication Engine.

Implements:
- Immutable generation directory layout:
    /staging/<job-id>/<disk-id>/
      generations/000001.raw
      generations/000001.manifest.json
      maps/000002.json
      test/
      final/
- 4 MiB default logical block hash comparison (configurable 1/4/16 MiB)
- Explicit all-zero block overwrite handling
- Last partial block handling
- Disk size mismatch -> FULL_COPY_REQUIRED
- Full logical SHA-256 verification before atomic no-overwrite publication
- Directory fsync for crash durability
"""

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.core.config import settings
from app.models.entities import utc_now_iso

DEFAULT_BLOCK_SIZE = 4 * 1024 * 1024  # 4 MiB per Detailed Design v1.1 Section 8.1


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(str(directory), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def compute_file_digest(path: Path, block_size: int = DEFAULT_BLOCK_SIZE) -> str:
    """Compute full logical SHA-256 digest of a raw disk image."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(block_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def compute_block_hashes(path: Path, block_size: int = DEFAULT_BLOCK_SIZE) -> List[Dict[str, Any]]:
    """Compute per-block [start, end) SHA-256 map including zero-block indicator."""
    if block_size <= 0:
        raise ValueError("block_size must be positive")
    blocks: List[Dict[str, Any]] = []
    offset = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(block_size)
            if not chunk:
                break
            end = offset + len(chunk)
            is_zero = not any(chunk)
            blocks.append({
                "start": offset,
                "end": end,
                "sha256": hashlib.sha256(chunk).hexdigest(),
                "is_zero": is_zero,
            })
            offset = end
    return blocks


def ensure_disk_staging_dirs(job_id: str, disk_id: str) -> Dict[str, Path]:
    """Ensure Detailed Design v1.1 Section 4 staging layout exists without path traversal."""
    for seg in (job_id, disk_id):
        if not seg or "/" in seg or "\\" in seg or ".." in seg:
            raise ValueError(f"INVALID_STAGING_SEGMENT: Unsafe path segment '{seg}'")
    base = Path(settings.staging_storage_path) / job_id / disk_id
    dirs = {
        "root": base,
        "generations": base / "generations",
        "maps": base / "maps",
        "test": base / "test",
        "final": base / "final",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def generation_raw_path(job_id: str, disk_id: str, generation: int, ext: str = ".raw") -> Path:
    dirs = ensure_disk_staging_dirs(job_id, disk_id)
    return dirs["generations"] / f"{generation:06d}{ext}"


def publish_immutable_generation(
    *,
    job_id: str,
    disk_id: str,
    generation: int,
    source_temp_path: Path,
    snapshot_id: str,
    epoch: int = 0,
    block_size: int = DEFAULT_BLOCK_SIZE,
    ext: str = ".raw",
) -> Dict[str, Any]:
    """
    Atomically publish a verified generation image without overwriting an existing generation,
    and write its immutable `<gen>.manifest.json`.
    """
    dirs = ensure_disk_staging_dirs(job_id, disk_id)
    target = dirs["generations"] / f"{generation:06d}{ext}"
    if target.exists():
        raise FileExistsError(f"GENERATION_ALREADY_PUBLISHED: {target}")

    digest = compute_file_digest(source_temp_path, block_size=block_size)
    logical_size = source_temp_path.stat().st_size

    try:
        os.link(source_temp_path, target)
        source_temp_path.unlink()
    except OSError:
        # Cross-device fallback (still checks target doesn't exist above)
        shutil.move(str(source_temp_path), str(target))

    _fsync_dir(dirs["generations"])

    manifest = {
        "schema_version": 1,
        "job_id": job_id,
        "disk_id": disk_id,
        "generation": generation,
        "snapshot_id": snapshot_id,
        "epoch": epoch,
        "block_size": block_size,
        "logical_size": logical_size,
        "sha256": digest,
        "immutable": True,
        "file_path": str(target),
        "published_at": utc_now_iso(),
    }
    manifest_path = dirs["generations"] / f"{generation:06d}.manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, indent=2)
        mf.flush()
        os.fsync(mf.fileno())
    _fsync_dir(dirs["generations"])
    return manifest


def apply_hash_delta(
    base: Path,
    snapshot: Path,
    output: Path,
    *,
    block_size: int = DEFAULT_BLOCK_SIZE,
    map_output: Path | None = None,
) -> Dict[str, Any]:
    """
    Detailed Design v1.1 Section 8.2 & 8.3:
    Fixed-block SHA-256 hash-delta replication between immutable `base` and stable `snapshot`.
    - Raises ValueError('FULL_COPY_REQUIRED') on size mismatch.
    - Never modifies `base`.
    - Explicitly overwrites changed blocks INCLUDING all-zero blocks.
    - Handles non-aligned final partial block.
    - Verifies full logical SHA-256 digest before atomic no-overwrite publication via `os.link`.
    """
    if block_size <= 0:
        raise ValueError("block_size must be positive")
    if base.stat().st_size != snapshot.stat().st_size:
        raise ValueError("FULL_COPY_REQUIRED")
    if output.exists():
        raise FileExistsError(f"OUTPUT_ALREADY_EXISTS: {output}")

    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.partial")
    if partial.exists():
        partial.unlink()

    changed_bytes = 0
    zero_blocks_written = 0
    changed_ranges: List[List[int]] = []
    verified_ranges: List[List[int]] = []

    try:
        with open(base, "rb") as src, open(partial, "xb") as dst:
            shutil.copyfileobj(src, dst)

        with open(base, "rb") as old, open(snapshot, "rb") as new, open(partial, "r+b") as dst:
            offset = 0
            while True:
                b = new.read(block_size)
                if not b:
                    break
                a = old.read(len(b))
                if len(a) != len(b):
                    raise IOError("SHORT_READ")
                end = offset + len(b)
                if hashlib.sha256(a).digest() != hashlib.sha256(b).digest():
                    dst.seek(offset)
                    dst.write(b)  # Explicitly includes all-zero blocks
                    changed_bytes += len(b)
                    changed_ranges.append([offset, end])
                    if not any(b):
                        zero_blocks_written += 1
                verified_ranges.append([offset, end])
                offset = end
            dst.flush()
            os.fsync(dst.fileno())

        partial_digest = compute_file_digest(partial, block_size=block_size)
        snapshot_digest = compute_file_digest(snapshot, block_size=block_size)
        if partial_digest != snapshot_digest:
            raise IOError("DIGEST_MISMATCH")

        os.link(partial, output)  # atomic no-overwrite publication on same filesystem
        partial.unlink()
        _fsync_dir(output.parent)
    except Exception:
        if partial.exists():
            try:
                partial.unlink()
            except OSError:
                pass
        raise

    logical_size = output.stat().st_size
    map_doc = {
        "schema_version": 1,
        "block_size": block_size,
        "logical_size": logical_size,
        "changed_bytes": changed_bytes,
        "zero_blocks_written": zero_blocks_written,
        "changed_ranges": changed_ranges,
        "verified_ranges": verified_ranges,
        "full_sha256": partial_digest,
        "created_at": utc_now_iso(),
    }
    map_bytes = json.dumps(map_doc, sort_keys=True).encode("utf-8")
    map_sha256 = hashlib.sha256(map_bytes).hexdigest()
    map_uri = ""
    if map_output is not None:
        map_output.parent.mkdir(parents=True, exist_ok=True)
        with open(map_output, "wb") as mf:
            mf.write(map_bytes)
            mf.flush()
            os.fsync(mf.fileno())
        _fsync_dir(map_output.parent)
        map_uri = str(map_output)

    return {
        "output_path": str(output),
        "logical_size": logical_size,
        "block_size": block_size,
        "changed_bytes": changed_bytes,
        "zero_blocks_written": zero_blocks_written,
        "changed_ranges": changed_ranges,
        "verified_ranges": verified_ranges,
        "checksum": partial_digest,
        "map_uri": map_uri,
        "map_sha256": map_sha256,
    }
