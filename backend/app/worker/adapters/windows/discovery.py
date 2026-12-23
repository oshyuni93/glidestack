import json
from typing import Any, Dict, List
from app.core.config import settings
from app.models.entities import SupportGrade
from app.services.script_registry import get_active_script
from app.worker.adapters.windows.winrm_client import (
    open_winrm_session,
    parse_vss_writers,
    run_powershell,
)

HARVESTER_V18_SUPPORTED_WINDOWS = [
    "Windows Server 2025",
    "Windows 11",
]

WINDOWS_DISCOVERY_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$procs = @(Get-CimInstance Win32_Processor)
$cores = ($procs | Measure-Object -Property NumberOfCores -Sum).Sum
$threads = ($procs | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
$fw = 'BIOS'
try {
  $null = Confirm-SecureBootUEFI
  $fw = 'UEFI'
} catch {
  if ($_.Exception.Message -match 'Cmdlet not supported on this platform') {
    $fw = 'BIOS'
  } elseif (Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State') {
    $fw = 'UEFI'
  }
}
$bitlockerText = ''
$bitlockerActive = $false
$bdeCmd = Get-Command manage-bde -ErrorAction SilentlyContinue
if ($bdeCmd) {
  try {
    $bitlockerText = (& $bdeCmd.Source -status 2>&1 | Out-String)
    $bitlockerActive = ($bitlockerText -match 'Protection On' -or $bitlockerText -match 'Conversion Status:\s+Fully Encrypted' -or $bitlockerText -match 'Encryption in Progress')
  } catch {
    $bitlockerActive = $false
  }
  $global:LASTEXITCODE = 0
} elseif (Get-Command Get-BitLockerVolume -ErrorAction SilentlyContinue) {
  try {
    $blVols = @(Get-BitLockerVolume -ErrorAction SilentlyContinue)
    $bitlockerActive = (@($blVols | Where-Object { $_.ProtectionStatus -eq 'On' -or [string]$_.VolumeStatus -match 'Encrypted|EncryptionInProgress' }).Count -gt 0)
  } catch {
    $bitlockerActive = $false
  }
} else {
  try {
    $encVols = @(Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume -ErrorAction SilentlyContinue)
    $bitlockerActive = (@($encVols | Where-Object { $_.ProtectionStatus -eq 1 -or $_.ConversionStatus -in @(1, 2) }).Count -gt 0)
  } catch {
    $bitlockerActive = $false
  }
}
$vssText = ''
$vssCmd = Get-Command vssadmin -ErrorAction SilentlyContinue
if ($vssCmd) {
  try {
    $vssText = (& $vssCmd.Source list writers 2>&1 | Out-String)
  } catch {
    $vssText = ''
  }
  $global:LASTEXITCODE = 0
}
$virtioDrivers = @(Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceName -match 'VirtIO|Red Hat' } | Select-Object -ExpandProperty DeviceName)
$cVol = Get-Volume -DriveLetter C -ErrorAction SilentlyContinue
$cTotal = if ($cVol) { [int64]$cVol.Size } else { 0 }
$cFree = if ($cVol) { [int64]$cVol.SizeRemaining } else { 0 }
$d2vPresent = Test-Path 'C:\Tools\disk2vhd64.exe'

$win32Vols = @()
try { $win32Vols = @(Get-CimInstance -ClassName Win32_Volume -ErrorAction SilentlyContinue) } catch { $win32Vols = @() }

$disksOut = @()
foreach ($d in @(Get-Disk | Sort-Object Number)) {
  $parts = @()
  $diskUsedBytes = [int64]0
  $hasVolUsage = $false
  foreach ($p in @(Get-Partition -DiskNumber $d.Number | Sort-Object PartitionNumber)) {
    $vol = $null
    if ($p.DriveLetter) { $vol = Get-Volume -DriveLetter $p.DriveLetter }
    $w32v = $null
    if ($p.DriveLetter) {
      $dlKey = "$($p.DriveLetter):"
      $w32v = $win32Vols | Where-Object { [string]$_.DriveLetter -ieq $dlKey } | Select-Object -First 1
    }
    if (-not $w32v -and $p.AccessPaths) {
      foreach ($ap in @($p.AccessPaths)) {
        if ($ap -match '^\\\\\?\\Volume\{') {
          $w32v = $win32Vols | Where-Object { [string]$_.DeviceID -ieq $ap } | Select-Object -First 1
          if ($w32v) { break }
        }
      }
    }
    if ($vol -and $vol.Size -gt 0) {
      $volUsed = [Math]::Max([int64]0, [int64]($vol.Size - $vol.SizeRemaining))
      $p2vTempDir = "$($p.DriveLetter):\P2VTemp"
      if (Test-Path $p2vTempDir) {
        $p2vTempBytes = [int64]((Get-ChildItem -Path $p2vTempDir -Filter '*.vhdx' -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum)
        $volUsed = [Math]::Max([int64]0, [int64]($volUsed - $p2vTempBytes))
      }
      $diskUsedBytes += $volUsed
      $hasVolUsage = $true
    }
    $gpt = [string]$p.GptType
    $pTypeStr = [string]$p.Type
    $isEfi = ($gpt -ieq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}' -or $pTypeStr -match 'System')
    $isMsr = ($gpt -ieq '{e3c9e316-0b5c-4db8-817d-f92df00215ae}' -or $pTypeStr -match '^Reserved$')
    $isRecovery = ($gpt -ieq '{de94bba4-06d1-4d40-a16a-bfd50179d6ac}' -or $pTypeStr -match 'Recovery')
    $isSysVol = [bool]($w32v -and $w32v.SystemVolume)
    $isBootVol = [bool]($w32v -and $w32v.BootVolume)
    $volDriveType = if ($w32v -and $null -ne $w32v.DriveType) { [int]$w32v.DriveType } else { 3 }
    $volGuid = if ($w32v -and $w32v.DeviceID) { [string]$w32v.DeviceID } else { '' }
    $volLabel = if ($w32v -and $w32v.Label) { [string]$w32v.Label } else { '' }
    $isSysRes = ($isSysVol -and -not $isBootVol) -or ($p.IsActive -and -not $isBootVol -and [int64]$p.Size -lt 600MB) -or ($volLabel -match 'System Reserved|시스템 예약')
    $partClass = if ($volDriveType -ne 3) { 'NETWORK_OR_NON_FIXED' }
      elseif ($isEfi) { 'EFI' }
      elseif ($isMsr) { 'MSR' }
      elseif ($isRecovery) { 'RECOVERY' }
      elseif ($isSysRes) { 'SYSTEM_RESERVED' }
      elseif ($isBootVol -or ($p.DriveLetter -and [string]$p.DriveLetter -ieq 'C')) { 'OS' }
      else { 'DATA' }
    $mp = if ($p.DriveLetter) { "$($p.DriveLetter):\" } elseif ($isEfi) { 'EFI' } elseif ($isSysRes) { 'System Reserved' } else { '' }
    $parts += [PSCustomObject]@{
      name = "Partition $($p.PartitionNumber)"
      partition_number = [int]$p.PartitionNumber
      start_offset = [int64]$p.Offset
      size_bytes = [int64]$p.Size
      fs_type = if ($vol -and $vol.FileSystem) { [string]$vol.FileSystem } elseif ($w32v -and $w32v.FileSystem) { [string]$w32v.FileSystem } elseif ($isEfi) { 'FAT32' } else { $pTypeStr }
      mountpoint = $mp
      fs_uuid = [string]$p.Guid
      volume_guid = $volGuid
      volume_label = $volLabel
      drive_type = $volDriveType
      system_volume = $isSysVol
      boot_volume = $isBootVol
      is_active = [bool]$p.IsActive
      is_efi = [bool]$isEfi
      is_msr = [bool]$isMsr
      is_recovery = [bool]$isRecovery
      is_system_reserved = [bool]$isSysRes
      partition_class = $partClass
    }
  }
  $bus = [string]$d.BusType
  $isInternal = ($bus -notin @('iSCSI', 'Fibre Channel', 'USB', 'File Backed Virtual'))
  $hasLdm = @($parts | Where-Object { $_.fs_type -match 'LDM|Dynamic' }).Count -gt 0
  $isDyn = $hasLdm -or ([string]$d.ProvisioningType -match 'Dynamic')
  $effectiveUsed = if ($hasVolUsage -and $diskUsedBytes -gt 0) { $diskUsedBytes } else { [int64]$d.AllocatedSize }
  $disksOut += [PSCustomObject]@{
    number = [int]$d.Number
    device = "\\.\PhysicalDrive$($d.Number)"
    serial = if ($d.SerialNumber) { ([string]$d.SerialNumber).Trim() } else { "WIN-DISK-$($d.Number)" }
    wwn = [string]$d.UniqueId
    device_uuid = [string]$d.Guid
    model = [string]$d.FriendlyName
    size_bytes = [int64]$d.Size
    used_bytes = $effectiveUsed
    is_internal = [bool]$isInternal
    is_boot_disk = [bool]($d.IsBoot -or $d.IsSystem)
    partition_table = [string]$d.PartitionStyle
    storage_layout = if ($isDyn) { 'DynamicDisk' } else { 'Standard' }
    bus_type = $bus
    encryption = if ($bitlockerActive -and ($d.IsBoot -or $d.IsSystem)) { 'BitLocker' } else { 'None' }
    partitions = $parts
  }
}

[PSCustomObject]@{
  caption = [string]$os.Caption
  version = [string]$os.Version
  build = [string]$os.BuildNumber
  arch = [string]$os.OSArchitecture
  cpu_cores = [int]$cores
  cpu_threads = [int]$threads
  memory_bytes = [int64]$cs.TotalPhysicalMemory
  firmware_type = $fw
  bitlocker_active = [bool]$bitlockerActive
  vss_raw = $vssText
  virtio_drivers = $virtioDrivers
  c_total_bytes = $cTotal
  c_free_bytes = $cFree
  c_used_bytes = [Math]::Max([int64]0, [int64]($cTotal - $cFree))
  disk2vhd_present = [bool]$d2vPresent
  disks = $disksOut
} | ConvertTo-Json -Depth 6 -Compress
"""


def _is_windows_ephemeral_seed_disk(d: Dict[str, Any]) -> bool:
    """
    Detect virtual cloud-init / ConfigDrive / ISO seed disks attached as small block devices
    on Windows VMs (e.g. Harvester/KubeVirt 1 MiB RAW `cloudinitdisk` on PhysicalDrive1).
    """
    if d.get("is_boot_disk"):
        return False
    size_b = int(d.get("size_bytes") or 0)
    if size_b <= 0 or size_b > 256 * 1024 * 1024:
        return False
    part_table = str(d.get("partition_table") or "").strip().upper()
    parts = d.get("partitions") or []
    if isinstance(parts, dict):
        parts = [parts]
    if part_table == "RAW" or not parts:
        return True
    part_fses = {str(p.get("fs_type") or "").strip().upper() for p in parts}
    if part_fses.intersection({"CDFS", "UDF", "ISO9660"}):
        return True
    return False


def classify_windows_support_grade(os_version: str) -> str:
    for supported in HARVESTER_V18_SUPPORTED_WINDOWS:
        if supported.lower() in os_version.lower():
            return SupportGrade.SUPPORTED.value
    if any(k in os_version.lower() for k in ("windows server 2022", "windows server 2019", "windows 10")):
        return SupportGrade.CONDITIONAL.value
    if any(k in os_version.lower() for k in ("windows server 2016", "windows server 2012")):
        return SupportGrade.EXPERIMENTAL.value
    return SupportGrade.UNSUPPORTED.value


def run_windows_winrm_discovery(connection_info: Dict[str, Any]) -> Dict[str, Any]:
    """
    Agentless Windows Discovery via WinRM PowerShell (production mode) or simulation profile.
    Collects OS/Build, BIOS/UEFI, Disks/Partitions (EFI/MSR/System Reserved), BitLocker, Dynamic Disk, VSS Writers, VirtIO.
    """
    profile = connection_info.get("simulation_profile", "standard")
    os_hint = connection_info.get("os_version_hint") or "Microsoft Windows Server 2025 Datacenter (Build 26100)"

    if settings.execution_mode == "production":
        session = open_winrm_session(connection_info)
        discovery_ps = get_active_script("windows_discovery", WINDOWS_DISCOVERY_PS)
        rc, out, err = run_powershell(session, discovery_ps)
        if rc != 0 or not out:
            raise RuntimeError(f"DISCOVERY_FAILED: Windows WinRM PowerShell discovery failed (rc={rc}): {err}")

        try:
            payload = json.loads(out)
        except Exception as exc:
            raise RuntimeError(f"DISCOVERY_FAILED: Unable to parse Windows discovery JSON: {exc}") from exc

        caption = payload.get("caption") or os_hint
        build = payload.get("build") or ""
        os_full = f"{caption} (Build {build})" if build and build not in caption else caption
        firmware = payload.get("firmware_type") or "UEFI"
        bitlocker_active = bool(payload.get("bitlocker_active", False))
        vss_writers = parse_vss_writers(payload.get("vss_raw", ""))
        virtio_drivers = payload.get("virtio_drivers") or []

        raw_disks = payload.get("disks") or []
        if isinstance(raw_disks, dict):
            raw_disks = [raw_disks]

        disks: List[Dict[str, Any]] = []
        any_dynamic = False
        for d in raw_disks:
            if _is_windows_ephemeral_seed_disk(d):
                continue
            parts = d.get("partitions") or []
            if isinstance(parts, dict):
                parts = [parts]
            from app.worker.adapters.windows.vss import classify_windows_partition

            classified_parts = [classify_windows_partition(p) for p in parts]
            vss_eligible_parts = [cp for cp in classified_parts if cp["vss_eligible"]]
            drive_letters = [
                str(cp["drive_letter"]).rstrip("\\")
                for cp in vss_eligible_parts
                if cp.get("drive_letter")
            ]
            volume_guids = [
                str(cp["volume_guid"])
                for cp in vss_eligible_parts
                if cp.get("volume_guid")
            ]
            # Prioritize C: (OS boot volume) first so VSS never picks a temporary/auxiliary letter first
            drive_letters.sort(key=lambda dl: (0 if dl.upper() == "C:" else 1, dl.upper()))
            part_table = str(d.get("partition_table") or ("GPT" if firmware == "UEFI" else "MBR"))
            has_ldm_part = any("ldm" in str(p.get("fs_type") or "").lower() for p in parts)
            storage_layout = d.get("storage_layout") or "Standard"
            if storage_layout == "DynamicDisk" and part_table.upper() == "RAW" and not has_ldm_part:
                storage_layout = "Standard"
            if storage_layout == "DynamicDisk":
                any_dynamic = True
            disks.append({
                "device": d.get("device", r"\\.\PhysicalDrive0"),
                "serial": d.get("serial") or "WIN-DISK-0",
                "wwn": d.get("wwn") or "",
                "device_uuid": d.get("device_uuid") or "",
                "model": d.get("model") or "Windows Disk",
                "size_bytes": int(d.get("size_bytes") or 0),
                "used_bytes": int(d.get("used_bytes") or d.get("size_bytes") or 0),
                "is_internal": bool(d.get("is_internal", True)),
                "is_boot_disk": bool(d.get("is_boot_disk", False)),
                "partition_table": part_table,
                "storage_layout": storage_layout,
                "encryption": d.get("encryption") or ("BitLocker" if bitlocker_active else "None"),
                "partitions": parts,
                "disk_metadata": {
                    "disk_number": d.get("number", 0),
                    "bus_type": d.get("bus_type", ""),
                    "drive_letters": drive_letters,
                    "volume_guids": volume_guids,
                    "classified_partitions": classified_parts,
                    "is_dynamic_disk": storage_layout == "DynamicDisk",
                },
            })

        if not disks:
            raise RuntimeError("DISCOVERY_FAILED: No disks returned by Get-Disk on Windows host.")

        primary_part_style = next((d["partition_table"] for d in disks if d["is_boot_disk"]), disks[0]["partition_table"])

        return {
            "os_type": "Windows",
            "os_version": os_full,
            "architecture": payload.get("arch") or "x86_64",
            "cpu_cores": int(payload.get("cpu_cores") or 4),
            "cpu_threads": int(payload.get("cpu_threads") or 8),
            "memory_bytes": int(payload.get("memory_bytes") or 17179869184),
            "firmware_type": firmware,
            "partition_style": primary_part_style,
            "bootloader": "Windows Boot Manager (bootmgfw.efi)" if firmware == "UEFI" else "Windows Boot Manager (bootmgr)",
            "support_grade": classify_windows_support_grade(os_full),
            "snapshot_capable": (not bitlocker_active) and (not any_dynamic),
            "snapshot_mechanism": "VSS + Disk2vhd (Agentless Initial Capture)",
            # PRD v1.1: Disk2vhd does NOT provide continuous CBT
            "cbt_capable": False,
            "cbt_mechanism": "None (Agentless MVP: Disk2vhd does not provide continuous CBT per PRD v1.1)",
            "encryption_detected": bitlocker_active,
            "encryption_type": "BitLocker" if bitlocker_active else "None",
            "dynamic_disk_detected": any_dynamic,
            "disk2vhd_present": bool(payload.get("disk2vhd_present", False)),
            "capture_temp_space": {
                "total_bytes": int(payload.get("c_total_bytes") or 0),
                "used_bytes": int(payload.get("c_used_bytes") or 0),
                "free_bytes": int(payload.get("c_free_bytes") or 0),
            },
            "vss_writers": vss_writers,
            "virtio_installed": bool(virtio_drivers),
            "virtio_driver_status": (
                f"Installed ({', '.join(virtio_drivers[:3])})"
                if virtio_drivers
                else "Not detected — recommend SATA boot bus first, then inject VirtIO driver via Harvester ISO"
            ),
            "disks": disks,
            "commands_executed": [
                "Get-CimInstance Win32_OperatingSystem",
                "Get-CimInstance Win32_ComputerSystem",
                "Get-Disk / Get-Partition / Get-Volume",
                "manage-bde -status",
                "vssadmin list writers",
            ],
        }

    # --- Simulation mode ---
    bitlocker_active = profile == "bitlocker_enabled"
    is_legacy = profile == "legacy_bios"
    firmware = "BIOS" if is_legacy else "UEFI"
    part_style = "MBR" if is_legacy else "GPT"

    disks = [
        {
            "device": r"\\.\PhysicalDrive0",
            "serial": "SN-HPE-SMARTARRAY-P408I-WIN01",
            "wwn": "0x600508b1001c2d3e4f500001",
            "device_uuid": "win-disk-guid-88a1b2c3-0001-4000-9000-000000000001",
            "model": "HPE Smart Array P408i-a SR Gen10 RAID1",
            "size_bytes": 128849018880,
            "used_bytes": 62277025792,
            "is_internal": True,
            "is_boot_disk": True,
            "partition_table": part_style,
            "storage_layout": "Standard",
            "encryption": "BitLocker" if bitlocker_active else "None",
            "disk_metadata": {"disk_number": 0, "drive_letters": ["C:"], "is_dynamic_disk": False},
            "partitions": [
                {
                    "name": "Partition 1 (EFI System Partition)" if firmware == "UEFI" else "Partition 1 (System Reserved)",
                    "start_offset": 1048576,
                    "size_bytes": 272629760,
                    "fs_type": "FAT32" if firmware == "UEFI" else "NTFS",
                    "mountpoint": "EFI" if firmware == "UEFI" else "System Reserved",
                    "fs_uuid": "WIN-ESP-0001",
                    "is_efi": firmware == "UEFI",
                    "is_system_reserved": firmware == "BIOS",
                },
                {
                    "name": "Partition 2 (Microsoft Reserved MSR)",
                    "start_offset": 273678336,
                    "size_bytes": 16777216,
                    "fs_type": "MSR",
                    "mountpoint": "",
                    "fs_uuid": "WIN-MSR-0002",
                    "is_efi": False,
                    "is_system_reserved": True,
                },
                {
                    "name": "Partition 3 (C: OS Volume)",
                    "start_offset": 290455552,
                    "size_bytes": 128558563328,
                    "fs_type": "NTFS",
                    "mountpoint": "C:\\",
                    "fs_uuid": "NTFS-VOL-C-99A8B7C6",
                    "is_efi": False,
                    "is_system_reserved": False,
                },
            ],
        },
        {
            "device": r"\\.\PhysicalDrive1",
            "serial": "SN-HPE-NVME-DATA-WIN02",
            "wwn": "0x600508b1001c2d3e4f500002",
            "device_uuid": "win-disk-guid-88a1b2c3-0002-4000-9000-000000000002",
            "model": "HPE Enterprise NVMe Internal SSD",
            "size_bytes": 268435456000,
            "used_bytes": 107374182400,
            "is_internal": True,
            "is_boot_disk": False,
            "partition_table": "GPT",
            "storage_layout": "Standard",
            "encryption": "None",
            "disk_metadata": {"disk_number": 1, "drive_letters": ["D:"], "is_dynamic_disk": False},
            "partitions": [
                {
                    "name": "Partition 1 (D: SQL & App Data)",
                    "start_offset": 1048576,
                    "size_bytes": 268434407424,
                    "fs_type": "NTFS",
                    "mountpoint": "D:\\",
                    "fs_uuid": "NTFS-VOL-D-55E4F3A2",
                    "is_efi": False,
                    "is_system_reserved": False,
                }
            ],
        },
    ]

    vss_writers = [
        {"name": "System Writer", "state": "[1] Stable", "last_error": "No error"},
        {"name": "SqlServerWriter", "state": "[1] Stable", "last_error": "No error"},
        {"name": "NTDS", "state": "[1] Stable", "last_error": "No error"},
        {"name": "Registry Writer", "state": "[1] Stable", "last_error": "No error"},
    ]

    return {
        "os_type": "Windows",
        "os_version": os_hint,
        "architecture": "x86_64",
        "cpu_cores": 8,
        "cpu_threads": 16,
        "memory_bytes": 68719476736,
        "firmware_type": firmware,
        "partition_style": part_style,
        "bootloader": "Windows Boot Manager (bootmgfw.efi)" if firmware == "UEFI" else "Windows Boot Manager (bootmgr)",
        "support_grade": classify_windows_support_grade(os_hint),
        "snapshot_capable": not bitlocker_active,
        "snapshot_mechanism": "VSS + Disk2vhd (Initial Capture)",
        "cbt_capable": not bitlocker_active and profile != "non_lvm_no_cbt",
        "cbt_mechanism": (
            "Windows Upper-Filter Volume Change Block Tracker (Verified)"
            if (not bitlocker_active and profile != "non_lvm_no_cbt")
            else "None (Disk2vhd does not provide continuous CBT per PRD v1.1)"
        ),
        "encryption_detected": bitlocker_active,
        "encryption_type": "BitLocker" if bitlocker_active else "None",
        "dynamic_disk_detected": False,
        "vss_writers": vss_writers,
        "virtio_installed": False,
        "virtio_driver_status": "Harvester windows-iso-image-base-template VirtIO injection ready (recommend SATA boot bus first)",
        "disks": disks,
        "commands_executed": [
            "Get-ComputerInfo",
            "Get-Disk",
            "Get-Partition",
            "Get-Volume",
            "Get-CimInstance Win32_OperatingSystem",
            "vssadmin list writers",
            "manage-bde -status",
        ],
    }
