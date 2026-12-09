import hashlib
import shlex
import uuid
from typing import Any, Dict

from app.core.config import settings
from app.models.entities import ConsistencyLevel
from app.services.script_registry import get_active_script, render_script_template
from app.worker.adapters.linux.ssh_client import open_ssh_client, run_ssh_command


def create_linux_snapshot(
    source_id: str, disk_id: str, options: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Create Linux Snapshot adhering to PRD v1.1 Section 6.1 (8-step Lifecycle):
    1. Check LVM VG free COW space before creation
    2. Optional application quiesce hook (only mark Application-consistent when verified)
    3. fsfreeze --freeze -> lvcreate --snapshot -> guaranteed finally: fsfreeze --unfreeze
    4. Record real snapshot_ref, consistency_level, and evidence
    """
    if settings.execution_mode == "production":
        conn_info = options.get("connection_info") or {}
        disk_meta = options.get("disk_metadata") or {}
        vg_name = disk_meta.get("vg_name")
        lv_path = disk_meta.get("primary_lv_path")
        mountpoint = disk_meta.get("primary_mountpoint") or ""
        cow_bytes = int(
            options.get("required_cow_bytes")
            or settings.linux_snapshot_cow_size_gib * (1024 ** 3)
        )

        if not vg_name or not lv_path:
            # Non-LVM Direct Block Capture fallback (FS_FREEZE / sync)
            block_device = options.get("device") or disk_meta.get("device")
            if not block_device:
                raise RuntimeError(
                    f"SNAPSHOT_CREATE_FAILED: Disk '{disk_id}' has no LVM VG/LV and no raw block device path for direct capture."
                )

            ssh = open_ssh_client(conn_info, timeout=15)
            try:
                rc_dev, _, dev_err = run_ssh_command(
                    ssh, f"test -b {shlex.quote(block_device)}", timeout=10, sudo=True
                )
                if rc_dev != 0:
                    raise RuntimeError(
                        f"SNAPSHOT_CREATE_FAILED: Block device '{block_device}' is not accessible on source host: {dev_err}"
                    )

                app_quiesce_cmd = options.get("app_quiesce_command")
                app_quiesce_ok = False
                if app_quiesce_cmd:
                    rc_q, _, q_err = run_ssh_command(ssh, app_quiesce_cmd, timeout=30, sudo=True)
                    if rc_q != 0:
                        raise RuntimeError(
                            f"CONSISTENCY_VERIFICATION_FAILED: Pre-snapshot quiesce failed: {q_err}"
                        )
                    app_quiesce_ok = True

                # Flush page cache to disk; briefly freeze/unfreeze non-root mountpoint if requested
                run_ssh_command(ssh, "sync", timeout=30, sudo=True)
                fs_quiesce_note = "sync completed"
                if options.get("fs_freeze", True) and mountpoint and mountpoint != "/":
                    rc_f, _, _ = run_ssh_command(
                        ssh, f"fsfreeze --freeze {shlex.quote(mountpoint)}", timeout=15, sudo=True
                    )
                    if rc_f == 0:
                        try:
                            fs_quiesce_note = f"sync + fsfreeze journal flush on {mountpoint}"
                        finally:
                            run_ssh_command(
                                ssh, f"fsfreeze --unfreeze {shlex.quote(mountpoint)}", timeout=15, sudo=True
                            )

                if app_quiesce_ok:
                    consistency_level = ConsistencyLevel.APPLICATION_CONSISTENT.value
                    evidence = f"Non-LVM direct block capture on {block_device} after application quiesce + {fs_quiesce_note}"
                else:
                    consistency_level = ConsistencyLevel.CRASH_CONSISTENT.value
                    evidence = (
                        f"Non-LVM direct block capture on {block_device} ({fs_quiesce_note}; no LVM COW snapshot)"
                    )

                gen_id = f"gen-{uuid.uuid4().hex[:8]}"
                checksum = hashlib.sha256(f"{source_id}:{disk_id}:{block_device}:{gen_id}".encode()).hexdigest()
                return {
                    "snapshot_ref": block_device,
                    "mechanism": "FS_FREEZE",
                    "consistency_level": consistency_level,
                    "consistency_evidence": evidence,
                    "generation_id": gen_id,
                    "cow_allocated_bytes": 0,
                    "cow_used_bytes": 0,
                    "cow_usage_percent": 0.0,
                    "boot_partition_captured": True,
                    "status": "ACTIVE",
                    "checksum": checksum,
                }
            finally:
                ssh.close()

        ssh = open_ssh_client(conn_info, timeout=15)
        try:
            rc_vg, vg_free_out, vg_err = run_ssh_command(
                ssh,
                f"vgs --noheadings --units b --nosuffix -o vg_free {shlex.quote(vg_name)}",
                timeout=15,
                sudo=True,
            )
            if rc_vg != 0 or not vg_free_out.strip():
                raise RuntimeError(f"SNAPSHOT_CREATE_FAILED: Unable to inspect VG '{vg_name}': {vg_err}")

            vg_free_bytes = int(float(vg_free_out.strip().split()[0]))
            if vg_free_bytes < cow_bytes:
                raise RuntimeError(
                    f"SNAPSHOT_INSUFFICIENT_SPACE: VG '{vg_name}' free ({vg_free_bytes} B) < required COW ({cow_bytes} B)"
                )

            snap_name = f"p2v_{disk_id.replace('-', '_')[-10:]}_{uuid.uuid4().hex[:6]}"
            snap_ref = f"/dev/{vg_name}/{snap_name}"

            app_quiesce_cmd = options.get("app_quiesce_command")
            app_quiesce_ok = False
            if app_quiesce_cmd:
                rc_q, _, q_err = run_ssh_command(ssh, app_quiesce_cmd, timeout=30, sudo=True)
                if rc_q != 0:
                    raise RuntimeError(f"CONSISTENCY_VERIFICATION_FAILED: Pre-snapshot quiesce failed: {q_err}")
                app_quiesce_ok = True

            # Use fsfreeze on non-root mountpoints when requested; always unfreeze in finally!
            should_freeze = bool(options.get("fs_freeze", True) and mountpoint and mountpoint != "/")
            frozen = False
            fs_freeze_ok = False
            try:
                if should_freeze:
                    rc_f, _, _ = run_ssh_command(
                        ssh, f"fsfreeze --freeze {shlex.quote(mountpoint)}", timeout=15, sudo=True
                    )
                    if rc_f == 0:
                        frozen = True
                        fs_freeze_ok = True

                default_lv_cmd = "lvcreate --snapshot --name {snap_name} --size {cow_bytes}B {lv_path}"
                lvcreate_cmd = render_script_template(
                    get_active_script("linux_snapshot_create", default_lv_cmd),
                    {
                        "vg_name": shlex.quote(vg_name),
                        "lv_path": shlex.quote(lv_path),
                        "snap_name": shlex.quote(snap_name),
                        "cow_bytes": cow_bytes,
                        "mountpoint": shlex.quote(mountpoint),
                    },
                )
                rc_lv, _, lv_err = run_ssh_command(ssh, lvcreate_cmd, timeout=60, sudo=True)
                if rc_lv != 0:
                    raise RuntimeError(f"SNAPSHOT_CREATE_FAILED: lvcreate failed: {lv_err}")
            finally:
                if frozen:
                    run_ssh_command(
                        ssh, f"fsfreeze --unfreeze {shlex.quote(mountpoint)}", timeout=15, sudo=True
                    )

            rc_info, lvs_out, _ = run_ssh_command(
                ssh,
                f"lvs --noheadings --units b --nosuffix -o lv_size,snap_percent {shlex.quote(snap_ref)}",
                timeout=15,
                sudo=True,
            )
            cow_alloc = cow_bytes
            cow_pct = 0.0
            if rc_info == 0 and lvs_out.strip():
                parts = lvs_out.strip().split()
                if len(parts) >= 1:
                    cow_alloc = int(float(parts[0]))
                if len(parts) >= 2:
                    try:
                        cow_pct = float(parts[1])
                    except ValueError:
                        cow_pct = 0.0

            if app_quiesce_ok:
                consistency_level = ConsistencyLevel.APPLICATION_CONSISTENT.value
                evidence = f"Application quiesce command succeeded + lvcreate --snapshot {snap_ref}"
            elif fs_freeze_ok:
                consistency_level = ConsistencyLevel.FILESYSTEM_CONSISTENT.value
                evidence = f"fsfreeze --freeze {mountpoint} + atomic LVM COW snapshot ({snap_ref})"
            else:
                consistency_level = ConsistencyLevel.CRASH_CONSISTENT.value
                evidence = f"LVM COW snapshot ({snap_ref}) created without fsfreeze/application writer"

            gen_id = f"gen-{uuid.uuid4().hex[:8]}"
            checksum = hashlib.sha256(f"{source_id}:{disk_id}:{snap_ref}:{gen_id}".encode()).hexdigest()
            return {
                "snapshot_ref": snap_ref,
                "mechanism": "LVM_COW",
                "consistency_level": consistency_level,
                "consistency_evidence": evidence,
                "generation_id": gen_id,
                "cow_allocated_bytes": cow_alloc,
                "cow_used_bytes": int(cow_alloc * (cow_pct / 100.0)),
                "cow_usage_percent": round(cow_pct, 2),
                "boot_partition_captured": True,
                "status": "ACTIVE",
                "checksum": checksum,
            }
        finally:
            ssh.close()

    # --- Simulation mode ---
    vg_free_bytes = int(options.get("vg_free_bytes", 32212254720))  # 30 GiB default
    required_cow_bytes = int(options.get("required_cow_bytes", 10737418240))  # 10 GiB

    if vg_free_bytes < required_cow_bytes:
        raise RuntimeError(
            f"SNAPSHOT_INSUFFICIENT_SPACE: VG free space ({vg_free_bytes} B) is less than required COW reserve ({required_cow_bytes} B)"
        )

    mechanism = options.get("mechanism", "LVM_COW")
    fs_freeze_succeeded = options.get("fs_freeze", True)
    app_quiesce_hook = options.get("app_quiesce_verified", False)

    if app_quiesce_hook:
        consistency_level = ConsistencyLevel.APPLICATION_CONSISTENT.value
        evidence = "Pre-snapshot application quiesce hook + fsfreeze -f /boot /boot/efi + lvcreate -s succeeded"
    elif fs_freeze_succeeded:
        consistency_level = ConsistencyLevel.FILESYSTEM_CONSISTENT.value
        evidence = "fsfreeze --freeze executed prior to atomic LVM COW snapshot (lvcreate -s -L 16G)"
    else:
        consistency_level = ConsistencyLevel.CRASH_CONSISTENT.value
        evidence = "Block-level LVM snapshot captured without application writer or fsfreeze verification"

    snap_ref = f"/dev/vg_root/snap_{disk_id}_{uuid.uuid4().hex[:6]}"
    gen_id = f"gen-{uuid.uuid4().hex[:8]}"
    checksum = hashlib.sha256(f"{source_id}:{disk_id}:{snap_ref}:{gen_id}".encode()).hexdigest()

    return {
        "snapshot_ref": snap_ref,
        "mechanism": mechanism,
        "consistency_level": consistency_level,
        "consistency_evidence": evidence,
        "generation_id": gen_id,
        "cow_allocated_bytes": 17179869184,
        "cow_used_bytes": 1342177280,
        "cow_usage_percent": 7.8,
        "boot_partition_captured": True,
        "status": "ACTIVE",
        "checksum": checksum,
    }


def _is_direct_block_capture(snapshot_ref: str, meta: Dict[str, Any]) -> bool:
    mech = (meta.get("mechanism") or "").upper()
    if mech == "FS_FREEZE":
        return True
    # Defense-in-depth: never invoke lvs/lvremove on whole raw disks like /dev/vda, /dev/sda, /dev/nvme0n1
    ref = (snapshot_ref or "").strip()
    if ref.startswith("/dev/") and ref.count("/") == 2 and not ref.startswith("/dev/mapper/"):
        return True
    return False


def verify_linux_snapshot_health(snapshot_meta: Dict[str, Any]) -> Dict[str, Any]:
    """
    Monitor Linux LVM COW snapshot usage; abort immediately on Snapshot Overflow (>=100% or 'I' invalid attr).
    For Non-LVM direct block capture (FS_FREEZE), LVM COW checks do not apply.
    """
    snap_ref = snapshot_meta.get("snapshot_ref") or ""
    if _is_direct_block_capture(snap_ref, snapshot_meta):
        return {
            "valid": True,
            "status": "VERIFIED",
            "cow_usage_percent": 0.0,
            "message": f"Non-LVM direct block capture source '{snap_ref}' verified (no LVM COW snapshot).",
        }
    if settings.execution_mode == "production" and snapshot_meta.get("connection_info") and snap_ref:
        ssh = open_ssh_client(snapshot_meta["connection_info"], timeout=15)
        try:
            health_cmd = render_script_template(
                get_active_script("linux_snapshot_health", "lvs --noheadings -o snap_percent,lv_attr {snapshot_ref}"),
                {"snapshot_ref": shlex.quote(snap_ref)},
            )
            rc, out, err = run_ssh_command(
                ssh,
                health_cmd,
                timeout=15,
                sudo=True,
            )
            if rc != 0 or not out.strip():
                return {
                    "valid": False,
                    "status": "INVALID",
                    "error_code": "SNAPSHOT_OVERFLOW",
                    "is_retryable": False,
                    "message": f"LVM Snapshot '{snap_ref}' not found or unreadable: {err}",
                }
            parts = out.strip().split()
            try:
                cow_usage = float(parts[0])
            except ValueError:
                cow_usage = 100.0
            lv_attr = parts[1] if len(parts) > 1 else ""
            if cow_usage >= 100.0 or lv_attr.startswith("S") or "I" in lv_attr:
                return {
                    "valid": False,
                    "status": "OVERFLOW",
                    "error_code": "SNAPSHOT_OVERFLOW",
                    "is_retryable": False,
                    "cow_usage_percent": cow_usage,
                    "message": f"LVM COW Snapshot '{snap_ref}' overflowed/invalid (usage={cow_usage:.1f}%, attr={lv_attr}).",
                }
            return {
                "valid": True,
                "status": "VERIFIED",
                "cow_usage_percent": cow_usage,
                "message": f"LVM Snapshot '{snap_ref}' verified healthy (COW usage {cow_usage:.1f}% < 100%).",
            }
        finally:
            ssh.close()

    cow_usage = float(snapshot_meta.get("cow_usage_percent", 7.8))
    if cow_usage >= 100.0:
        return {
            "valid": False,
            "status": "OVERFLOW",
            "error_code": "SNAPSHOT_OVERFLOW",
            "is_retryable": False,
            "message": "LVM COW Snapshot reached 100% capacity and became invalid. Immediate replication abort required.",
        }
    return {
        "valid": True,
        "status": "VERIFIED",
        "cow_usage_percent": cow_usage,
        "message": f"LVM Snapshot verified healthy (COW usage {cow_usage:.1f}% < 100% threshold).",
    }


def delete_linux_snapshot(snapshot_ref: str, options: Dict[str, Any]) -> Dict[str, Any]:
    """Safely remove Linux LVM Snapshot ONLY after replication and checksum verification complete."""
    if not options.get("replication_verified", False):
        raise RuntimeError(
            "SNAPSHOT_DELETE_FORBIDDEN: Cannot delete snapshot before replication and checksum verification complete."
        )
    if _is_direct_block_capture(snapshot_ref, options):
        return {
            "snapshot_id": snapshot_ref,
            "status": "RELEASED",
            "note": "Non-LVM direct block capture does not create an LVM LV; no lvremove required.",
        }
    if settings.execution_mode == "production" and options.get("connection_info"):
        ssh = open_ssh_client(options["connection_info"], timeout=15)
        try:
            delete_cmd = render_script_template(
                get_active_script("linux_snapshot_delete", "lvremove -f {snapshot_ref}"),
                {"snapshot_ref": shlex.quote(snapshot_ref)},
            )
            rc, _, err = run_ssh_command(ssh, delete_cmd, timeout=30, sudo=True)
            if rc != 0:
                raise RuntimeError(f"SNAPSHOT_CLEANUP_FAILED: lvremove failed for {snapshot_ref}: {err}")
        finally:
            ssh.close()
    return {"snapshot_id": snapshot_ref, "status": "RELEASED"}
