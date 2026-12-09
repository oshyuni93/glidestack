import hashlib
import json
import time
import uuid
from typing import Any, Dict, List

from app.core.config import settings
from app.models.entities import ConsistencyLevel
from app.services.script_registry import get_active_script, render_script_template
from app.worker.adapters.windows.winrm_client import (
    open_winrm_session,
    parse_vss_writers,
    run_powershell,
)

_HEALTHY_LAST_ERRORS = {"no error", "none", "", "오류 없음"}


def is_vss_writer_healthy(writer: Dict[str, str]) -> bool:
    """
    Determine whether a Windows VSS Writer is healthy enough for snapshot creation.
    - [1] Stable (No error): idle healthy state.
    - [5] Waiting for completion (No error): normal post-snapshot state left by WMI
      Win32_ShadowCopy.Create / Disk2vhd when BackupComplete is not explicitly called.
    Real failures ([7]..[12] Failed or non-'No error' last_error) remain unhealthy.
    """
    state = (writer.get("state") or "").strip().lower()
    last_err = (writer.get("last_error") or "").strip().lower()
    if last_err not in _HEALTHY_LAST_ERRORS:
        return False
    if "stable" in state or "[1]" in state or "안정" in state:
        return True
    if "waiting for completion" in state or "[5]" in state or "완료 대기" in state:
        return True
    return False


def _is_vss_writer_transient(writer: Dict[str, str]) -> bool:
    state = (writer.get("state") or "").strip().lower()
    last_err = (writer.get("last_error") or "").strip().lower()
    if last_err not in _HEALTHY_LAST_ERRORS:
        return False
    return any(
        tok in state
        for tok in ("[2]", "[3]", "[4]", "[6]", "waiting for freeze", "waiting for thaw", "waiting for post snapshot", "initializing")
    )


def evaluate_vss_writers(
    writers: List[Dict[str, str]],
    allow_crash_consistent: bool = False,
) -> Dict[str, Any]:
    """
    Classify Windows VSS writer health into PRD v1.1 6-state matrix:
    - All writers stable & app writer present -> Application-consistent
    - All writers stable (OS writers only) -> Filesystem-consistent
    - Writer errors/timeouts -> Crash-consistent (only if allowed by policy), else error
    """
    if not writers:
        if allow_crash_consistent:
            return {
                "vss_state": "CRASH_CONSISTENT_ONLY",
                "consistency_level": ConsistencyLevel.CRASH_CONSISTENT.value,
                "healthy": True,
                "failed_writers": [],
                "evidence": "No VSS writers reported; proceeding as Crash-consistent per policy.",
            }
        raise RuntimeError("VSS_WRITER_ERROR: No VSS writers reported by vssadmin list writers.")

    failed = [w for w in writers if not is_vss_writer_healthy(w)]
    waiting_completion = [
        w["name"]
        for w in writers
        if is_vss_writer_healthy(w)
        and (
            "waiting for completion" in (w.get("state") or "").lower()
            or "[5]" in (w.get("state") or "").lower()
            or "완료 대기" in (w.get("state") or "").lower()
        )
    ]
    app_writers = [
        w["name"]
        for w in writers
        if any(k in w.get("name", "").lower() for k in ("sql", "ntds", "exchange", "oracle", "hyper-v"))
    ]

    if failed:
        if not allow_crash_consistent:
            names = ", ".join(f"{w['name']}({w['state']}/{w['last_error']})" for w in failed)
            raise RuntimeError(f"VSS_WRITER_ERROR: Non-stable VSS Writer(s) detected: {names}")
        return {
            "vss_state": "WRITER_PARTIAL_ERROR",
            "consistency_level": ConsistencyLevel.CRASH_CONSISTENT.value,
            "healthy": True,
            "failed_writers": failed,
            "evidence": f"Fallback to Crash-consistent allowed by policy despite writer errors: {[w['name'] for w in failed]}",
        }

    wc_note = (
        f" ({len(waiting_completion)} writer(s) in [5] Waiting for completion/No error treated as healthy)"
        if waiting_completion
        else ""
    )
    if app_writers:
        return {
            "vss_state": "APP_CONSISTENT_VERIFIED",
            "consistency_level": ConsistencyLevel.APPLICATION_CONSISTENT.value,
            "healthy": True,
            "failed_writers": [],
            "evidence": f"All {len(writers)} VSS Writers healthy{wc_note} (including app writers: {', '.join(app_writers)}).",
        }
    return {
        "vss_state": "VSS_SNAPSHOT_SUCCESS",
        "consistency_level": ConsistencyLevel.FILESYSTEM_CONSISTENT.value,
        "healthy": True,
        "failed_writers": [],
        "evidence": f"All {len(writers)} OS/System VSS Writers healthy{wc_note}; no application-specific writer registered.",
    }


def create_windows_vss_snapshot(
    source_id: str, disk_id: str, options: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Create Windows VSS Snapshot per PRD v1.1 Section 6.2:
    - Blocks BitLocker volumes
    - Evaluates VSS Writer states and enforces consistency policy
    - In production mode: invokes Win32_ShadowCopy.Create over WinRM
    """
    if options.get("encryption") == "BitLocker":
        raise RuntimeError(
            "BITLOCKER_VOLUME_BLOCKED: BitLocker is active on this volume. Disk2vhd does not support BitLocker-encrypted volumes (PRD v1.1)."
        )

    allow_crash = bool(options.get("allow_crash_consistent", False))

    if settings.execution_mode == "production":
        conn_info = options.get("connection_info") or {}
        disk_meta = options.get("disk_metadata") or {}
        drive_letters = disk_meta.get("drive_letters") or ["C:"]
        volume = drive_letters[0].rstrip("\\") + "\\"

        session = open_winrm_session(conn_info)
        writers: List[Dict[str, str]] = []
        for attempt in range(3):
            rc_w, vss_raw, w_err = run_powershell(session, "vssadmin list writers")
            if rc_w != 0:
                raise RuntimeError(f"VSS_WRITER_ERROR: Failed to query VSS writers: {w_err}")
            writers = parse_vss_writers(vss_raw)
            unhealthy = [w for w in writers if not is_vss_writer_healthy(w)]
            if not unhealthy or not all(_is_vss_writer_transient(w) for w in unhealthy) or attempt == 2:
                break
            time.sleep(3)
        eval_res = evaluate_vss_writers(writers, allow_crash_consistent=allow_crash)

        default_create_ps = """$res = (Get-WmiObject -List Win32_ShadowCopy).Create('{volume}', 'ClientAccessible')
if ($res.ReturnValue -ne 0) { throw "Win32_ShadowCopy.Create failed with ReturnValue=$($res.ReturnValue)" }
$sc = Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq $res.ShadowID }
[PSCustomObject]@{
  shadow_id = [string]$res.ShadowID
  device_object = [string]$sc.DeviceObject
  volume_name = [string]$sc.VolumeName
} | ConvertTo-Json -Compress
"""
        create_ps = render_script_template(
            get_active_script("windows_vss_create", default_create_ps),
            {"volume": volume},
        )
        rc_c, out_c, err_c = run_powershell(session, create_ps)
        if rc_c != 0 or not out_c:
            raise RuntimeError(f"SNAPSHOT_CREATE_FAILED: Windows VSS Shadow Copy creation failed: {err_c}")

        sc_info = json.loads(out_c)
        shadow_id = sc_info["shadow_id"]
        device_obj = sc_info.get("device_object") or shadow_id
        gen_id = f"gen-win-{uuid.uuid4().hex[:8]}"
        checksum = hashlib.sha256(f"{source_id}:{disk_id}:{shadow_id}:{gen_id}".encode()).hexdigest()

        return {
            "snapshot_ref": device_obj,
            "shadow_id": shadow_id,
            "mechanism": "VSS",
            "vss_state": eval_res["vss_state"],
            "consistency_level": eval_res["consistency_level"],
            "consistency_evidence": eval_res["evidence"],
            "generation_id": gen_id,
            "cow_allocated_bytes": 21474836480,
            "cow_used_bytes": 0,
            "cow_usage_percent": 0.0,
            "status": "ACTIVE",
            "checksum": checksum,
        }

    # --- Simulation mode ---
    writer_health = options.get("vss_writers_healthy", True)
    app_writer_verified = options.get("app_writer_verified", True)

    if not writer_health:
        if not allow_crash:
            raise RuntimeError("VSS_WRITER_ERROR: One or more Windows VSS Writers reported a non-stable state.")
        consistency_level = ConsistencyLevel.CRASH_CONSISTENT.value
        evidence = "VSS Writer error occurred; fallback to Crash-consistent permitted by plan policy."
    elif app_writer_verified:
        consistency_level = ConsistencyLevel.APPLICATION_CONSISTENT.value
        evidence = "VSS Requester verified all registered VSS Writers (System Writer, SqlServerWriter, Registry Writer) in [1] Stable state prior to shadow copy creation."
    else:
        consistency_level = ConsistencyLevel.FILESYSTEM_CONSISTENT.value
        evidence = "VSS Shadow Copy created with NTFS flush; application-specific VSS writer not active."

    shadow_id = f"{{VSS-SHADOW-{uuid.uuid4().hex[:8].upper()}}}"
    gen_id = f"gen-win-{uuid.uuid4().hex[:8]}"
    checksum = hashlib.sha256(f"{source_id}:{disk_id}:{shadow_id}:{gen_id}".encode()).hexdigest()

    return {
        "snapshot_ref": f"\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy_{shadow_id}",
        "shadow_id": shadow_id,
        "mechanism": "VSS",
        "consistency_level": consistency_level,
        "consistency_evidence": evidence,
        "generation_id": gen_id,
        "cow_allocated_bytes": 21474836480,
        "cow_used_bytes": 1610612736,
        "cow_usage_percent": 7.5,
        "status": "ACTIVE",
        "checksum": checksum,
        "disk2vhd_note": "Disk2vhd used strictly for point-in-time initial VHDX capture via VSS; continuous CBT handled separately (PRD v1.1).",
    }


def delete_windows_vss_snapshot(snapshot_ref: str, options: Dict[str, Any]) -> Dict[str, Any]:
    """Delete Windows VSS shadow copy only after replication verification completes."""
    if not options.get("replication_verified", False):
        raise RuntimeError(
            "SNAPSHOT_DELETE_FORBIDDEN: Cannot delete VSS snapshot before replication verification."
        )
    if settings.execution_mode == "production" and options.get("connection_info"):
        shadow_id = options.get("shadow_id") or snapshot_ref
        session = open_winrm_session(options["connection_info"])
        delete_ps = render_script_template(
            get_active_script("windows_vss_delete", "vssadmin delete shadows /Shadow='{shadow_id}' /Quiet"),
            {"shadow_id": shadow_id},
        )
        rc, _, err = run_powershell(session, delete_ps)
        if rc != 0:
            raise RuntimeError(f"SNAPSHOT_CLEANUP_FAILED: vssadmin delete failed: {err}")
    return {"snapshot_id": snapshot_ref, "status": "RELEASED"}
