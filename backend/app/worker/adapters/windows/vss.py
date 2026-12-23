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


def classify_windows_partition(part: Dict[str, Any]) -> Dict[str, Any]:
    """
    Partition Classification Engine (Req #4, #5, #9):
    Classifies a Windows partition into one of:
      - EFI                 (vss_eligible=False, strategy=BOOT_PARTITION_PRESERVE)
      - MSR                 (vss_eligible=False, strategy=PARTITION_REBUILD)
      - RECOVERY            (vss_eligible=False, strategy=SKIP_OR_REBUILD)
      - SYSTEM_RESERVED     (vss_eligible=False, strategy=SYSTEM_PARTITION_COPY)
      - NETWORK_OR_NON_FIXED(vss_eligible=False, strategy=EXCLUDE)
      - OS                  (vss_eligible=True,  strategy=VSS_SNAPSHOT)
      - DATA                (vss_eligible=True,  strategy=VSS_SNAPSHOT)
    """
    drive_type = int(part.get("drive_type") if part.get("drive_type") is not None else 3)
    fs_type = str(part.get("fs_type") or "").strip().upper()
    mp = str(part.get("mountpoint") or "").strip()
    drive_letter = mp.rstrip("\\") if (mp and ":" in mp) else ""
    vol_guid = str(part.get("volume_guid") or "").strip()
    vol_label = str(part.get("volume_label") or part.get("name") or "").strip()
    size_bytes = int(part.get("size_bytes") or 0)
    is_sys = bool(part.get("system_volume", False))
    is_boot = bool(part.get("boot_volume", False))
    is_active = bool(part.get("is_active", False))
    is_efi = bool(part.get("is_efi", False))
    is_msr = bool(part.get("is_msr", False))
    is_recovery = bool(part.get("is_recovery", False))
    is_sys_res = bool(part.get("is_system_reserved", False))

    if drive_type != 3:
        p_class, vss_ok, strategy = "NETWORK_OR_NON_FIXED", False, "EXCLUDE"
    elif is_efi or mp.upper() == "EFI" or (fs_type in ("FAT32", "FAT") and is_sys):
        p_class, vss_ok, strategy = "EFI", False, "BOOT_PARTITION_PRESERVE"
    elif is_msr or fs_type == "RESERVED":
        p_class, vss_ok, strategy = "MSR", False, "PARTITION_REBUILD"
    elif is_recovery or "recovery" in vol_label.lower() or "winre" in vol_label.lower():
        p_class, vss_ok, strategy = "RECOVERY", False, "SKIP_OR_REBUILD"
    elif (
        is_sys_res
        or (is_sys and not is_boot)
        or (is_active and not is_boot and 0 < size_bytes < 600 * 1024 * 1024)
        or "system reserved" in vol_label.lower()
        or "시스템 예약" in vol_label
        or (0 < size_bytes < 100 * 1024 * 1024 and not is_boot)
    ):
        p_class, vss_ok, strategy = "SYSTEM_RESERVED", False, "SYSTEM_PARTITION_COPY"
    elif is_boot or drive_letter.upper() == "C:":
        p_class = "OS"
        vss_ok = (not fs_type) or (fs_type == "NTFS")
        strategy = "VSS_SNAPSHOT" if vss_ok else "SYSTEM_PARTITION_COPY"
    else:
        p_class = "DATA"
        vss_ok = (not fs_type) or (fs_type == "NTFS")
        strategy = "VSS_SNAPSHOT" if vss_ok else "EXCLUDE"

    return {
        "partition_class": p_class,
        "vss_eligible": vss_ok,
        "replication_strategy": strategy,
        "drive_letter": drive_letter,
        "volume_guid": vol_guid,
        "volume_label": vol_label,
        "fs_type": fs_type,
        "size_bytes": size_bytes,
        "drive_type": drive_type,
        "system_volume": is_sys,
        "boot_volume": is_boot,
    }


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
        trace_id = str(options.get("trace_id") or "")
        # Req #8: Prefer Volume GUIDs from Discovery first, then prioritized drive letters (C: first, Z:/Y:/X: last)
        vol_guids = [str(g).strip() for g in (disk_meta.get("volume_guids") or []) if str(g).strip()]
        raw_letters = [
            str(dl).strip().rstrip("\\")
            for dl in (disk_meta.get("drive_letters") or ["C:"])
            if str(dl).strip() and ":" in str(dl)
        ]
        if not raw_letters and not vol_guids:
            raw_letters = ["C:"]
        raw_letters.sort(key=lambda dl: (0 if dl.upper() == "C:" else (2 if dl.upper() in ("Z:", "Y:", "X:") else 1), dl.upper()))
        all_candidates = vol_guids + [dl + "\\" for dl in raw_letters]
        volume = all_candidates[0]
        candidates_csv = ",".join(all_candidates)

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
$corrId = '{trace_id}'
$vssCtx = 'ClientAccessible'
$execUser = try { (& whoami.exe 2>$null | Out-String).Trim() } catch { [Environment]::UserName }
$rawCandidates = '{volume_candidates}'
$candidates = @($rawCandidates -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($candidates.Count -eq 0) { $candidates = @('{volume}') }

$allVols = @()
try {
  $allVols = @(Get-CimInstance -ClassName Win32_Volume -ErrorAction Stop)
} catch {
  try { $allVols = @(Get-WmiObject -Class Win32_Volume -ErrorAction Stop) } catch { $allVols = @() }
}

$selectedVolObj = $null
$selectedPartClass = 'UNKNOWN'
$skippedSysVol = $null

foreach ($cand in $candidates) {
  $normCand = $cand.TrimEnd('\').ToUpper()
  $matched = $null
  foreach ($v in $allVols) {
    $dl = ([string]$v.DriveLetter).TrimEnd('\').ToUpper()
    $did = ([string]$v.DeviceID).TrimEnd('\').ToUpper()
    $nm = ([string]$v.Name).TrimEnd('\').ToUpper()
    if (($did -and $did -eq $normCand) -or ($dl -and $dl -eq $normCand) -or ($nm -and $nm -eq $normCand)) {
      $matched = $v
      break
    }
  }
  if (-not $matched) { continue }
  $mFs = ([string]$matched.FileSystem).ToUpper()
  $mSizeMb = if ($matched.Capacity) { [math]::Round([double]$matched.Capacity / 1MB, 2) } else { 0 }
  $mIsSys = [bool]$matched.SystemVolume
  $mIsBoot = [bool]$matched.BootVolume
  $mDriveType = if ($null -ne $matched.DriveType) { [int]$matched.DriveType } else { 3 }
  # Req #9: Exclude network / non-fixed drives from local VSS
  if ($mDriveType -ne 3) { continue }
  # Req #3/#4/#5: Exclude dedicated System Reserved / EFI / small <100MB non-boot volumes from VSS
  if (($mIsSys -and -not $mIsBoot) -or ($mFs -and $mFs -ne 'NTFS') -or ($mSizeMb -gt 0 -and $mSizeMb -lt 100 -and -not $mIsBoot)) {
    if (-not $skippedSysVol) { $skippedSysVol = @{ cand = $cand; obj = $matched } }
    continue
  }
  $selectedVolObj = $matched
  $selectedPartClass = if ($mIsBoot -or ([string]$matched.DriveLetter -ieq 'C:')) { 'OS' } else { 'DATA' }
  break
}

if (-not $selectedVolObj -and $skippedSysVol) {
  $v = $skippedSysVol.obj
  [PSCustomObject]@{
    strategy = 'SYSTEM_PARTITION_COPY'
    partition_class = 'SYSTEM_RESERVED'
    shadow_id = ''
    device_object = ''
    volume_name = [string]$skippedSysVol.cand
    volume_guid = if ($v.DeviceID) { [string]$v.DeviceID } else { [string]$skippedSysVol.cand }
    drive_letter = if ($v.DriveLetter) { [string]$v.DriveLetter } else { '' }
    volume_label = if ($v.Label) { [string]$v.Label } else { '' }
    filesystem = if ($v.FileSystem) { [string]$v.FileSystem } else { '' }
    size_mb = if ($v.Capacity) { [math]::Round([double]$v.Capacity / 1MB, 2) } else { 0 }
    free_mb = if ($v.FreeSpace) { [math]::Round([double]$v.FreeSpace / 1MB, 2) } else { 0 }
    system_volume = [bool]$v.SystemVolume
    boot_volume = [bool]$v.BootVolume
    exec_user = $execUser
    correlation_id = $corrId
    return_value = 0
  } | ConvertTo-Json -Compress
  exit 0
}

if (-not $selectedVolObj -and $allVols.Count -gt 0) {
  $fallback = $allVols | Where-Object {
    ([int]$_.DriveType -eq 3) -and ([string]$_.FileSystem -eq 'NTFS') -and -not ($_.SystemVolume -and -not $_.BootVolume) -and ([double]$_.Capacity -ge 100MB)
  } | Sort-Object { if ([string]$_.DriveLetter -eq 'C:') { 0 } else { 1 } }, DriveLetter | Select-Object -First 1
  if ($fallback) {
    $selectedVolObj = $fallback
    $selectedPartClass = if ($fallback.BootVolume -or ([string]$fallback.DriveLetter -ieq 'C:')) { 'OS' } else { 'DATA' }
  }
}

# Req #8: Prefer Volume GUID (\\?\Volume{...}\) directly for Win32_ShadowCopy.Create (no temp drive letter needed)
$volGuid = if ($selectedVolObj -and $selectedVolObj.DeviceID) { [string]$selectedVolObj.DeviceID } else { '' }
$volLetter = if ($selectedVolObj -and $selectedVolObj.DriveLetter) { ([string]$selectedVolObj.DriveLetter).TrimEnd('\') + '\' } else { '' }
$vssTarget = if ($volGuid) { $volGuid } elseif ($volLetter) { $volLetter } else { $candidates[0] }
$volLabel = if ($selectedVolObj -and $selectedVolObj.Label) { [string]$selectedVolObj.Label } else { '' }
$volFs = if ($selectedVolObj -and $selectedVolObj.FileSystem) { [string]$selectedVolObj.FileSystem } else { '' }
$volSizeMb = if ($selectedVolObj -and $selectedVolObj.Capacity) { [math]::Round([double]$selectedVolObj.Capacity / 1MB, 2) } else { 0 }
$volFreeMb = if ($selectedVolObj -and $selectedVolObj.FreeSpace) { [math]::Round([double]$selectedVolObj.FreeSpace / 1MB, 2) } else { 0 }
$isSysVol = [bool]($selectedVolObj -and $selectedVolObj.SystemVolume)
$isBootVol = [bool]($selectedVolObj -and $selectedVolObj.BootVolume)

try {
  try {
    $res = Invoke-CimMethod -Namespace root/cimv2 -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{ Volume = $vssTarget; Context = $vssCtx } -ErrorAction Stop
  } catch {
    $res = (Get-WmiObject -List Win32_ShadowCopy).Create($vssTarget, $vssCtx)
  }
} catch {
  $hr = if ($_.Exception -and $null -ne $_.Exception.HResult) { ('0x{0:X8}' -f ($_.Exception.HResult -band 0xFFFFFFFF)) } else { 'UNKNOWN' }
  throw "Win32_ShadowCopy.Create exception: $($_.Exception.Message) [VolumeGUID=$volGuid, DriveLetter=$volLetter, Target=$vssTarget, PartitionType=$selectedPartClass, Context=$vssCtx, ReturnValue=EXCEPTION, HRESULT=$hr, ExecUser=$execUser, CorrelationID=$corrId, SizeMB=$volSizeMb, FreeMB=$volFreeMb]"
}

if ($res.ReturnValue -ne 0) {
  throw "Win32_ShadowCopy.Create failed with ReturnValue=$($res.ReturnValue) [VolumeGUID=$volGuid, DriveLetter=$volLetter, Target=$vssTarget, PartitionType=$selectedPartClass, Context=$vssCtx, HRESULT=0x00000000, ExecUser=$execUser, CorrelationID=$corrId, Label=$volLabel, FS=$volFs, SizeMB=$volSizeMb, FreeMB=$volFreeMb, SystemVolume=$isSysVol, BootVolume=$isBootVol]"
}
$sc = $null
try { $sc = Get-CimInstance -ClassName Win32_ShadowCopy -ErrorAction Stop | Where-Object { $_.ID -eq $res.ShadowID } } catch { $sc = Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq $res.ShadowID } }
[PSCustomObject]@{
  strategy = 'VSS_SNAPSHOT'
  partition_class = $selectedPartClass
  shadow_id = [string]$res.ShadowID
  device_object = if ($sc) { [string]$sc.DeviceObject } else { [string]$res.ShadowID }
  volume_name = if ($sc) { [string]$sc.VolumeName } else { $vssTarget }
  volume_guid = $volGuid
  drive_letter = $volLetter
  volume_label = $volLabel
  filesystem = $volFs
  size_mb = $volSizeMb
  free_mb = $volFreeMb
  system_volume = $isSysVol
  boot_volume = $isBootVol
  exec_user = $execUser
  correlation_id = $corrId
  return_value = 0
} | ConvertTo-Json -Compress
"""
        create_ps = render_script_template(
            get_active_script("windows_vss_create", default_create_ps),
            {"volume": volume, "volume_candidates": candidates_csv, "trace_id": trace_id},
        )
        # Req #11: Only retry transient VSS ReturnValues (7/9/10/12). Never auto-retry Access Denied or Insufficient Storage!
        rc_c, out_c, err_c = 1, "", ""
        for vss_attempt in range(3):
            rc_c, out_c, err_c = run_powershell(session, create_ps)
            if rc_c == 0 and out_c:
                break
            import re as _re
            combined_err = f"{err_c} {out_c}".strip()
            m_rv = _re.search(r"ReturnValue=(\d+)", combined_err)
            rv_num = int(m_rv.group(1)) if m_rv else -1
            rv_info = classify_vss_return_value(rv_num) if rv_num >= 0 else {"code": "UNKNOWN", "retryable": False, "desc": ""}
            low_err = combined_err.lower()
            is_access_denied = (rv_num == 1) or ("access is denied" in low_err) or ("0x80070005" in low_err) or ("액세스가 거부" in combined_err)
            is_insufficient = (rv_num == 6)
            if is_access_denied:
                raise RuntimeError(
                    f"VSS_ACCESS_DENIED: Windows VSS Shadow Copy creation denied for '{volume}' (CorrelationID={trace_id}): {combined_err}"
                )
            if is_insufficient:
                raise RuntimeError(
                    f"VSS_INSUFFICIENT_STORAGE: Windows VSS Shadow Copy failed with ReturnValue=6 ({rv_info['desc']}) for '{volume}' (CorrelationID={trace_id}): {combined_err}"
                )
            if not rv_info.get("retryable") or vss_attempt == 2:
                extra = f" ({rv_info['code']}: {rv_info['desc']})" if rv_num >= 0 else ""
                raise RuntimeError(
                    f"SNAPSHOT_CREATE_FAILED: Windows VSS Shadow Copy creation failed for volume '{volume}'{extra} (CorrelationID={trace_id}): {combined_err}"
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
