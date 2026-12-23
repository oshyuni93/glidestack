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

# Official WMI Win32_ShadowCopy.Create ReturnValue codes (VSS-005 / VSS-008)
VSS_RETURN_VALUE_MAP: Dict[int, Dict[str, Any]] = {
    0: {"code": "SUCCESS", "retryable": False, "desc": "Success"},
    1: {"code": "ACCESS_DENIED", "retryable": False, "desc": "Access denied (check WinRM Administrator privileges)"},
    2: {"code": "INVALID_ARGUMENT", "retryable": False, "desc": "Invalid argument"},
    3: {"code": "VOLUME_NOT_FOUND", "retryable": False, "desc": "Specified volume was not found"},
    4: {"code": "VOLUME_NOT_SUPPORTED", "retryable": False, "desc": "Specified volume is not supported for shadow copies"},
    5: {"code": "UNSUPPORTED_CONTEXT", "retryable": False, "desc": "Unsupported shadow copy context"},
    6: {"code": "UNSUPPORTED_OR_INSUFFICIENT_STORAGE", "retryable": False, "desc": "Unsupported volume or insufficient VSS shadow storage (often caused by small System Reserved partition or full diff area)"},
    7: {"code": "SHADOW_COPY_IN_USE", "retryable": True, "desc": "Shadow copy provider is currently in use"},
    8: {"code": "MAX_SHADOW_COPIES_REACHED", "retryable": False, "desc": "Maximum number of shadow copies reached"},
    9: {"code": "ANOTHER_SHADOW_IN_PROGRESS", "retryable": True, "desc": "Another shadow copy creation is already in progress"},
    10: {"code": "PROVIDER_VETO", "retryable": True, "desc": "Shadow copy provider vetoed the operation"},
    11: {"code": "PROVIDER_NOT_REGISTERED", "retryable": False, "desc": "Shadow copy provider not registered"},
    12: {"code": "PROVIDER_FAILURE", "retryable": True, "desc": "Shadow copy provider failure"},
    13: {"code": "UNKNOWN_ERROR", "retryable": False, "desc": "Unknown VSS error"},
}


def classify_vss_return_value(return_value: int) -> Dict[str, Any]:
    return VSS_RETURN_VALUE_MAP.get(
        int(return_value),
        {"code": f"VSS_ERR_{return_value}", "retryable": False, "desc": f"Unexpected Win32_ShadowCopy.Create ReturnValue={return_value}"},
    )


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

        default_create_ps = r"""$ErrorActionPreference = 'Stop'
$targetVol = '{volume}'
$volObj = $null
try {
  $allVols = @(Get-CimInstance -ClassName Win32_Volume -ErrorAction Stop)
} catch {
  $allVols = @(Get-WmiObject -Class Win32_Volume -ErrorAction SilentlyContinue)
}
$normTarget = $targetVol.TrimEnd('\').ToUpper()
foreach ($v in $allVols) {
  $dl = ([string]$v.DriveLetter).TrimEnd('\').ToUpper()
  $did = ([string]$v.DeviceID).TrimEnd('\').ToUpper()
  $nm = ([string]$v.Name).TrimEnd('\').ToUpper()
  if (($dl -and $dl -eq $normTarget) -or ($did -and $did -eq $normTarget) -or ($nm -and $nm -eq $normTarget)) {
    $volObj = $v
    break
  }
}

$volGuid = if ($volObj -and $volObj.DeviceID) { [string]$volObj.DeviceID } else { $targetVol }
$volLabel = if ($volObj -and $volObj.Label) { [string]$volObj.Label } else { '' }
$volFs = if ($volObj -and $volObj.FileSystem) { [string]$volObj.FileSystem } else { '' }
$volSizeMb = if ($volObj -and $volObj.Capacity) { [math]::Round([double]$volObj.Capacity / 1MB, 2) } else { 0 }
$volFreeMb = if ($volObj -and $volObj.FreeSpace) { [math]::Round([double]$volObj.FreeSpace / 1MB, 2) } else { 0 }
$isSysVol = [bool]($volObj -and $volObj.SystemVolume)
$isBootVol = [bool]($volObj -and $volObj.BootVolume)

# VSS-001 / VSS-002: Dedicated System Reserved partition (SystemVolume=True, BootVolume=False) or non-NTFS EFI/ESP
# must NOT be passed to Win32_ShadowCopy.Create (avoids ReturnValue=6 on 47~500MB System Reserved volumes).
# It remains included in P2V replication via SYSTEM_PARTITION_COPY (boot partition preservation).
if ($volObj -and (($isSysVol -and -not $isBootVol) -or ($volFs -and $volFs.ToUpper() -ne 'NTFS') -or ($volSizeMb -gt 0 -and $volSizeMb -lt 100 -and -not $isBootVol))) {
  [PSCustomObject]@{
    strategy = 'SYSTEM_PARTITION_COPY'
    shadow_id = ''
    device_object = ''
    volume_name = $targetVol
    volume_guid = $volGuid
    volume_label = $volLabel
    filesystem = $volFs
    size_mb = $volSizeMb
    free_mb = $volFreeMb
    system_volume = $isSysVol
    boot_volume = $isBootVol
    return_value = 0
  } | ConvertTo-Json -Compress
  exit 0
}

$res = (Get-WmiObject -List Win32_ShadowCopy).Create($targetVol, 'ClientAccessible')
if ($res.ReturnValue -ne 0) {
  throw "Win32_ShadowCopy.Create failed with ReturnValue=$($res.ReturnValue) [Volume=$targetVol, VolumeGUID=$volGuid, Label=$volLabel, FS=$volFs, SizeMB=$volSizeMb, FreeMB=$volFreeMb, SystemVolume=$isSysVol, BootVolume=$isBootVol]"
}
$sc = Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq $res.ShadowID }
[PSCustomObject]@{
  strategy = 'VSS_SNAPSHOT'
  shadow_id = [string]$res.ShadowID
  device_object = [string]$sc.DeviceObject
  volume_name = [string]$sc.VolumeName
  volume_guid = $volGuid
  volume_label = $volLabel
  filesystem = $volFs
  size_mb = $volSizeMb
  free_mb = $volFreeMb
  system_volume = $isSysVol
  boot_volume = $isBootVol
  return_value = 0
} | ConvertTo-Json -Compress
"""
        create_ps = render_script_template(
            get_active_script("windows_vss_create", default_create_ps),
            {"volume": volume},
        )
        # VSS-008: Retry transient VSS ReturnValues (e.g. ReturnValue=7/9/10/12) up to 3 attempts
        rc_c, out_c, err_c = 1, "", ""
        for vss_attempt in range(3):
            rc_c, out_c, err_c = run_powershell(session, create_ps)
            if rc_c == 0 and out_c:
                break
            import re as _re
            m_rv = _re.search(r"ReturnValue=(\d+)", f"{err_c} {out_c}")
            rv_num = int(m_rv.group(1)) if m_rv else -1
            rv_info = classify_vss_return_value(rv_num) if rv_num >= 0 else {"retryable": False, "desc": ""}
            if not rv_info.get("retryable") or vss_attempt == 2:
                extra = f" ({rv_info['code']}: {rv_info['desc']})" if rv_num >= 0 else ""
                raise RuntimeError(
                    f"SNAPSHOT_CREATE_FAILED: Windows VSS Shadow Copy creation failed for volume '{volume}'{extra}: {err_c or out_c}"
                )
            time.sleep(5 * (vss_attempt + 1))

        sc_info = json.loads(out_c)
        strategy = sc_info.get("strategy") or "VSS_SNAPSHOT"
        gen_id = f"gen-win-{uuid.uuid4().hex[:8]}"
        if strategy == "SYSTEM_PARTITION_COPY":
            vol_guid = sc_info.get("volume_guid") or volume
            checksum = hashlib.sha256(f"{source_id}:{disk_id}:syspart:{vol_guid}:{gen_id}".encode()).hexdigest()
            return {
                "snapshot_ref": f"syspart://{vol_guid}",
                "shadow_id": "",
                "mechanism": "SYSTEM_PARTITION_COPY",
                "vss_state": "SYSTEM_PARTITION_BYPASS_VSS",
                "consistency_level": eval_res["consistency_level"],
                "consistency_evidence": (
                    f"Dedicated System/Boot partition detected (Volume={volume}, VolumeGUID={vol_guid}, "
                    f"SizeMB={sc_info.get('size_mb')}, FreeMB={sc_info.get('free_mb')}, "
                    f"SystemVolume={sc_info.get('system_volume')}, BootVolume={sc_info.get('boot_volume')}). "
                    f"Excluded from Win32_ShadowCopy.Create to avoid ReturnValue=6; preserved via SYSTEM_PARTITION_COPY."
                ),
                "generation_id": gen_id,
                "cow_allocated_bytes": 0,
                "cow_used_bytes": 0,
                "cow_usage_percent": 0.0,
                "status": "ACTIVE",
                "checksum": checksum,
                "volume_guid": vol_guid,
            }

        shadow_id = sc_info["shadow_id"]
        device_obj = sc_info.get("device_object") or shadow_id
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
            "volume_guid": sc_info.get("volume_guid") or "",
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
    """Delete Windows VSS shadow copy after replication verification or on snapshot-creation rollback."""
    if str(options.get("mechanism") or "").upper() == "SYSTEM_PARTITION_COPY" or str(snapshot_ref or "").startswith("syspart://"):
        return {"snapshot_id": snapshot_ref, "status": "RELEASED"}
    if not options.get("replication_verified", False) and not options.get("force_cleanup_on_failure", False):
        raise RuntimeError(
            "SNAPSHOT_DELETE_FORBIDDEN: Cannot delete VSS snapshot before replication verification."
        )
    if settings.execution_mode == "production" and options.get("connection_info"):
        shadow_id = options.get("shadow_id") or snapshot_ref
        if shadow_id:
            session = open_winrm_session(options["connection_info"])
            delete_ps = render_script_template(
                get_active_script("windows_vss_delete", "vssadmin delete shadows /Shadow='{shadow_id}' /Quiet"),
                {"shadow_id": shadow_id},
            )
            rc, _, err = run_powershell(session, delete_ps)
            if rc != 0:
                raise RuntimeError(f"SNAPSHOT_CLEANUP_FAILED: vssadmin delete failed: {err}")
    return {"snapshot_id": snapshot_ref, "status": "RELEASED"}
