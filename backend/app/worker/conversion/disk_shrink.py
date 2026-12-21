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
import math
import os
import re
import shutil
import subprocess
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


def _find_free_nbd_device() -> Optional[str]:
    candidates = sorted(
        [d for d in glob.glob("/dev/nbd[0-9]*") if re.fullmatch(r"/dev/nbd\d+", d)],
        key=lambda x: int(x.replace("/dev/nbd", "")),
    )
    for dev in candidates:
        name = os.path.basename(dev)
        pid_file = f"/sys/block/{name}/pid"
        if not os.path.exists(pid_file):
            return dev
    return None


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


def shrink_qcow2_image_offline(
    *,
    qcow2_path: str,
    target_gib: int,
    drop_trailing_recovery: bool = True,
    progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
) -> DiskShrinkResult:
    """
    Shrink an uncompressed writable QCOW2 staging image in place via qemu-nbd +
    ntfsresize / resize2fs + parted + sgdisk + qemu-img resize --shrink.

    Never raises for expected non-shrinkable conditions (XFS, LVM, missing nbd);
    instead returns DiskShrinkResult(shrunk=False, skipped=True, reason=...).
    """
    started = time.time()

    def _emit(pct: int, sub: str) -> None:
        if progress_callback:
            try:
                progress_callback(pct, 100, 0.0, sub)
            except Exception:
                pass

    # 1. Inspect current virtual size
    rc_info, out_info, err_info = _run_cmd(["qemu-img", "info", "--output=json", qcow2_path], timeout=60)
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
                # Clear dirty flag via ntfsfix -d (staging copy only) and retry with --force --force.
                if shutil.which("ntfsfix") is not None:
                    _run_cmd(["ntfsfix", "-d", target_part_node], timeout=120)
                rc_ni2, out_ni2, err_ni2 = _run_cmd(
                    ["ntfsresize", "--info", "--force", "--force", "--no-action", target_part_node],
                    timeout=600,
                )
                if rc_ni2 == 0:
                    rc_ni, out_ni, err_ni = rc_ni2, out_ni2, err_ni2
                    ntfs_double_force = True
            if rc_ni != 0:
                return DiskShrinkResult(
                    attempted=True,
                    shrunk=False,
                    skipped=True,
                    reason=f"ntfsresize --info failed (rc={rc_ni}): {(err_ni or out_ni).strip()[:240]}",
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
        final_fs_bytes = _align_up(max(desired_part_bytes, safe_min_part_bytes), 4 * MIB)

        if final_fs_bytes >= target_part["size"] - (5 * GIB):
            return DiskShrinkResult(
                attempted=True,
                shrunk=False,
                skipped=True,
                reason=(
                    f"Safe minimum FS size ({round(safe_min_part_bytes / GIB, 1)} GiB) is too close to "
                    f"current partition size ({round(target_part['size'] / GIB, 1)} GiB); skipping shrink"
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
        _run_cmd(["qemu-nbd", f"--disconnect={nbd_dev}"], timeout=60)
        time.sleep(0.5)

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
                _run_cmd(["qemu-nbd", f"--disconnect={nbd_dev}"], timeout=60)
                time.sleep(0.3)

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
    )
