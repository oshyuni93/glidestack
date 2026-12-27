"""
Staging-side Offline Disk Shrink Service (NTFS & ext2/3/4)

Safely shrinks oversized (>= 300 GiB by default) staged disk images to
`ceil(used_bytes * (1 + headroom_pct / 100))` (default +30%) BEFORE
registering the QCOW2 image in Harvester/Infinitystack.

Safety guarantees:
  1. Never modifies the source server or immutable generation files.
  2. Queries filesystem minimum safe size (`ntfsresize --info` / `resize2fs -P`)
     first and applies a safety margin (+10% + 1 GiB) above FS minimum.
  3. Always shrinks filesystem BEFORE partition table, and leaves a 64 MiB
     partition cushion before calling `qemu-img resize --shrink`.
  4. Relocates backup GPT header (`sgdisk -e`) after shrinking GPT disks.
  5. Gracefully skips with a structured reason (never crashes a migration job)
     when runtime tools/nbd devices are unavailable or filesystem is XFS/LVM/BitLocker.
"""

from __future__ import annotations

import glob
import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, asdict
from typing import Any, Callable, Dict, List, Optional, Tuple

GIB = 1024 ** 3
MIB = 1024 ** 2


@dataclass
class DiskShrinkPlan:
    disk_id: str
    device: str
    physical_gib: int
    used_gib: int
    threshold_gib: int
    headroom_pct: int
    auto_shrink_enabled: bool
    should_shrink: bool
    target_gib: int
    saved_gib: int
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DiskShrinkResult:
    attempted: bool
    shrunk: bool
    skipped: bool
    reason: str
    original_virtual_bytes: int
    final_virtual_bytes: int
    filesystem_type: str = ""
    target_partition: str = ""
    dropped_trailing_partitions: List[int] = None  # type: ignore[assignment]
    duration_ms: int = 0
    method: str = "none"  # tier1_inplace | tier2_rebuild | none
    tier1_skip_reason: str = ""

    def __post_init__(self) -> None:
        if self.dropped_trailing_partitions is None:
            self.dropped_trailing_partitions = []

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_disk_shrink_plan(
    *,
    disk_id: str,
    device: str,
    size_bytes: int,
    used_bytes: int,
    disk_policy: Optional[Dict[str, Any]] = None,
    default_enabled: bool = True,
    default_threshold_gib: int = 300,
    default_headroom_pct: int = 30,
    max_vm_volume_gib: int = 500,
) -> DiskShrinkPlan:
    """
    Compute whether a disk should be shrunk in staging and what target GiB to aim for.

    Rule:
      - If `target_volume_sizes_gib[disk_id]` override is set: honor it (clamped to max_vm_volume_gib).
      - Else if `auto_shrink_enabled` and `physical_gib >= threshold_gib` (default 300 GiB) and `used_bytes > 0`:
          target_gib = max(20, ceil(used_gib * (1 + headroom_pct / 100)))
          clamped to <= min(physical_gib, max_vm_volume_gib).
      - Shrink is only triggered when `target_gib <= physical_gib - 5` (saves >= 5 GiB).
    """
    pol = disk_policy or {}
    enabled = bool(pol.get("auto_shrink_enabled", default_enabled))
    threshold_gib = max(20, int(pol.get("auto_shrink_threshold_gib", default_threshold_gib) or default_threshold_gib))
    headroom_pct = max(10, min(100, int(pol.get("auto_shrink_headroom_pct", default_headroom_pct) or default_headroom_pct)))
    max_vol = max(20, int(max_vm_volume_gib or 500))

    phys_gib = max(1, math.ceil((size_bytes or 0) / GIB)) if (size_bytes or 0) > 0 else 10
    used_gib = math.ceil((used_bytes or 0) / GIB) if (used_bytes or 0) > 0 else 0

    overrides = pol.get("target_volume_sizes_gib") or {}
    raw_override = overrides.get(disk_id)
    if raw_override is not None:
        try:
            ov_gib = max(1, min(int(raw_override), max_vol))
            should = enabled and (ov_gib <= phys_gib - 5)
            saved = max(0, phys_gib - ov_gib) if should else 0
            return DiskShrinkPlan(
                disk_id=disk_id,
                device=device,
                physical_gib=phys_gib,
                used_gib=used_gib,
                threshold_gib=threshold_gib,
                headroom_pct=headroom_pct,
                auto_shrink_enabled=enabled,
                should_shrink=should,
                target_gib=ov_gib,
                saved_gib=saved,
                reason="manual_override" if should else "manual_override_no_shrink",
            )
        except (TypeError, ValueError):
            pass

    if not enabled:
        tgt = min(phys_gib, max_vol)
        return DiskShrinkPlan(
            disk_id=disk_id,
            device=device,
            physical_gib=phys_gib,
            used_gib=used_gib,
            threshold_gib=threshold_gib,
            headroom_pct=headroom_pct,
            auto_shrink_enabled=False,
            should_shrink=False,
            target_gib=tgt,
            saved_gib=0,
            reason="auto_shrink_disabled",
        )

    if phys_gib < threshold_gib:
        tgt = min(phys_gib, max_vol)
        return DiskShrinkPlan(
            disk_id=disk_id,
            device=device,
            physical_gib=phys_gib,
            used_gib=used_gib,
            threshold_gib=threshold_gib,
            headroom_pct=headroom_pct,
            auto_shrink_enabled=True,
            should_shrink=False,
            target_gib=tgt,
            saved_gib=0,
            reason=f"below_threshold_{threshold_gib}gib",
        )

    if used_gib <= 0:
        tgt = min(phys_gib, max_vol)
        return DiskShrinkPlan(
            disk_id=disk_id,
            device=device,
            physical_gib=phys_gib,
            used_gib=0,
            threshold_gib=threshold_gib,
            headroom_pct=headroom_pct,
            auto_shrink_enabled=True,
            should_shrink=False,
            target_gib=tgt,
            saved_gib=0,
            reason="used_bytes_unknown",
        )

    # Calculate target = ceil(used_gib * (1 + headroom_pct / 100)), min 20 GiB, max min(phys_gib, max_vol)
    raw_target = math.ceil(used_gib * (1.0 + headroom_pct / 100.0))
    target_gib = max(20, min(raw_target, phys_gib, max_vol))
    if target_gib > phys_gib - 5:
        return DiskShrinkPlan(
            disk_id=disk_id,
            device=device,
            physical_gib=phys_gib,
            used_gib=used_gib,
            threshold_gib=threshold_gib,
            headroom_pct=headroom_pct,
            auto_shrink_enabled=True,
            should_shrink=False,
            target_gib=min(phys_gib, max_vol),
            saved_gib=0,
            reason="savings_under_5gib",
        )

    return DiskShrinkPlan(
        disk_id=disk_id,
        device=device,
        physical_gib=phys_gib,
        used_gib=used_gib,
        threshold_gib=threshold_gib,
        headroom_pct=headroom_pct,
        auto_shrink_enabled=True,
        should_shrink=True,
        target_gib=target_gib,
        saved_gib=max(0, phys_gib - target_gib),
        reason=f"used_{used_gib}gib_plus_{headroom_pct}pct",
    )


def check_shrink_runtime_available() -> Tuple[bool, str]:
    """Verify required CLI tools and /dev/nbd* device availability inside p2v-worker.

    If /dev/nbd* is not yet present and `modprobe` is available (privileged container
    with /lib/modules mounted), attempts `modprobe nbd max_part=16` automatically.
    """
    required_bins = ["qemu-nbd", "qemu-img", "parted", "blkid"]
    missing = [b for b in required_bins if shutil.which(b) is None]
    if missing:
        return False, f"Required shrink binaries missing in worker: {', '.join(missing)}"
    nbd_devs = sorted(glob.glob("/dev/nbd[0-9]*"))
    # Exclude partition nodes like /dev/nbd0p1
    nbd_roots = [d for d in nbd_devs if re.fullmatch(r"/dev/nbd\d+", d)]
    if not nbd_roots and shutil.which("modprobe") is not None:
        try:
            _run_cmd(["modprobe", "nbd", "max_part=16"], timeout=15)
            time.sleep(0.3)
            nbd_devs = sorted(glob.glob("/dev/nbd[0-9]*"))
            nbd_roots = [d for d in nbd_devs if re.fullmatch(r"/dev/nbd\d+", d)]
        except Exception:
            pass
    if not nbd_roots:
        return False, "No /dev/nbd* block devices available (load 'modprobe nbd max_part=16' on host and grant container access)"
    return True, f"ok ({len(nbd_roots)} nbd devices)"


def _run_cmd(
    cmd: List[str],
    *,
    timeout: int = 1800,
    input_text: Optional[str] = None,
) -> Tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _parse_parted_machine_output(stdout: str) -> Tuple[str, int, List[Dict[str, Any]]]:
    """
    Parse `parted -s -m /dev/nbdX unit B print` output.
    Returns (partition_table_type, disk_size_bytes, partitions).
    """
    table_type = "unknown"
    disk_bytes = 0
    partitions: List[Dict[str, Any]] = []
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line or line == "BYT;":
            continue
        fields = line.rstrip(";").split(":")
        if fields[0].startswith("/dev/"):
            # /dev/nbd0:2000398934016B:unknown:512:512:gpt:...:
            if len(fields) >= 6:
                try:
                    disk_bytes = int(fields[1].rstrip("B"))
                except ValueError:
                    disk_bytes = 0
                table_type = fields[5].strip().lower()
        elif fields[0].isdigit() and len(fields) >= 7:
            try:
                partitions.append(
                    {
                        "number": int(fields[0]),
                        "start": int(fields[1].rstrip("B")),
                        "end": int(fields[2].rstrip("B")),
                        "size": int(fields[3].rstrip("B")),
                        "fs": fields[4].strip().lower(),
                        "name": fields[5].strip(),
                        "flags": [f.strip().lower() for f in fields[6].split(",") if f.strip()],
                    }
                )
            except ValueError:
                continue
    return table_type, disk_bytes, partitions


def _parse_ntfsresize_min_bytes(output: str) -> Optional[int]:
    """
    Parse `ntfsresize --info` output for minimum safe size in bytes.
    Example: 'You might resize at 139586437120 bytes or 139587 MB (freeing 1860812 MB).'
    """
    m = re.search(r"You might resize at\s+(\d+)\s+bytes", output, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m2 = re.search(r"Current volume size:\s+(\d+)\s+bytes", output, re.IGNORECASE)
    if m2:
        return int(m2.group(1))
    return None


def _parse_ext_min_bytes(resize2fs_out: str, dumpe2fs_out: str) -> Optional[int]:
    """
    Parse `resize2fs -P` (minimum block count) and `dumpe2fs -h` (block size).
    """
    m_blocks = re.search(r"Estimated minimum size of the filesystem:\s+(\d+)", resize2fs_out, re.IGNORECASE)
    if not m_blocks:
        return None
    min_blocks = int(m_blocks.group(1))
    m_bsize = re.search(r"Block size:\s+(\d+)", dumpe2fs_out, re.IGNORECASE)
    block_size = int(m_bsize.group(1)) if m_bsize else 4096
    return min_blocks * block_size


def _is_trailing_recovery_partition(part: Dict[str, Any]) -> bool:
    """
    Determine whether a trailing partition is a small Windows Recovery/OEM/diag partition
    safe to drop on the staging copy so the virtual disk tail can be shrunk.
    """
    if part["size"] > 30 * GIB:
        return False
    flags = set(part.get("flags") or [])
    name = (part.get("name") or "").lower()
    if flags & {"diag", "hidden", "msftres", "recovery"}:
        return True
    if any(kw in name for kw in ("recovery", "oem", "winre", "microsoft reserved")):
        return True
    return False


def get_shrink_runtime_diagnostics() -> Dict[str, Any]:
    """Return structured Tier 1 (In-place) and Tier 2 (Target Rebuild) runtime capability diagnostics."""
    t1_ok, t1_msg = check_shrink_runtime_available()
    nbd_roots = [d for d in glob.glob("/dev/nbd[0-9]*") if re.fullmatch(r"/dev/nbd\d+", d)]
    has_wimlib = shutil.which("wimlib-imagex") is not None
    has_mkntfs = shutil.which("mkntfs") is not None
    has_rsync = shutil.which("rsync") is not None
    has_mkfs_xfs = shutil.which("mkfs.xfs") is not None
    has_mkfs_ext4 = shutil.which("mkfs.ext4") is not None
    has_ntfs3g = shutil.which("ntfs-3g") is not None
    tier2_win_ok = t1_ok and len(nbd_roots) >= 2 and has_mkntfs and (has_wimlib or has_rsync)
    tier2_lnx_ok = t1_ok and len(nbd_roots) >= 2 and has_rsync and (has_mkfs_ext4 or has_mkfs_xfs)
    return {
        "tier1_inplace_ready": t1_ok,
        "tier1_detail": t1_msg,
        "tier2_windows_rebuild_ready": tier2_win_ok,
        "tier2_linux_rebuild_ready": tier2_lnx_ok,
        "nbd_device_count": len(nbd_roots),
        "tools": {
            "qemu-nbd": shutil.which("qemu-nbd") is not None,
            "ntfsresize": shutil.which("ntfsresize") is not None,
            "ntfsfix": shutil.which("ntfsfix") is not None,
            "ntfs-3g": has_ntfs3g,
            "wimlib-imagex": has_wimlib,
            "mkntfs": has_mkntfs,
            "resize2fs": shutil.which("resize2fs") is not None,
            "mkfs.ext4": has_mkfs_ext4,
            "mkfs.xfs": has_mkfs_xfs,
            "rsync": has_rsync,
            "parted": shutil.which("parted") is not None,
            "sgdisk": shutil.which("sgdisk") is not None,
            "kpartx": shutil.which("kpartx") is not None,
        },
        "summary": (
            f"Tier1(In-place)={'OK' if t1_ok else 'UNAVAILABLE'}, "
            f"Tier2-Win(Rebuild/wimlib)={'OK' if tier2_win_ok else 'UNAVAILABLE'}, "
            f"Tier2-Linux(Rebuild/XFS+ext4)={'OK' if tier2_lnx_ok else 'UNAVAILABLE'}, "
            f"NBD={len(nbd_roots)}"
        ),
    }


def _find_free_nbd_devices(count: int = 1) -> List[str]:
    candidates = sorted(
        [d for d in glob.glob("/dev/nbd[0-9]*") if re.fullmatch(r"/dev/nbd\d+", d)],
        key=lambda x: int(x.replace("/dev/nbd", "")),
    )
    free: List[str] = []
    for dev in candidates:
        name = os.path.basename(dev)
        pid_file = f"/sys/block/{name}/pid"
        if not os.path.exists(pid_file):
            free.append(dev)
            if len(free) >= count:
                break
    return free


def _find_free_nbd_device() -> Optional[str]:
    found = _find_free_nbd_devices(1)
    return found[0] if found else None


def _kill_lingering_qemu_nbd(nbd_dev: str, qcow2_path: Optional[str] = None) -> None:
    """Terminate any lingering qemu-nbd process still holding `nbd_dev` or `qcow2_path`."""
    pids: List[int] = []
    pid_file = f"/sys/block/{os.path.basename(nbd_dev)}/pid"
    if os.path.isfile(pid_file):
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                p = int(f.read().strip())
                if p > 1:
                    pids.append(p)
        except Exception:
            pass
    for cmdline_path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(cmdline_path, "rb") as f:
                raw = f.read().decode("utf-8", errors="ignore")
            if "qemu-nbd" not in raw:
                continue
            if nbd_dev in raw or (qcow2_path and qcow2_path in raw):
                p = int(cmdline_path.split("/")[2])
                if p > 1 and p not in pids:
                    pids.append(p)
        except Exception:
            continue
    for sig in (signal.SIGTERM, signal.SIGKILL):
        alive: List[int] = []
        for p in pids:
            try:
                os.kill(p, sig)
                alive.append(p)
            except OSError:
                pass
        if not alive:
            break
        time.sleep(1.0)


def _disconnect_nbd_and_wait(nbd_dev: str, qcow2_path: Optional[str] = None, timeout_s: float = 15.0) -> None:
    """Disconnect a qemu-nbd device and guarantee its process has exited and released the QCOW2 lock."""
    _run_cmd(["qemu-nbd", f"--disconnect={nbd_dev}"], timeout=60)
    pid_file = f"/sys/block/{os.path.basename(nbd_dev)}/pid"
    deadline = time.time() + min(timeout_s, 8.0)
    while time.time() < deadline:
        if not os.path.isfile(pid_file):
            break
        time.sleep(0.25)
    # If qemu-nbd is still lingering or holding the write lock on qcow2_path, terminate it cleanly
    lock_still_held = os.path.isfile(pid_file)
    if not lock_still_held and qcow2_path and os.path.isfile(qcow2_path):
        rc_lk, _, err_lk = _run_cmd(["qemu-img", "info", "--output=json", qcow2_path], timeout=30)
        if rc_lk != 0 and "lock" in (err_lk or "").lower():
            lock_still_held = True
    if lock_still_held:
        _kill_lingering_qemu_nbd(nbd_dev, qcow2_path=qcow2_path)
    time.sleep(0.3)


def _preclean_ntfs_staging_partition(part_node: str) -> List[str]:
    """Remove regenerable Windows swap/hibernation files on the STAGING copy only.

    Windows 10/11 2 TB volumes frequently place `pagefile.sys`, `hiberfil.sys`, or
    `swapfile.sys` at high LBA offsets, preventing `ntfsresize` from shrinking to `used * 1.30`.
    """
    removed: List[str] = []
    if shutil.which("ntfs-3g") is None or shutil.which("umount") is None:
        return removed
    mnt_dir = tempfile.mkdtemp(prefix="p2v-ntfs-clean-")
    mounted = False
    try:
        rc_m, _, _ = _run_cmd(
            ["ntfs-3g", "-o", "remove_hiberfile,rw", part_node, mnt_dir],
            timeout=120,
        )
        if rc_m != 0:
            return removed
        mounted = True
        targets = {"pagefile.sys", "hiberfil.sys", "swapfile.sys"}
        for entry in os.listdir(mnt_dir):
            if entry.lower() in targets:
                full = os.path.join(mnt_dir, entry)
                if os.path.isfile(full):
                    try:
                        os.remove(full)
                        removed.append(entry)
                    except OSError:
                        pass
    except Exception:
        pass
    finally:
        if mounted:
            _run_cmd(["umount", mnt_dir], timeout=60)
        shutil.rmtree(mnt_dir, ignore_errors=True)
    return removed


def _wait_for_partition_node(nbd_dev: str, part_num: int, timeout_s: float = 10.0) -> Optional[str]:
    node = f"{nbd_dev}p{part_num}"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if os.path.exists(node):
            return node
        time.sleep(0.3)
    return None


def _align_up(val: int, alignment: int) -> int:
    return ((val + alignment - 1) // alignment) * alignment


def _shrink_qcow2_tier1_inplace(
    *,
    qcow2_path: str,
    target_gib: int,
    drop_trailing_recovery: bool = True,
    progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
) -> DiskShrinkResult:
    """Tier 1: Fast in-place shrink via qemu-nbd + ntfsresize/resize2fs + parted + qemu-img resize --shrink."""
    started = time.time()

    def _emit(pct: int, sub: str) -> None:
        if progress_callback:
            try:
                progress_callback(pct, 100, 0.0, sub)
            except Exception:
                pass

    # 1. Inspect current virtual size
    rc_info, out_info, err_info = _run_cmd(["qemu-img", "info", "-U", "--output=json", qcow2_path], timeout=60)
    if rc_info != 0:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason=f"qemu-img info failed: {err_info.strip()[:200]}",
            original_virtual_bytes=0,
            final_virtual_bytes=0,
            duration_ms=int((time.time() - started) * 1000),
        )

    import json as _json
    info_obj = _json.loads(out_info)
    orig_vsize = int(info_obj.get("virtual-size", 0))
    target_bytes = int(target_gib) * GIB
    if orig_vsize <= 0 or target_bytes >= orig_vsize - (5 * GIB):
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason="Target size is not at least 5 GiB smaller than current virtual size",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    ok_rt, rt_msg = check_shrink_runtime_available()
    if not ok_rt:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason=rt_msg,
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    nbd_dev = _find_free_nbd_device()
    if not nbd_dev:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason="No free /dev/nbd* device available",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    _emit(5, "shrink_attach_nbd")
    rc_conn, _, err_conn = _run_cmd(["qemu-nbd", f"--connect={nbd_dev}", "--format=qcow2", qcow2_path], timeout=60)
    if rc_conn != 0:
        return DiskShrinkResult(
            attempted=True,
            shrunk=False,
            skipped=True,
            reason=f"qemu-nbd connect failed on {nbd_dev}: {err_conn.strip()[:200]}",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    dropped_parts: List[int] = []
    fs_type = ""
    target_part_node = ""
    new_disk_bytes = orig_vsize
    table_type = "unknown"
    used_kpartx = False
    ntfs_double_force = False

    try:
        # Probe partitions (try partprobe + partx so partition nodes appear reliably in containers)
        _run_cmd(["partprobe", nbd_dev], timeout=30)
        if shutil.which("partx") is not None:
            _run_cmd(["partx", "-u", nbd_dev], timeout=30)
        time.sleep(0.5)

        rc_p, out_p, err_p = _run_cmd(["parted", "-s", "-m", nbd_dev, "unit", "B", "print"], timeout=60)
        if rc_p != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"parted inspect failed: {err_p.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )

        table_type, _, partitions = _parse_parted_machine_output(out_p)
        if not partitions:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason="No partition table entries found (raw unpartitioned volume)",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Pick largest partition as the shrink candidate
        partitions_sorted = sorted(partitions, key=lambda p: p["start"])
        target_part = max(partitions_sorted, key=lambda p: p["size"])
        target_num = target_part["number"]
        target_part_node = _wait_for_partition_node(nbd_dev, target_num, timeout_s=5.0) or f"{nbd_dev}p{target_num}"
        if not os.path.exists(target_part_node) and shutil.which("kpartx") is not None:
            # Fallback when host loaded `modprobe nbd` without `max_part=16`: map partitions via device-mapper
            rc_kp, _, _ = _run_cmd(["kpartx", "-av", nbd_dev], timeout=30)
            if rc_kp == 0:
                used_kpartx = True
                time.sleep(0.5)
                mapper_node = f"/dev/mapper/{os.path.basename(nbd_dev)}p{target_num}"
                if os.path.exists(mapper_node):
                    target_part_node = mapper_node
        if not os.path.exists(target_part_node):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=(
                    f"Partition device {target_part_node} did not appear after qemu-nbd connect "
                    f"(ensure host loaded 'modprobe nbd max_part=16' or kpartx is available)"
                ),
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Detect filesystem via blkid
        rc_blk, out_blk, _ = _run_cmd(["blkid", "-o", "value", "-s", "TYPE", target_part_node], timeout=30)
        fs_type = (out_blk.strip() if rc_blk == 0 else target_part.get("fs") or "").lower()

        if fs_type not in ("ntfs", "ext4", "ext3", "ext2"):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Filesystem '{fs_type or 'unknown'}' on partition {target_num} does not support safe offline in-place shrink",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=target_part_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Verify trailing partitions after target_part
        trailing = [p for p in partitions_sorted if p["start"] > target_part["end"]]
        if trailing:
            non_droppable = [p for p in trailing if not (drop_trailing_recovery and _is_trailing_recovery_partition(p))]
            if non_droppable:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=(
                        f"Partition(s) {[p['number'] for p in non_droppable]} exist after target partition {target_num} "
                        f"and are not trailing recovery/OEM partitions; cannot shrink disk tail safely"
                    ),
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )

        # Query filesystem minimum safe size
        _emit(20, "shrink_check_min_size")
        fs_min_bytes: Optional[int] = None
        if fs_type == "ntfs":
            if shutil.which("ntfsresize") is None:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason="ntfsresize binary not installed in worker container",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            rc_ni, out_ni, err_ni = _run_cmd(
                ["ntfsresize", "--info", "--force", "--no-action", target_part_node],
                timeout=600,
            )
            if rc_ni != 0:
                # VSS / Disk2vhd captures often leave the NTFS dirty bit or journal set on the staging copy.
                # Clear dirty flag & bad-cluster markers via ntfsfix -b -d (staging copy only) and retry with --force --force.
                if shutil.which("ntfsfix") is not None:
                    _run_cmd(["ntfsfix", "-b", "-d", target_part_node], timeout=120)
                rc_ni2, out_ni2, err_ni2 = _run_cmd(
                    ["ntfsresize", "--info", "--force", "--force", "--no-action", target_part_node],
                    timeout=600,
                )
                if rc_ni2 == 0:
                    rc_ni, out_ni, err_ni = rc_ni2, out_ni2, err_ni2
                    ntfs_double_force = True
            if rc_ni != 0:
                diag_tail = (err_ni or out_ni).strip()[-320:]
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"ntfsresize --info failed (rc={rc_ni}): {diag_tail}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            fs_min_bytes = _parse_ntfsresize_min_bytes(out_ni + "\n" + err_ni)
        else:
            if shutil.which("resize2fs") is None or shutil.which("e2fsck") is None:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason="e2fsprogs (e2fsck/resize2fs) not installed in worker container",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            rc_ck, out_ck, err_ck = _run_cmd(["e2fsck", "-f", "-p", target_part_node], timeout=900)
            if rc_ck not in (0, 1):
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"e2fsck failed (rc={rc_ck}): {(err_ck or out_ck).strip()[:240]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            rc_rp, out_rp, err_rp = _run_cmd(["resize2fs", "-P", target_part_node], timeout=300)
            rc_dm, out_dm, _ = _run_cmd(["dumpe2fs", "-h", target_part_node], timeout=60)
            if rc_rp != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"resize2fs -P failed (rc={rc_rp}): {(err_rp or out_rp).strip()[:240]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            fs_min_bytes = _parse_ext_min_bytes(out_rp, out_dm if rc_dm == 0 else "")

        if not fs_min_bytes or fs_min_bytes <= 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Could not determine minimum safe filesystem size for {fs_type}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=target_part_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Compute safe target partition size (leaving 96 MiB for partition cushion + GPT backup)
        desired_part_bytes = max(1 * GIB, target_bytes - target_part["start"] - (96 * MIB))
        safe_min_part_bytes = int(math.ceil(fs_min_bytes * 1.10)) + (1 * GIB)

        # Tier 1 NTFS pre-cleanup: if pagefile.sys / hiberfil.sys / swapfile.sys sits at a high LBA
        # on a 2 TB Windows disk, remove those regenerable files on the STAGING copy and re-query ntfsresize --info.
        if fs_type == "ntfs" and safe_min_part_bytes > desired_part_bytes:
            removed_sys = _preclean_ntfs_staging_partition(target_part_node)
            if removed_sys:
                ntfs_flags = ["--force", "--force"] if ntfs_double_force else ["--force"]
                rc_re, out_re, err_re = _run_cmd(
                    ["ntfsresize", "--info", *ntfs_flags, "--no-action", target_part_node],
                    timeout=600,
                )
                if rc_re == 0:
                    new_min = _parse_ntfsresize_min_bytes(out_re + "\n" + err_re)
                    if new_min and new_min > 0:
                        fs_min_bytes = new_min
                        safe_min_part_bytes = int(math.ceil(fs_min_bytes * 1.10)) + (1 * GIB)

        final_fs_bytes = _align_up(max(desired_part_bytes, safe_min_part_bytes), 4 * MIB)

        if final_fs_bytes >= target_part["size"] - (5 * GIB):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=(
                    f"Safe minimum FS size ({round(safe_min_part_bytes / GIB, 1)} GiB) is too close to "
                    f"current partition size ({round(target_part['size'] / GIB, 1)} GiB); skipping Tier 1 in-place shrink"
                ),
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=target_part_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Shrink filesystem FIRST (before touching partition table so failures leave partition table intact)
        _emit(45, f"shrink_fs_{fs_type}")
        if fs_type == "ntfs":
            ntfs_force_flags = ["--force", "--force"] if ntfs_double_force else ["--force"]
            rc_sh, out_sh, err_sh = _run_cmd(
                ["ntfsresize", *ntfs_force_flags, "--no-progress-bar", "--size", str(final_fs_bytes), target_part_node],
                timeout=3600,
                input_text="y\n",
            )
            if rc_sh != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"ntfsresize failed (rc={rc_sh}): {(err_sh or out_sh).strip()[:240]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    dropped_trailing_partitions=dropped_parts,
                    duration_ms=int((time.time() - started) * 1000),
                )
        else:
            final_fs_kib = final_fs_bytes // 1024
            rc_sh, out_sh, err_sh = _run_cmd(
                ["resize2fs", target_part_node, f"{final_fs_kib}K"],
                timeout=3600,
            )
            if rc_sh != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"resize2fs failed (rc={rc_sh}): {(err_sh or out_sh).strip()[:240]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    dropped_trailing_partitions=dropped_parts,
                    duration_ms=int((time.time() - started) * 1000),
                )

        # Shrink partition entry (leave 64 MiB cushion beyond FS end)
        _emit(75, "shrink_partition_table")
        if used_kpartx and shutil.which("kpartx") is not None:
            # Release device-mapper partition mappings before modifying partition table
            _run_cmd(["kpartx", "-d", nbd_dev], timeout=30)
            used_kpartx = False
        if table_type == "gpt" and shutil.which("sgdisk") is not None:
            # Ensure GPT backup header is consistent before parted rm/resizepart (avoids Fix/Ignore prompt)
            _run_cmd(["sgdisk", "-e", nbd_dev], timeout=60)
        # Drop trailing recovery/OEM partitions on staging copy if needed
        for tp in reversed(trailing):
            rc_rm, _, err_rm = _run_cmd(["parted", "-s", nbd_dev, "rm", str(tp["number"])], timeout=60)
            if rc_rm == 0:
                dropped_parts.append(tp["number"])
            else:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Failed to remove trailing recovery partition {tp['number']}: {err_rm.strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=target_part_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
        new_part_end_bytes = target_part["start"] + final_fs_bytes + (64 * MIB)
        rc_rp2, out_rp2, err_rp2 = _run_cmd(
            ["parted", "---pretend-input-tty", nbd_dev, "unit", "B", "resizepart", str(target_num), f"{new_part_end_bytes}B"],
            timeout=120,
            input_text="Yes\n",
        )
        if rc_rp2 != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"parted resizepart failed (rc={rc_rp2}): {(err_rp2 or out_rp2).strip()[:240]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=target_part_node,
                dropped_trailing_partitions=dropped_parts,
                duration_ms=int((time.time() - started) * 1000),
            )

        new_disk_bytes = _align_up(new_part_end_bytes + (32 * MIB), GIB)
        if new_disk_bytes >= orig_vsize:
            new_disk_bytes = orig_vsize
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason="Aligned shrunk disk size did not reduce virtual size",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=target_part_node,
                dropped_trailing_partitions=dropped_parts,
                duration_ms=int((time.time() - started) * 1000),
            )
    finally:
        if used_kpartx and shutil.which("kpartx") is not None:
            _run_cmd(["kpartx", "-d", nbd_dev], timeout=30)
        _disconnect_nbd_and_wait(nbd_dev, qcow2_path=qcow2_path)

    # Shrink QCOW2 virtual size
    _emit(85, "shrink_qemu_img_resize")
    rc_qr, out_qr, err_qr = _run_cmd(
        ["qemu-img", "resize", "--shrink", "-f", "qcow2", qcow2_path, str(new_disk_bytes)],
        timeout=300,
    )
    if rc_qr != 0:
        return DiskShrinkResult(
            attempted=True,
            shrunk=False,
            skipped=True,
            reason=f"qemu-img resize --shrink failed (rc={rc_qr}): {(err_qr or out_qr).strip()[:240]}",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            filesystem_type=fs_type,
            target_partition=target_part_node,
            dropped_trailing_partitions=dropped_parts,
            duration_ms=int((time.time() - started) * 1000),
        )

    # Relocate backup GPT header to the new end of disk if GPT
    if table_type == "gpt" and shutil.which("sgdisk") is not None:
        _emit(92, "shrink_fix_gpt_backup")
        rc_reconn, _, _ = _run_cmd(["qemu-nbd", f"--connect={nbd_dev}", "--format=qcow2", qcow2_path], timeout=60)
        if rc_reconn == 0:
            try:
                _run_cmd(["sgdisk", "-e", nbd_dev], timeout=60)
            finally:
                _disconnect_nbd_and_wait(nbd_dev)

    _emit(100, "shrink_completed")
    return DiskShrinkResult(
        attempted=True,
        shrunk=True,
        skipped=False,
        reason="ok",
        original_virtual_bytes=orig_vsize,
        final_virtual_bytes=new_disk_bytes,
        filesystem_type=fs_type,
        target_partition=target_part_node,
        dropped_trailing_partitions=dropped_parts,
        duration_ms=int((time.time() - started) * 1000),
        method="tier1_inplace",
    )


def _parse_gpt_disk_guid(sgdisk_out: str) -> Optional[str]:
    m = re.search(r"Disk identifier \(GUID\):\s*([0-9A-Fa-f-]+)", sgdisk_out or "")
    return m.group(1).strip() if m else None


def _parse_gpt_part_guids(sgdisk_info_out: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (partition_type_guid, partition_unique_guid) from `sgdisk -i <num> <dev>`."""
    m_type = re.search(r"Partition GUID code:\s*([0-9A-Fa-f-]+)", sgdisk_info_out or "")
    m_uniq = re.search(r"Partition unique GUID:\s*([0-9A-Fa-f-]+)", sgdisk_info_out or "")
    return (m_type.group(1).strip() if m_type else None, m_uniq.group(1).strip() if m_uniq else None)


def _resolve_part_node(nbd_dev: str, part_num: int, used_kpartx: bool) -> Tuple[Optional[str], bool]:
    """Wait for /dev/nbdXpN or fall back to kpartx /dev/mapper/nbdXpN."""
    node = _wait_for_partition_node(nbd_dev, part_num, timeout_s=4.0) or f"{nbd_dev}p{part_num}"
    if os.path.exists(node):
        return node, used_kpartx
    if shutil.which("kpartx") is not None:
        if not used_kpartx:
            rc_kp, _, _ = _run_cmd(["kpartx", "-av", nbd_dev], timeout=30)
            if rc_kp == 0:
                used_kpartx = True
                time.sleep(0.5)
        mapper_node = f"/dev/mapper/{os.path.basename(nbd_dev)}p{part_num}"
        if os.path.exists(mapper_node):
            return mapper_node, used_kpartx
    return None, used_kpartx


def rebuild_qcow2_to_target_size(
    *,
    qcow2_path: str,
    target_gib: int,
    progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
) -> DiskShrinkResult:
    """
    Tier 2: New Target Disk Rebuild.

    Creates a brand-new `target_gib` QCOW2 image from scratch, replicates GPT/MBR
    identifiers and leading boot/EFI/MSR/System Reserved partitions sector-for-sector,
    and migrates only actual used data of the main OS/data partition via:
      - Windows NTFS: `wimlib-imagex capture` -> `apply` (preserves 100% NTFS ACLs,
        reparse points, hardlinks, ADS) or `ntfs-3g` + `rsync` fallback.
      - Linux ext2/3/4 & XFS: `mkfs.ext4`/`mkfs.xfs` (preserving UUID/Label) + `rsync -aHAX`.

    Solves cases where Tier 1 in-place shrink cannot reach `target_gib` (e.g. XFS,
    NTFS unmovable metadata near end of a 2 TB disk, or non-droppable trailing partitions).
    """
    started = time.time()

    def _emit(pct: int, sub: str) -> None:
        if progress_callback:
            try:
                progress_callback(pct, 100, 0.0, sub)
            except Exception:
                pass

    rc_info, out_info, err_info = _run_cmd(["qemu-img", "info", "-U", "--output=json", qcow2_path], timeout=60)
    if rc_info != 0:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason=f"Tier 2 rebuild: qemu-img info failed: {err_info.strip()[:200]}",
            original_virtual_bytes=0,
            final_virtual_bytes=0,
            duration_ms=int((time.time() - started) * 1000),
        )
    orig_vsize = int(json.loads(out_info).get("virtual-size", 0))
    target_bytes = int(target_gib) * GIB
    if orig_vsize <= 0 or target_bytes >= orig_vsize - (5 * GIB):
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason="Tier 2 rebuild: target size is not at least 5 GiB smaller than original virtual size",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    ok_rt, rt_msg = check_shrink_runtime_available()
    if not ok_rt:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason=f"Tier 2 rebuild unavailable: {rt_msg}",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )

    free_nbds = _find_free_nbd_devices(2)
    if len(free_nbds) < 2:
        return DiskShrinkResult(
            attempted=False,
            shrunk=False,
            skipped=True,
            reason="Tier 2 rebuild requires 2 free /dev/nbd* devices",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            duration_ms=int((time.time() - started) * 1000),
        )
    src_nbd, dst_nbd = free_nbds[0], free_nbds[1]
    rebuild_path = f"{qcow2_path}.rebuild.qcow2"
    tmp_dir = tempfile.mkdtemp(prefix="p2v-rebuild-")
    src_connected = False
    dst_connected = False
    src_kpartx = False
    dst_kpartx = False
    src_mnt = ""
    dst_mnt = ""
    fs_type = ""
    target_part_node = ""

    try:
        _emit(5, "rebuild_create_target_qcow2")
        rc_cr, _, err_cr = _run_cmd(
            ["qemu-img", "create", "-f", "qcow2", rebuild_path, str(target_bytes)],
            timeout=120,
        )
        if rc_cr != 0 or not os.path.exists(rebuild_path):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: qemu-img create failed: {err_cr.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )

        rc_sc, _, err_sc = 1, "", ""
        escaped_path = qcow2_path.replace(",", ",,")
        for _conn_try in range(4):
            # Use file.locking=off on read-only source open so advisory write-lock races cannot block Tier 2 rebuild
            rc_sc, _, err_sc = _run_cmd(
                [
                    "qemu-nbd",
                    f"--connect={src_nbd}",
                    "--read-only",
                    "--image-opts",
                    f"driver=qcow2,file.driver=file,file.filename={escaped_path},file.locking=off",
                ],
                timeout=60,
            )
            if rc_sc == 0:
                break
            if "lock" not in (err_sc or "").lower() or _conn_try == 3:
                break
            _kill_lingering_qemu_nbd(src_nbd, qcow2_path=qcow2_path)
            time.sleep(1.5)
        if rc_sc != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: source qemu-nbd connect failed: {err_sc.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )
        src_connected = True

        rc_dc, _, err_dc = _run_cmd(
            ["qemu-nbd", f"--connect={dst_nbd}", "--format=qcow2", rebuild_path],
            timeout=60,
        )
        if rc_dc != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: target qemu-nbd connect failed: {err_dc.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )
        dst_connected = True

        _run_cmd(["partprobe", src_nbd], timeout=30)
        if shutil.which("partx") is not None:
            _run_cmd(["partx", "-u", src_nbd], timeout=30)
        time.sleep(0.5)

        rc_p, out_p, err_p = _run_cmd(["parted", "-s", "-m", src_nbd, "unit", "B", "print"], timeout=60)
        if rc_p != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: parted inspect failed: {err_p.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )
        table_type, _, partitions = _parse_parted_machine_output(out_p)
        if table_type not in ("gpt", "msdos") or not partitions:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: unsupported partition table '{table_type}'",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )

        partitions_sorted = sorted(partitions, key=lambda p: p["start"])
        main_part = max(partitions_sorted, key=lambda p: p["size"])
        leading_parts = [p for p in partitions_sorted if p["end"] < main_part["start"]]

        src_main_node, src_kpartx = _resolve_part_node(src_nbd, main_part["number"], src_kpartx)
        if not src_main_node:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: source partition node for part {main_part['number']} did not appear",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                duration_ms=int((time.time() - started) * 1000),
            )
        target_part_node = src_main_node

        rc_blk, out_blk, _ = _run_cmd(["blkid", "-o", "value", "-s", "TYPE", src_main_node], timeout=30)
        fs_type = (out_blk.strip() if rc_blk == 0 else main_part.get("fs") or "").lower()
        if fs_type not in ("ntfs", "ext4", "ext3", "ext2", "xfs"):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: filesystem '{fs_type or 'unknown'}' is not supported for target disk rebuild",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=src_main_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        # Verify leading partitions + minimum space fit inside target_bytes
        leading_end = max((p["end"] for p in leading_parts), default=1 * MIB)
        main_start = _align_up(leading_end + 1, 1 * MIB)
        main_end = target_bytes - (32 * MIB)
        if main_end <= main_start + (4 * GIB):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: target size ({target_gib} GiB) is too small for boot partitions + OS volume",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=src_main_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        # 1. Initialize partition table on dst_nbd preserving disk GUID (GPT)
        _emit(15, "rebuild_partition_table")
        rc_mk, _, err_mk = _run_cmd(["parted", "-s", dst_nbd, "mklabel", table_type], timeout=60)
        if rc_mk != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: parted mklabel {table_type} failed: {err_mk.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=src_main_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        if table_type == "gpt" and shutil.which("sgdisk") is not None:
            rc_sgp, out_sgp, _ = _run_cmd(["sgdisk", "-p", src_nbd], timeout=30)
            if rc_sgp == 0:
                disk_guid = _parse_gpt_disk_guid(out_sgp)
                if disk_guid:
                    _run_cmd(["sgdisk", "-U", disk_guid, dst_nbd], timeout=30)

        # 2. Re-create leading boot/EFI/MSR/System Reserved partitions & main partition
        part_map: List[Tuple[Dict[str, Any], int]] = []
        dst_part_idx = 0
        for lp in leading_parts:
            dst_part_idx += 1
            rc_lp, _, err_lp = _run_cmd(
                [
                    "parted", "-s", dst_nbd, "unit", "B", "mkpart",
                    (lp["name"] or "primary") if table_type == "gpt" else "primary",
                    f"{lp['start']}B", f"{lp['end']}B",
                ],
                timeout=60,
            )
            if rc_lp != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: failed to recreate boot partition {lp['number']}: {err_lp.strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            for fl in lp.get("flags") or []:
                if fl in ("boot", "esp", "msftres", "msftdata", "bios_grub"):
                    _run_cmd(["parted", "-s", dst_nbd, "set", str(dst_part_idx), fl, "on"], timeout=30)
            if table_type == "gpt" and shutil.which("sgdisk") is not None:
                rc_sgi, out_sgi, _ = _run_cmd(["sgdisk", "-i", str(lp["number"]), src_nbd], timeout=30)
                if rc_sgi == 0:
                    t_guid, u_guid = _parse_gpt_part_guids(out_sgi)
                    if t_guid:
                        _run_cmd(["sgdisk", f"-t={dst_part_idx}:{t_guid}", dst_nbd], timeout=30)
                    if u_guid:
                        _run_cmd(["sgdisk", f"-u={dst_part_idx}:{u_guid}", dst_nbd], timeout=30)
            part_map.append((lp, dst_part_idx))

        # Main OS/data partition
        dst_main_idx = dst_part_idx + 1
        rc_mp, _, err_mp = _run_cmd(
            [
                "parted", "-s", dst_nbd, "unit", "B", "mkpart",
                (main_part["name"] or "primary") if table_type == "gpt" else "primary",
                f"{main_start}B", f"{main_end}B",
            ],
            timeout=60,
        )
        if rc_mp != 0:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: failed to create target main partition: {err_mp.strip()[:200]}",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=src_main_node,
                duration_ms=int((time.time() - started) * 1000),
            )
        for fl in main_part.get("flags") or []:
            if fl in ("boot", "msftdata"):
                _run_cmd(["parted", "-s", dst_nbd, "set", str(dst_main_idx), fl, "on"], timeout=30)
        if table_type == "gpt" and shutil.which("sgdisk") is not None:
            rc_sgm, out_sgm, _ = _run_cmd(["sgdisk", "-i", str(main_part["number"]), src_nbd], timeout=30)
            if rc_sgm == 0:
                t_guid, u_guid = _parse_gpt_part_guids(out_sgm)
                if t_guid:
                    _run_cmd(["sgdisk", f"-t={dst_main_idx}:{t_guid}", dst_nbd], timeout=30)
                if u_guid:
                    _run_cmd(["sgdisk", f"-u={dst_main_idx}:{u_guid}", dst_nbd], timeout=30)

        _run_cmd(["partprobe", dst_nbd], timeout=30)
        if shutil.which("partx") is not None:
            _run_cmd(["partx", "-u", dst_nbd], timeout=30)
        time.sleep(0.5)

        # 3. Copy leading boot/EFI/MSR/System Reserved partitions sector-for-sector
        _emit(28, "rebuild_copy_boot_partitions")
        for lp, dst_idx in part_map:
            src_lp_node, src_kpartx = _resolve_part_node(src_nbd, lp["number"], src_kpartx)
            dst_lp_node, dst_kpartx = _resolve_part_node(dst_nbd, dst_idx, dst_kpartx)
            if not src_lp_node or not dst_lp_node:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: boot partition device nodes unavailable ({lp['number']} -> {dst_idx})",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            rc_dd, _, err_dd = _run_cmd(
                ["dd", f"if={src_lp_node}", f"of={dst_lp_node}", "bs=4M", "status=none"],
                timeout=600,
            )
            if rc_dd != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: dd boot partition {lp['number']} failed: {err_dd.strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )

        # 4. Format & migrate main OS/data partition
        dst_main_node, dst_kpartx = _resolve_part_node(dst_nbd, dst_main_idx, dst_kpartx)
        if not dst_main_node:
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=f"Tier 2 rebuild: target main partition node {dst_main_idx} did not appear",
                original_virtual_bytes=orig_vsize,
                final_virtual_bytes=orig_vsize,
                filesystem_type=fs_type,
                target_partition=src_main_node,
                duration_ms=int((time.time() - started) * 1000),
            )

        rc_lbl, out_lbl, _ = _run_cmd(["blkid", "-o", "value", "-s", "LABEL", src_main_node], timeout=30)
        vol_label = out_lbl.strip() if rc_lbl == 0 else ""
        rc_uid, out_uid, _ = _run_cmd(["blkid", "-o", "value", "-s", "UUID", src_main_node], timeout=30)
        vol_uuid = out_uid.strip() if rc_uid == 0 else ""

        _emit(42, f"rebuild_migrate_{fs_type}")
        if fs_type == "ntfs":
            if shutil.which("mkntfs") is None:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason="Tier 2 rebuild: mkntfs binary not installed in worker container",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            mkntfs_cmd = ["mkntfs", "-f", "-Q"]
            if vol_label:
                mkntfs_cmd += ["-L", vol_label]
            mkntfs_cmd.append(dst_main_node)
            rc_fmt, _, err_fmt = _run_cmd(mkntfs_cmd, timeout=300)
            if rc_fmt != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: mkntfs failed: {err_fmt.strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )

            wim_succeeded = False
            wim_err = ""
            # Check /tmp free space before writing an uncompressed intermediate .wim file (~size of source QCOW2).
            # When free space is tight, skip intermediate .wim and stream directly via ntfs-3g + rsync (saves 100~250 GiB).
            wim_space_ok = True
            try:
                src_qcow_bytes = os.path.getsize(qcow2_path) if os.path.isfile(qcow2_path) else 0
                free_tmp_bytes = shutil.disk_usage(tmp_dir).free
                need_wim_bytes = max(int(src_qcow_bytes * 1.25), int(target_bytes * 0.85))
                if src_qcow_bytes > 0 and free_tmp_bytes < need_wim_bytes:
                    wim_space_ok = False
                    wim_err = (
                        f"skipped intermediate wimlib capture due to low /tmp free space "
                        f"({round(free_tmp_bytes / GIB, 1)} GiB free < {round(need_wim_bytes / GIB, 1)} GiB needed)"
                    )
            except OSError:
                pass

            if wim_space_ok and shutil.which("wimlib-imagex") is not None:
                # Native NTFS block-to-WIM-to-NTFS transfer preserving 100% Windows ACLs, Reparse Points & ADS
                wim_path = os.path.join(tmp_dir, "os_volume.wim")
                rc_cap, out_cap, err_cap = _run_cmd(
                    ["wimlib-imagex", "capture", src_main_node, wim_path, "GlideStackOS", "--compress=none"],
                    timeout=7200,
                )
                if rc_cap == 0:
                    _emit(72, "rebuild_apply_ntfs_wim")
                    rc_app, out_app, err_app = _run_cmd(
                        ["wimlib-imagex", "apply", wim_path, "1", dst_main_node],
                        timeout=7200,
                    )
                    if rc_app == 0:
                        wim_succeeded = True
                    else:
                        wim_err = f"wimlib-imagex apply failed (rc={rc_app}): {(err_app or out_app).strip()[-240:]}"
                else:
                    wim_err = f"wimlib-imagex capture failed (rc={rc_cap}): {(err_cap or out_cap).strip()[-240:]}"
                if os.path.exists(wim_path):
                    try:
                        os.remove(wim_path)
                    except OSError:
                        pass

            if not wim_succeeded:
                if shutil.which("ntfs-3g") is not None and shutil.which("rsync") is not None:
                    # Fallback when wimlib-imagex is absent or rejected inconsistent/cross-linked source NTFS clusters:
                    # Mount source NTFS read-only (force) and copy all files onto a freshly formatted clean target NTFS.
                    src_mnt = os.path.join(tmp_dir, "src_mnt")
                    dst_mnt = os.path.join(tmp_dir, "dst_mnt")
                    os.makedirs(src_mnt, exist_ok=True)
                    os.makedirs(dst_mnt, exist_ok=True)
                    rc_ms, _, err_ms = _run_cmd(["ntfs-3g", "-o", "ro,force", src_main_node, src_mnt], timeout=120)
                    if rc_ms != 0:
                        rc_ms, _, err_ms = _run_cmd(["ntfs-3g", "-o", "ro", src_main_node, src_mnt], timeout=120)
                    rc_md, _, err_md = _run_cmd(["ntfs-3g", "-o", "rw", dst_main_node, dst_mnt], timeout=120)
                    if rc_ms != 0 or rc_md != 0:
                        return DiskShrinkResult(
                            attempted=True,
                            shrunk=False,
                            skipped=True,
                            reason=f"Tier 2 rebuild: {wim_err}; ntfs-3g fallback mount failed: {(err_ms or err_md).strip()[:200]}",
                            original_virtual_bytes=orig_vsize,
                            final_virtual_bytes=orig_vsize,
                            filesystem_type=fs_type,
                            target_partition=src_main_node,
                            duration_ms=int((time.time() - started) * 1000),
                        )
                    _emit(72, "rebuild_rsync_ntfs_fallback")
                    rc_rs, out_rs, err_rs = _run_cmd(
                        [
                            "rsync", "-aHAX", "--numeric-ids", "--ignore-errors",
                            "--exclude=/pagefile.sys", "--exclude=/hiberfil.sys", "--exclude=/swapfile.sys",
                            f"{src_mnt}/", f"{dst_mnt}/",
                        ],
                        timeout=7200,
                    )
                    if rc_rs not in (0, 23, 24):
                        return DiskShrinkResult(
                            attempted=True,
                            shrunk=False,
                            skipped=True,
                            reason=f"Tier 2 rebuild: {wim_err}; NTFS rsync fallback failed (rc={rc_rs}): {(err_rs or out_rs).strip()[-240:]}",
                            original_virtual_bytes=orig_vsize,
                            final_virtual_bytes=orig_vsize,
                            filesystem_type=fs_type,
                            target_partition=src_main_node,
                            duration_ms=int((time.time() - started) * 1000),
                        )
                else:
                    return DiskShrinkResult(
                        attempted=True,
                        shrunk=False,
                        skipped=True,
                        reason=f"Tier 2 rebuild: {wim_err or 'neither wimlib-imagex nor ntfs-3g+rsync is installed in worker container'}",
                        original_virtual_bytes=orig_vsize,
                        final_virtual_bytes=orig_vsize,
                        filesystem_type=fs_type,
                        target_partition=src_main_node,
                        duration_ms=int((time.time() - started) * 1000),
                    )
        else:
            # Linux ext2/3/4 & XFS rebuild preserving original UUID and Label
            if shutil.which("rsync") is None:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason="Tier 2 rebuild: rsync not installed in worker container",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            if fs_type == "xfs":
                if shutil.which("mkfs.xfs") is None:
                    return DiskShrinkResult(
                        attempted=True,
                        shrunk=False,
                        skipped=True,
                        reason="Tier 2 rebuild: mkfs.xfs not installed in worker container",
                        original_virtual_bytes=orig_vsize,
                        final_virtual_bytes=orig_vsize,
                        filesystem_type=fs_type,
                        target_partition=src_main_node,
                        duration_ms=int((time.time() - started) * 1000),
                    )
                fmt_cmd = ["mkfs.xfs", "-f"]
                if vol_uuid:
                    fmt_cmd += ["-m", f"uuid={vol_uuid}"]
                if vol_label:
                    fmt_cmd += ["-L", vol_label[:12]]
                fmt_cmd.append(dst_main_node)
            else:
                mkfs_bin = f"mkfs.{fs_type}"
                if shutil.which(mkfs_bin) is None:
                    mkfs_bin = "mkfs.ext4"
                fmt_cmd = [mkfs_bin, "-F"]
                if vol_uuid:
                    fmt_cmd += ["-U", vol_uuid]
                if vol_label:
                    fmt_cmd += ["-L", vol_label[:16]]
                fmt_cmd.append(dst_main_node)

            rc_fmt, _, err_fmt = _run_cmd(fmt_cmd, timeout=300)
            if rc_fmt != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: {fmt_cmd[0]} failed: {err_fmt.strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            src_mnt = os.path.join(tmp_dir, "src_mnt")
            dst_mnt = os.path.join(tmp_dir, "dst_mnt")
            os.makedirs(src_mnt, exist_ok=True)
            os.makedirs(dst_mnt, exist_ok=True)
            src_mount_opts = "ro,nouuid" if fs_type == "xfs" else "ro"
            rc_ms, _, err_ms = _run_cmd(["mount", "-o", src_mount_opts, src_main_node, src_mnt], timeout=120)
            rc_md, _, err_md = _run_cmd(["mount", dst_main_node, dst_mnt], timeout=120)
            if rc_ms != 0 or rc_md != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: Linux mount failed: {(err_ms or err_md).strip()[:200]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )
            rc_rs, out_rs, err_rs = _run_cmd(
                ["rsync", "-aHAX", "--numeric-ids", "--one-file-system", f"{src_mnt}/", f"{dst_mnt}/"],
                timeout=7200,
            )
            if rc_rs not in (0, 23, 24):
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"Tier 2 rebuild: Linux rsync failed (rc={rc_rs}): {(err_rs or out_rs).strip()[:240]}",
                    original_virtual_bytes=orig_vsize,
                    final_virtual_bytes=orig_vsize,
                    filesystem_type=fs_type,
                    target_partition=src_main_node,
                    duration_ms=int((time.time() - started) * 1000),
                )

    finally:
        if dst_mnt:
            _run_cmd(["umount", dst_mnt], timeout=60)
        if src_mnt:
            _run_cmd(["umount", src_mnt], timeout=60)
        if dst_kpartx and shutil.which("kpartx") is not None:
            _run_cmd(["kpartx", "-d", dst_nbd], timeout=30)
        if src_kpartx and shutil.which("kpartx") is not None:
            _run_cmd(["kpartx", "-d", src_nbd], timeout=30)
        if dst_connected:
            _disconnect_nbd_and_wait(dst_nbd)
        if src_connected:
            _disconnect_nbd_and_wait(src_nbd)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # Verify rebuilt QCOW2 integrity and replace target image atomically
    _emit(92, "rebuild_verify_qcow2")
    rc_chk, out_chk, err_chk = _run_cmd(["qemu-img", "check", "--output=json", rebuild_path], timeout=300)
    if rc_chk != 0:
        try:
            os.remove(rebuild_path)
        except OSError:
            pass
        return DiskShrinkResult(
            attempted=True,
            shrunk=False,
            skipped=True,
            reason=f"Tier 2 rebuild: qemu-img check failed: {(err_chk or out_chk).strip()[:200]}",
            original_virtual_bytes=orig_vsize,
            final_virtual_bytes=orig_vsize,
            filesystem_type=fs_type,
            target_partition=target_part_node,
            duration_ms=int((time.time() - started) * 1000),
        )

    os.replace(rebuild_path, qcow2_path)
    _emit(100, "rebuild_completed")
    return DiskShrinkResult(
        attempted=True,
        shrunk=True,
        skipped=False,
        reason="ok (Tier 2 target disk rebuild)",
        original_virtual_bytes=orig_vsize,
        final_virtual_bytes=target_bytes,
        filesystem_type=fs_type,
        target_partition=target_part_node,
        duration_ms=int((time.time() - started) * 1000),
        method="tier2_rebuild",
    )


def shrink_qcow2_image_offline(
    *,
    qcow2_path: str,
    target_gib: int,
    drop_trailing_recovery: bool = True,
    allow_tier2_rebuild: bool = True,
    progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
) -> DiskShrinkResult:
    """
    2-Tier Offline Disk Shrink Orchestrator:
      - Tier 1: Fast in-place shrink (NTFS pre-clean + ntfsresize/resize2fs + parted + qemu-img resize --shrink).
      - Tier 2 (automatic fallback): New Target Disk Rebuild (creates a fresh `target_gib` QCOW2,
        copies boot/EFI partitions sector-for-sector, migrates actual data via wimlib-imagex / rsync).
        Handles XFS, NTFS unmovable metadata near end of 2 TB disks, and complex trailing partitions.
    """
    t1 = _shrink_qcow2_tier1_inplace(
        qcow2_path=qcow2_path,
        target_gib=target_gib,
        drop_trailing_recovery=drop_trailing_recovery,
        progress_callback=progress_callback,
    )
    if t1.shrunk:
        return t1

    if not allow_tier2_rebuild:
        return t1

    # Only invoke Tier 2 when Tier 1 was skipped/unable to shrink the image
    t2 = rebuild_qcow2_to_target_size(
        qcow2_path=qcow2_path,
        target_gib=target_gib,
        progress_callback=progress_callback,
    )
    if t2.shrunk:
        t2.tier1_skip_reason = t1.reason
        return t2

    # Both Tier 1 and Tier 2 failed/skipped -> surface combined diagnostic reason
    t1.tier1_skip_reason = t1.reason
    t1.reason = f"Tier 1 skipped ({t1.reason}); Tier 2 rebuild skipped ({t2.reason})"
    return t1
