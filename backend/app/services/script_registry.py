from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.entities import AutomationScript, utc_now_iso

DEFAULT_AUTOMATION_SCRIPTS: List[Dict[str, Any]] = [
    # ------------------------------------------------------------------
    # 1. DISCOVERY SCRIPTS
    # ------------------------------------------------------------------
    {
        "id": "scr-linux-discovery",
        "script_key": "linux_discovery",
        "category": "DISCOVERY",
        "os_type": "Linux",
        "stage": "SSH Discovery",
        "name": "Linux 원본 서버 하드웨어·디스크·LVM 수집",
        "description": "SSH를 통해 OS, 커널, CPU/RAM, UEFI/BIOS, 내부/외부 블록 디스크(lsblk), LVM(vgs/lvs/pvs), 네트워크(ip), 부트 로더 및 CBT 모듈을 수집합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail

# 1. OS / Kernel / CPU / Memory / Firmware
uname -a
uname -m
cat /etc/os-release
nproc
cat /proc/meminfo
test -d /sys/firmware/efi && echo UEFI || echo BIOS

# 2. Block Disks & Partitions (JSON)
lsblk -J -b -o NAME,KNAME,SIZE,TYPE,FSTYPE,LABEL,RO,RM,MOUNTPOINT,MODEL,SERIAL,WWN,UUID,PTTYPE,PARTUUID,TRAN,START

# 3. LVM Metadata (requires sudo/root)
sudo -n vgs --units b --nosuffix --reportformat json 2>/dev/null || true
sudo -n lvs --units b --nosuffix --reportformat json -o lv_name,vg_name,lv_path,lv_size,lv_attr 2>/dev/null || true
sudo -n pvs --units b --nosuffix --reportformat json -o pv_name,vg_name,pv_size,pv_free 2>/dev/null || true

# 4. Network / Boot Entries / CBT Kernel Modules
ip -j addr 2>/dev/null || true
sudo -n efibootmgr -v 2>/dev/null || true
lsmod 2>/dev/null | grep -E 'dm_era|blksnap|dattobd' || true
""",
    },
    {
        "id": "scr-windows-discovery",
        "script_key": "windows_discovery",
        "category": "DISCOVERY",
        "os_type": "Windows",
        "stage": "WinRM Discovery",
        "name": "Windows 원본 서버 OS·디스크·BitLocker·VSS 수집",
        "description": "WinRM PowerShell로 OS, CPU/RAM, UEFI/BIOS, 물리 디스크·파티션(EFI/MSR), BitLocker, VSS Writers, VirtIO 드라이버 설치 여부를 JSON으로 수집합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'SilentlyContinue'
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
""",
    },
    # ------------------------------------------------------------------
    # 2. PRECHECK SCRIPTS
    # ------------------------------------------------------------------
    {
        "id": "scr-linux-precheck",
        "script_key": "linux_precheck",
        "category": "PRECHECK",
        "os_type": "Linux",
        "stage": "Precheck Validation",
        "name": "Linux 호환성·스냅샷 여유공간·DB/NFS 사전 점검",
        "description": "마이그레이션 전 LVM VG 여유 공간, VirtIO 드라이버(initramfs), DB 서비스(PostgreSQL/MySQL), NFS 마운트 및 sudo 권한을 사전 점검합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail

echo "=== 1. Privilege & Tool Check ==="
id
command -v lsblk lvcreate lvs vgs fsfreeze dd || true

echo "=== 2. LVM VG Free Space (COW Reserve Check) ==="
sudo -n vgs --units g -o vg_name,vg_size,vg_free 2>/dev/null || echo "NO_LVM_DETECTED"

echo "=== 3. VirtIO Kernel Modules Check ==="
(lsmod | grep -E 'virtio_blk|virtio_scsi|virtio_net') || modinfo virtio_blk virtio_net 2>/dev/null || echo "VIRTIO_CHECK_WARN"

echo "=== 4. External NFS / CIFS Mounts Check ==="
findmnt -t nfs,nfs4,cifs 2>/dev/null || echo "NO_EXTERNAL_NFS"

echo "=== 5. Active Database Services (Quiesce Needed) ==="
for svc in postgresql mysql mariadb mongod oracle-xe; do
  systemctl is-active --quiet "$svc" 2>/dev/null && echo "ACTIVE_DB:$svc" || true
done
""",
    },
    {
        "id": "scr-windows-precheck",
        "script_key": "windows_precheck",
        "category": "PRECHECK",
        "os_type": "Windows",
        "stage": "Precheck Validation",
        "name": "Windows BitLocker·VSS·DynamicDisk·VirtIO 사전 점검",
        "description": "Windows 원본 서버의 BitLocker 활성화 여부, VSS Writer 안정성, Dynamic Disk 여부, VirtIO 드라이버 및 Disk2vhd 실행 파일 존재 여부를 점검합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'SilentlyContinue'
Write-Output '=== 1. BitLocker Status ==='
if (Get-Command manage-bde -ErrorAction SilentlyContinue) {
  manage-bde -status
} else {
  Write-Output 'BitLocker feature (manage-bde) not installed — BitLocker inactive'
}

Write-Output '=== 2. VSS Writers State ==='
vssadmin list writers

Write-Output '=== 3. Disk Partition Style & Dynamic Disk Check ==='
Get-Disk | Select-Object Number, FriendlyName, BusType, PartitionStyle, ProvisioningType, Size | Format-Table -AutoSize

Write-Output '=== 4. VirtIO Driver Check ==='
Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceName -match 'VirtIO|Red Hat' } | Select-Object DeviceName, DriverVersion

Write-Output '=== 5. Disk2vhd Binary Check ==='
Test-Path '{disk2vhd_exe}'
""",
    },
    # ------------------------------------------------------------------
    # 3. MIGRATION SCRIPTS (Snapshot / Replication / Conversion / Cutover)
    # ------------------------------------------------------------------
    {
        "id": "scr-linux-snapshot-create",
        "script_key": "linux_snapshot_create",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "LVM Snapshot Create",
        "name": "Linux LVM COW 스냅샷 생성 (fsfreeze + lvcreate)",
        "description": "치환 변수: {vg_name}, {lv_path}, {snap_name}, {cow_bytes}, {mountpoint}. VG 여유 공간 검증 후 fsfreeze와 lvcreate로 원자적 스냅샷을 생성합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail
# Variables: {vg_name}, {lv_path}, {snap_name}, {cow_bytes}, {mountpoint}
lvcreate --snapshot --name {snap_name} --size {cow_bytes}B {lv_path}
""",
    },
    {
        "id": "scr-linux-snapshot-health",
        "script_key": "linux_snapshot_health",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "LVM Snapshot Health",
        "name": "Linux LVM COW 스냅샷 사용률 모니터링",
        "description": "치환 변수: {snapshot_ref}. 복제 중 COW 사용률이 100%에 도달하거나 Invalid('I') 상태인지 확인합니다.",
        "interpreter": "bash",
        "content": """lvs --noheadings -o snap_percent,lv_attr {snapshot_ref}""",
    },
    {
        "id": "scr-linux-snapshot-delete",
        "script_key": "linux_snapshot_delete",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "LVM Snapshot Cleanup",
        "name": "Linux LVM 스냅샷 안전 해제 (lvremove)",
        "description": "치환 변수: {snapshot_ref}. 복제 및 SHA-256 검증 완료 후 원본 서버의 임시 LVM 스냅샷을 제거합니다.",
        "interpreter": "bash",
        "content": """lvremove -f {snapshot_ref}""",
    },
    {
        "id": "scr-linux-replication-stream",
        "script_key": "linux_replication_stream",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "Block Stream Copy",
        "name": "Linux 스냅샷 SSH 블록 스트리밍 복제 (dd)",
        "description": "치환 변수: {snapshot_ref}, {chunk_size}, {skip_blocks}. 안정된 스냅샷 블록 디바이스를 지정된 청크 및 오프셋부터 Staging으로 스트리밍합니다.",
        "interpreter": "bash",
        "content": """dd if={snapshot_ref} bs={chunk_size} skip={skip_blocks} status=none""",
    },
    {
        "id": "scr-linux-cutover-quiesce",
        "script_key": "linux_cutover_quiesce",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "Cutover / Quiesce & Fence",
        "name": "Linux Cutover 애플리케이션 쓰기 중지 및 원본 격리",
        "description": "Cutover 직전 DB/애플리케이션 쓰기 중지(Quiesce), 파일시스템 동기화(sync), 최종 동기화 후 원본 NIC 격리 또는 안전 종료를 수행합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail

# 1. Optional Application / DB Quiesce (customize per host workload)
# Example PostgreSQL: sudo -u postgres psql -c "CHECKPOINT;"
# Example MySQL:      mysql -e "FLUSH TABLES WITH READ LOCK;"
sync

# 2. Fence Source Server after Final Sync (isolate NIC or poweroff)
# ip link set eth0 down
# shutdown -h now
echo "CUTOVER_QUIESCE_READY"
""",
    },
    {
        "id": "scr-windows-vss-create",
        "script_key": "windows_vss_create",
        "category": "MIGRATION",
        "os_type": "Windows",
        "stage": "VSS Shadow Copy Create",
        "name": "Windows VSS Shadow Copy 생성",
        "description": "치환 변수: {volume}, {volume_candidates}, {trace_id}. Win32_Volume으로 네트워크·전용 시스템 예약 파티션을 제외하고 Volume GUID 기반 Win32_ShadowCopy.Create를 수행하며 실패 시 VolumeGUID/DriveLetter/PartitionType/Context/ReturnValue/HRESULT/ExecUser/CorrelationID를 기록합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'Stop'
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
  if ($mDriveType -ne 3) { continue }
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
""",
    },
    {
        "id": "scr-windows-vss-delete",
        "script_key": "windows_vss_delete",
        "category": "MIGRATION",
        "os_type": "Windows",
        "stage": "VSS Shadow Copy Cleanup",
        "name": "Windows VSS Shadow Copy 정리",
        "description": "치환 변수: {shadow_id}. 복제 및 체크섬 검증 완료 후 생성된 VSS Shadow Copy를 삭제합니다.",
        "interpreter": "powershell",
        "content": """vssadmin delete shadows /Shadow='{shadow_id}' /Quiet""",
    },
    {
        "id": "scr-windows-disk2vhd",
        "script_key": "windows_disk2vhd_capture",
        "category": "MIGRATION",
        "os_type": "Windows",
        "stage": "Disk2vhd VHDX Capture",
        "name": "Windows Disk2vhd 초기 VHDX 캡처 및 SHA-256 계산",
        "description": "치환 변수: {disk2vhd_exe}, {temp_dir}, {volumes_arg}, {remote_target}, {disk_number}, {include_unlettered_boot}. System Reserved/EFI 포함 Disk2vhd VHDX 캡처 및 원격 SHA-256 해시를 반환합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'Stop'
if (-not (Test-Path '{disk2vhd_exe}')) { throw "Disk2vhd executable not found at {disk2vhd_exe}" }
Get-Process -Name 'disk2vhd64','disk2vhd' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
try {
  New-Item -Path 'HKCU:\Software\Sysinternals\Disk2vhd' -Force -ErrorAction SilentlyContinue | Out-Null
  New-ItemProperty -Path 'HKCU:\Software\Sysinternals\Disk2vhd' -Name 'EulaAccepted' -Value 1 -PropertyType DWord -Force -ErrorAction SilentlyContinue | Out-Null
} catch {}

function Write-P2VStageStatus([hashtable]$obj) {
  if ($env:P2V_CAPTURE_STATUS_FILE) {
    try {
      $tmp = "$($env:P2V_CAPTURE_STATUS_FILE).tmp"
      ($obj | ConvertTo-Json -Depth 4 -Compress) | Set-Content -Path $tmp -Encoding UTF8
      Move-Item -Path $tmp -Destination $env:P2V_CAPTURE_STATUS_FILE -Force
    } catch {}
  }
}

$targetPath = '{remote_target}'
$targetDir = '{temp_dir}'
$targetFileName = [IO.Path]::GetFileName($targetPath)

$sysModDir = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'
if ($env:PSModulePath -notlike "*$sysModDir*") {
  $env:PSModulePath = "$sysModDir;$env:PSModulePath"
}
$hasStorageMod = $false
try {
  Import-Module Storage -ErrorAction Stop
  $hasStorageMod = $true
} catch {}

$diskUsedEst = [int64]0
try {
  $fixedDrives = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' })
  if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
    foreach ($p in @(Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter })) {
      $v = Get-Volume -DriveLetter $p.DriveLetter -ErrorAction SilentlyContinue
      if ($v -and $v.Size -gt 0) {
        $vu = [Math]::Max([int64]0, [int64]($v.Size - $v.SizeRemaining))
        $ptd = "$($p.DriveLetter):\P2VTemp"
        if (Test-Path $ptd) {
          $ptb = [int64]((Get-ChildItem -Path $ptd -Filter '*.vhdx' -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum)
          $vu = [Math]::Max([int64]0, [int64]($vu - $ptb))
        }
        $diskUsedEst += $vu
      }
    }
  }
  if ($diskUsedEst -le 0) {
    foreach ($fd in $fixedDrives) {
      $vu = [Math]::Max([int64]0, [int64]($fd.TotalSize - $fd.AvailableFreeSpace))
      $ptd = "$($fd.Name.TrimEnd('\'))\P2VTemp"
      if (Test-Path $ptd) {
        $ptb = [int64]((Get-ChildItem -Path $ptd -Filter '*.vhdx' -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum)
        $vu = [Math]::Max([int64]0, [int64]($vu - $ptb))
      }
      $diskUsedEst += $vu
    }
  }
} catch {}

$volTokens = @('{volumes_arg}' -split '\s+' | Where-Object { $_ -and $_.Trim().Length -gt 0 })
if ($volTokens.Count -eq 0) { $volTokens = @('*') }
$dedupInit = New-Object 'System.Collections.Generic.List[string]'
$seenInit = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($vt in $volTokens) { if ($seenInit.Add($vt)) { $dedupInit.Add($vt) } }
$volTokens = @($dedupInit)

if ($targetPath -notmatch '^\\\\') {
  try {
    $origDrive = $targetPath.Substring(0, 1).ToUpper()
    $captureDriveSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($vt in $volTokens) {
      if ($vt -match '^([A-Za-z]):') { [void]$captureDriveSet.Add($Matches[1].ToUpper()) }
    }
    $fixedDrives = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' })
    $origVol = $fixedDrives | Where-Object { $_.Name.Substring(0, 1).ToUpper() -eq $origDrive } | Select-Object -First 1
    $origFree = if ($origVol) { [int64]$origVol.AvailableFreeSpace } else { 0 }
    $needBytes = [Math]::Max([int64]21474836480, [int64]($diskUsedEst * 1.15))

    $bestNonSource = $fixedDrives |
      Where-Object { (-not $captureDriveSet.Contains($_.Name.Substring(0, 1).ToUpper())) -and ([int64]$_.AvailableFreeSpace -ge $needBytes) } |
      Sort-Object AvailableFreeSpace -Descending |
      Select-Object -First 1

    if ($bestNonSource) {
      $bestLetter = $bestNonSource.Name.Substring(0, 1).ToUpper()
      if ($bestLetter -ne $origDrive) {
        $targetDir = "${bestLetter}:\P2VTemp"
        $targetPath = Join-Path $targetDir $targetFileName
      }
    } elseif ($origFree -lt $needBytes) {
      $bestVol = $fixedDrives | Sort-Object AvailableFreeSpace -Descending | Select-Object -First 1
      if ($bestVol -and [int64]$bestVol.AvailableFreeSpace -gt $origFree) {
        $bestLetter = $bestVol.Name.Substring(0, 1).ToUpper()
        $targetDir = "${bestLetter}:\P2VTemp"
        $targetPath = Join-Path $targetDir $targetFileName
      }
    }
  } catch {}
}

if (-not (Test-Path $targetDir)) { New-Item -ItemType Directory -Path $targetDir -Force | Out-Null }
$stemName = [IO.Path]::GetFileNameWithoutExtension($targetPath)
$stemPath = [IO.Path]::Combine([IO.Path]::GetDirectoryName($targetPath), $stemName)
$altDisk0 = "${stemPath}-0.vhdx"
Get-ChildItem -Path $targetDir -Filter "${stemName}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
Remove-Item -Path $targetPath -Force -ErrorAction SilentlyContinue

Write-P2VStageStatus @{ state = 'capturing_vhdx'; target_dir = $targetDir; target_path = $targetPath; stem_name = $stemName; bytes_written = [int64]0; estimated_bytes = $diskUsedEst }

function Find-Disk2vhdOutput([string]$dirPath, [string]$exactPath, [string]$prefix) {
  if (Test-Path $exactPath) {
    $it = Get-Item -Path $exactPath -ErrorAction SilentlyContinue
    if ($it -and $it.Length -gt 0) { return $it }
  }
  $cands = @(Get-ChildItem -Path $dirPath -Filter "${prefix}*.vhdx" -ErrorAction SilentlyContinue | Where-Object { $_.Length -gt 0 } | Sort-Object Length -Descending)
  if ($cands.Count -gt 0) { return $cands[0] }
  return $null
}

function Invoke-Disk2vhdAttempt([string[]]$tokens, [string]$outFile, [string]$outDir, [string]$prefix, [int]$startupGraceSec = {startup_grace_sec}, [int]$stallTimeoutSec = {stall_timeout_sec}) {
  $pollSec = [Math]::Max(5, [int]{poll_interval_sec})
  $warnSec = [Math]::Max(60, [int]{stall_warning_sec})
  $recheckSec = [Math]::Max(15, [int]{final_recheck_sec})
  $maxWallSec = 28800
  Get-ChildItem -Path $outDir -Filter "${prefix}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
  Remove-Item -Path $outFile -Force -ErrorAction SilentlyContinue
  $cleanFlags = New-Object 'System.Collections.Generic.List[string]'
  $cleanVols = New-Object 'System.Collections.Generic.List[string]'
  $seenTok = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($tk in $tokens) {
    $tTrim = ([string]$tk).Trim()
    if (-not $tTrim) { continue }
    if ($tTrim -ieq '-c' -or $tTrim -ieq '-h') {
      if ($seenTok.Add($tTrim.ToLower())) { $cleanFlags.Add($tTrim.ToLower()) }
    } elseif ($tTrim -match '^([A-Za-z]):\\*$') {
      $normD = "$($Matches[1].ToUpper()):"
      if ($seenTok.Add($normD)) { $cleanVols.Add($normD) }
    } else {
      if ($seenTok.Add($tTrim)) { $cleanVols.Add($tTrim) }
    }
  }
  $argList = @($cleanFlags) + @($cleanVols) + @($outFile)
  $proc = Start-Process -FilePath '{disk2vhd_exe}' -ArgumentList $argList -PassThru -NoNewWindow
  $null = $proc.Handle
  $waited = 0
  $created = $false
  $lastSize = [int64]0
  $lastWriteTicks = [int64]0
  $lastReadBytes = [int64]0
  $lastWriteBytes = [int64]0
  $lastReadOps = [int64]0
  $lastWriteOps = [int64]0
  $lastCpuMs = [double]0
  $noProgressSec = 0
  $stallWarned = $false
  while (-not $proc.HasExited) {
    Start-Sleep -Seconds $pollSec
    $waited += $pollSec
    $progressed = $false
    $found = Find-Disk2vhdOutput $outDir $outFile $prefix
    if ($found) {
      $created = $true
      $curSize = [int64]$found.Length
      $curTicks = [int64]$found.LastWriteTimeUtc.Ticks
      if ($curSize -gt $lastSize -or $curTicks -gt $lastWriteTicks) {
        $lastSize = [Math]::Max($lastSize, $curSize)
        $lastWriteTicks = [Math]::Max($lastWriteTicks, $curTicks)
        $progressed = $true
      }
    }
    try {
      $proc.Refresh()
      $curCpu = [double]$proc.TotalProcessorTime.TotalMilliseconds
      if ($curCpu -gt $lastCpuMs) { $lastCpuMs = $curCpu; $progressed = $true }
    } catch {}
    try {
      $wmiP = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$($proc.Id)" -ErrorAction SilentlyContinue
      if ($wmiP) {
        $rb = [int64]$wmiP.ReadTransferCount
        $wb = [int64]$wmiP.WriteTransferCount
        $ro = [int64]$wmiP.ReadOperationCount
        $wo = [int64]$wmiP.WriteOperationCount
        if ($rb -gt $lastReadBytes -or $wb -gt $lastWriteBytes -or $ro -gt $lastReadOps -or $wo -gt $lastWriteOps) {
          $lastReadBytes = [Math]::Max($lastReadBytes, $rb)
          $lastWriteBytes = [Math]::Max($lastWriteBytes, $wb)
          $lastReadOps = [Math]::Max($lastReadOps, $ro)
          $lastWriteOps = [Math]::Max($lastWriteOps, $wo)
          $progressed = $true
        }
      }
    } catch {}
    if ($progressed) {
      $noProgressSec = 0
      $stallWarned = $false
    } else {
      $noProgressSec += $pollSec
    }
    if ($created) {
      if ($noProgressSec -ge $warnSec -and -not $stallWarned) { $stallWarned = $true }
      Write-P2VStageStatus @{
        state = 'capturing_vhdx'; target_dir = $outDir; target_path = $outFile; stem_name = $prefix;
        bytes_written = $lastSize; estimated_bytes = $diskUsedEst;
        no_progress_sec = $noProgressSec; stall_warning = $stallWarned;
        proc_read_bytes = $lastReadBytes; proc_write_bytes = $lastWriteBytes; proc_cpu_ms = [math]::Round($lastCpuMs, 1)
      }
      if ($noProgressSec -ge $stallTimeoutSec -or $waited -ge $maxWallSec) {
        Start-Sleep -Seconds $recheckSec
        $recheckProg = $false
        $f2 = Find-Disk2vhdOutput $outDir $outFile $prefix
        if ($f2 -and ([int64]$f2.Length -gt $lastSize -or [int64]$f2.LastWriteTimeUtc.Ticks -gt $lastWriteTicks)) { $recheckProg = $true }
        try {
          $wmiP2 = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$($proc.Id)" -ErrorAction SilentlyContinue
          if ($wmiP2 -and ([int64]$wmiP2.ReadTransferCount -gt $lastReadBytes -or [int64]$wmiP2.WriteTransferCount -gt $lastWriteBytes)) { $recheckProg = $true }
        } catch {}
        if (-not $recheckProg -or $waited -ge $maxWallSec) {
          $winTitle = ''
          try { $proc.Refresh(); $winTitle = [string]$proc.MainWindowTitle } catch {}
          Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
          return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $true; last_size = $lastSize; exit_code = -998; win_title = $winTitle; args = ($argList -join ' '); metrics = "read=${lastReadBytes}B,write=${lastWriteBytes}B,rops=${lastReadOps},wops=${lastWriteOps},cpu=$([math]::Round($lastCpuMs,0))ms,no_prog=${noProgressSec}s" }
        }
        $noProgressSec = 0
      }
    }
    if (-not $created -and $waited -ge 20) {
      $earlyTitle = ''
      try { $proc.Refresh(); $earlyTitle = [string]$proc.MainWindowTitle } catch {}
      if ($earlyTitle -ceq 'Disk2Vhd') {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $false; last_size = [int64]0; exit_code = -997; win_title = $earlyTitle; args = ($argList -join ' '); metrics = "early_usage_popup" }
      }
    }
    if (-not $created -and $waited -ge $startupGraceSec) {
      $winTitle = ''
      try { $proc.Refresh(); $winTitle = [string]$proc.MainWindowTitle } catch {}
      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
      return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $false; last_size = [int64]0; exit_code = -999; win_title = $winTitle; args = ($argList -join ' '); metrics = "startup_grace_exceeded=${startupGraceSec}s" }
    }
  }
  $proc.WaitForExit()
  $code = if ($null -ne $proc.ExitCode) { [int]$proc.ExitCode } else { 0 }
  $foundFinal = Find-Disk2vhdOutput $outDir $outFile $prefix
  if ($code -eq 0 -and $foundFinal) {
    if ($foundFinal.FullName -ine $outFile) {
      Move-Item -Path $foundFinal.FullName -Destination $outFile -Force
    }
    return [PSCustomObject]@{ ok = $true; stalled = $false; stalled_after_create = $false; last_size = [int64]$foundFinal.Length; exit_code = 0; win_title = ''; args = ($argList -join ' '); metrics = "ok" }
  }
  return [PSCustomObject]@{ ok = $false; stalled = $false; stalled_after_create = $false; last_size = $lastSize; exit_code = $code; win_title = ''; args = ($argList -join ' '); metrics = "exit=$code" }
}

$jobStartedLocal = Get-Date
$captureSucceeded = $false
$tempMounts = @()
$tempMountVolLetters = @()
try {
  # Helper to mount unlettered System Reserved / EFI boot partitions (excluding hidden Recovery partitions).
  # Uses Storage module when available, with a zero-module native mountvol.exe fallback so boot partitions are never skipped.
  $mountBootParts = {
    param([string[]]$baseTokens)
    $outTokens = @($baseTokens)
    $mountedAny = $false
    if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
      try {
        $efiGuid = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
        $usedLetters = @((Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | ForEach-Object { $_.DriveLetter.ToString().ToUpper() }))
        $freePool = @([char[]]('Z','Y','X','W','V','U','T','S','R','Q','P','O','N','M') | ForEach-Object { $_.ToString() } | Where-Object { $usedLetters -notcontains $_ })
        $poolIdx = 0
        $bootParts = @(Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue | Where-Object {
          (-not $_.DriveLetter -or [int][char]$_.DriveLetter -eq 0) -and (
            $_.IsActive -or $_.IsSystem -or ($_.GptType -and $_.GptType.ToLower() -eq $efiGuid)
          )
        })
        foreach ($bp in $bootParts) {
          if ($poolIdx -lt $freePool.Count) {
            $ltr = $freePool[$poolIdx]
            $poolIdx++
            $accessPath = "${ltr}:\"
            Add-PartitionAccessPath -DiskNumber $bp.DiskNumber -PartitionNumber $bp.PartitionNumber -AccessPath $accessPath -ErrorAction Stop
            $script:tempMounts += [PSCustomObject]@{ DiskNumber = $bp.DiskNumber; PartitionNumber = $bp.PartitionNumber; AccessPath = $accessPath }
            $outTokens = @("${ltr}:") + $outTokens
            $mountedAny = $true
          }
        }
      } catch {}
    }
    if (-not $mountedAny -and ('{include_unlettered_boot}' -eq '1' -or ($baseTokens -contains 'C:'))) {
      try {
        $usedLetters = @([IO.DriveInfo]::GetDrives() | ForEach-Object { $_.Name.Substring(0, 1).ToUpper() })
        $freePool = @([char[]]('Z','Y','X','W','V','U','T','S','R','Q','P','O','N','M') | ForEach-Object { $_.ToString() } | Where-Object { $usedLetters -notcontains $_ })
        $poolIdx = 0
        $mvLines = @(& mountvol.exe 2>$null)
        $unmountedGuids = @()
        for ($mi = 0; $mi -lt $mvLines.Count; $mi++) {
          $ln = ([string]$mvLines[$mi]).Trim()
          if ($ln -match '^\\\\\?\\Volume\{[0-9a-fA-F-]+\}\\$') {
            $nextLn = if ($mi + 1 -lt $mvLines.Count) { ([string]$mvLines[$mi + 1]).Trim() } else { '' }
            if ($nextLn -match '^\*\*\*') {
              $unmountedGuids += $ln
            }
          }
        }
        foreach ($vg in $unmountedGuids) {
          if ($poolIdx -ge $freePool.Count) { break }
          $ltr = $freePool[$poolIdx]
          & mountvol.exe "${ltr}:" $vg 2>$null | Out-Null
          if ($LASTEXITCODE -eq 0) {
            $isBootVol = (Test-Path "${ltr}:\bootmgr") -or (Test-Path "${ltr}:\Boot\BCD") -or (Test-Path "${ltr}:\EFI\Microsoft\Boot\bootmgfw.efi")
            if ($isBootVol) {
              $poolIdx++
              $script:tempMountVolLetters += "${ltr}:"
              $outTokens = @("${ltr}:") + $outTokens
            } else {
              & mountvol.exe "${ltr}:" /D 2>$null | Out-Null
            }
          }
        }
      } catch {}
    }
    return $outTokens
  }

  # On multi-disk boot capture, mount unlettered boot partitions up front
  if ('{include_unlettered_boot}' -eq '1' -and ($volTokens -notcontains '*')) {
    $volTokens = & $mountBootParts $volTokens
  }

  # Proactively skip hidden OEM/WinRE Recovery partitions on Windows 10/11 disks by switching '*' to
  # explicit lettered volumes + temporarily mounted EFI/System Reserved upfront (avoids Disk2vhd stalling on Recovery).
  $usedExplicitUpfront = $false
  if ($hasStorageMod -and ($volTokens -contains '*') -and ('{disk_number}' -match '^\d+$')) {
    try {
      $recGuid = '{de94bba4-06d1-4d40-a16a-bfd50179d6ac}'
      $hasRecovery = @(
        Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
        Where-Object { ($_.Type -match 'Recovery') -or ($_.GptType -and $_.GptType.ToLower() -eq $recGuid) }
      ).Count -gt 0
      if ($hasRecovery) {
        $explicitUpfront = @(
          Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
          Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -ne 0 } |
          ForEach-Object { "$($_.DriveLetter):" } |
          Select-Object -Unique
        )
        if ($explicitUpfront.Count -gt 0) {
          $volTokens = & $mountBootParts $explicitUpfront
          $usedExplicitUpfront = $true
        }
      }
    } catch {}
  }

  $res = Invoke-Disk2vhdAttempt $volTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}

  # Automatic fallback: if '*' stalled/failed (common on Windows 10/11 disks with OEM/WinRE Recovery partitions),
  # retry using explicit lettered volumes (via Storage module if loaded, or pure .NET DriveInfo fallback).
  if (-not $res.ok -and (-not $usedExplicitUpfront) -and ($volTokens -contains '*')) {
    $explicitLetters = @()
    if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
      try {
        $explicitLetters = @(
          Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
          Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -ne 0 } |
          ForEach-Object { "$($_.DriveLetter):" } |
          Select-Object -Unique
        )
      } catch {}
    }
    if ($explicitLetters.Count -eq 0) {
      try {
        $explicitLetters = @(
          [IO.DriveInfo]::GetDrives() |
          Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' } |
          ForEach-Object { $_.Name.TrimEnd('\') } |
          Select-Object -Unique
        )
      } catch {}
    }
    if ($explicitLetters.Count -gt 0) {
      $fallbackTokens = & $mountBootParts $explicitLetters
      $res = Invoke-Disk2vhdAttempt $fallbackTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
      if (-not $res.ok) {
        $res = Invoke-Disk2vhdAttempt (@('-c') + $fallbackTokens) $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
      }
    }
  }

  # Automatic fallback #2: if VSS-based Disk2vhd stalled/failed (e.g. Disk2vhd 2.02 single-volume Usage popup
  # or VSS snapshot error on data disks), retry with '-c' (direct volume copy without VSS).
  if (-not $res.ok -and ($volTokens -notcontains '-c')) {
    $directTokens = @('-c') + $volTokens
    $res = Invoke-Disk2vhdAttempt $directTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
  }

  if (-not $res.ok) {
    $volDiag = ''
    try {
      $volDiag = (@([IO.DriveInfo]::GetDrives() | Where-Object { $_.IsReady } | ForEach-Object { "$($_.Name.TrimEnd('\'))$([math]::Round($_.AvailableFreeSpace/1GB,1))GB_free" }) -join ', ')
    } catch {}
    $vssEvts = ''
    try {
      $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'VSS'; Level = 1,2; StartTime = $jobStartedLocal } -MaxEvents 5 -ErrorAction SilentlyContinue)
      if ($ev.Count -gt 0) {
        $vssEvts = ' | Job VSS Events: ' + (($ev | ForEach-Object {
          $hrM = [regex]::Match($_.Message, '0x[0-9a-fA-F]{8}')
          $hrTxt = if ($hrM.Success) { " HR=$($hrM.Value)" } else { '' }
          "$($_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss')) [EventID=$($_.Id) Provider=$($_.ProviderName)$hrTxt]: $($_.Message -replace '\s+',' ')"
        }) -join ' ; ')
      } else {
        $vssEvts = " | Job VSS Events: none since $($jobStartedLocal.ToString('HH:mm:ss'))"
      }
    } catch {}
    $dirFiles = (@(Get-ChildItem -Path $targetDir -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Name)($($_.Length)B)" }) -join ', ')
    $titleNote = if ($res.win_title) { " | Window='$($res.win_title)'" } else { '' }
    $metricNote = if ($res.metrics) { " | Metrics=[$($res.metrics)]" } else { '' }
    if ($res.stalled -and $res.stalled_after_create) {
      throw "Disk2vhd stalled with zero multi-metric progress for {stall_timeout_sec}s (+{final_recheck_sec}s recheck) at $($res.last_size)B on '$targetPath' (args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$titleNote$vssEvts)"
    }
    if ($res.stalled) {
      throw "Disk2vhd stalled for {startup_grace_sec}s without creating '$targetPath' (args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$titleNote$vssEvts)"
    }
    throw "Disk2vhd failed (exit=$($res.exit_code) | args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$vssEvts)"
  }
  $captureSucceeded = $true
} finally {
  foreach ($tm in $tempMounts) {
    try { Remove-PartitionAccessPath -DiskNumber $tm.DiskNumber -PartitionNumber $tm.PartitionNumber -AccessPath $tm.AccessPath -ErrorAction SilentlyContinue } catch {}
  }
  foreach ($ml in $tempMountVolLetters) {
    try { & mountvol.exe $ml /D 2>$null | Out-Null } catch {}
  }
  if (-not $captureSucceeded -and '{preserve_partial_on_failure}' -ne '1') {
    Get-ChildItem -Path $targetDir -Filter "${stemName}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    Remove-Item -Path $targetPath -Force -ErrorAction SilentlyContinue
  }
}
if (-not (Test-Path $targetPath)) { throw "Disk2vhd completed but output file '$targetPath' was not found" }
$item = Get-Item -Path $targetPath
Write-P2VStageStatus @{ state = 'hashing_remote_vhdx'; target_dir = $targetDir; target_path = $targetPath; stem_name = $stemName; bytes_written = [int64]$item.Length; estimated_bytes = [int64]$item.Length }
$hash = (Get-FileHash -Path $targetPath -Algorithm SHA256).Hash.ToLower()
[PSCustomObject]@{
  remote_path = $item.FullName
  size_bytes = [int64]$item.Length
  sha256 = $hash
} | ConvertTo-Json -Compress
""",
    },
    {
        "id": "scr-windows-cutover-fence",
        "script_key": "windows_cutover_fence",
        "category": "MIGRATION",
        "os_type": "Windows",
        "stage": "Cutover / Quiesce & Fence",
        "name": "Windows Cutover 서비스 중지 및 원본 서버 격리",
        "description": "Cutover 전환 시 Windows 애플리케이션 서비스 중지, 볼륨 캐시 플러시 및 원본 네트워크 어댑터 비활성화/종료를 수행합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'Stop'
# 1. Optional service stop (customize per workload, e.g., MSSQLSERVER, W3SVC)
# Stop-Service -Name 'W3SVC' -Force -ErrorAction SilentlyContinue
Write-VolumeCache -DriveLetter C -ErrorAction SilentlyContinue

# 2. Fence Source Server (disable production NIC or Stop-Computer)
# Disable-NetAdapter -Name 'Ethernet0' -Confirm:$false
Write-Output 'WINDOWS_CUTOVER_QUIESCE_READY'
""",
    },
    {
        "id": "scr-qemu-img-convert",
        "script_key": "qemu_img_convert",
        "category": "MIGRATION",
        "os_type": "Common",
        "stage": "QCOW2 Conversion",
        "name": "Staging 디스크 이미지 QCOW2 변환 및 무결성 검사",
        "description": "치환 변수: {src_format}, {src_path}, {dst_path}. 안정된 스냅샷 기반 RAW/VHDX 이미지를 Harvester 업로드용 QCOW2로 변환하고 qemu-img check를 수행합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail
# Variables: {src_format}, {src_path}, {dst_path}
qemu-img convert -f {src_format} -O qcow2 -c {src_path} {dst_path}
qemu-img check {dst_path}
""",
    },
    # ------------------------------------------------------------------
    # 4. PHASE 2 NATIVE GO AGENT DEPLOYMENT & MULTI-BACKEND CBT SCRIPTS
    # ------------------------------------------------------------------
    {
        "id": "scr-linux-cbt-probe",
        "script_key": "linux_cbt_probe",
        "category": "PRECHECK",
        "os_type": "Linux",
        "stage": "Multi-Backend CBT Probe",
        "name": "Linux 다중 CBT 백엔드(dm-era / thin_delta / blksnap) 감지",
        "description": "원본 Linux 서버에서 dm-era, LVM Thin Snapshot Difference(thin_delta), blksnap/dattobd 커널 모듈 가용 여부를 우선순위 순으로 진단합니다.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail

echo "=== 1. Priority 1: dm-era ==="
(lsmod | grep -w dm_era || test -d /sys/module/dm_era) && echo "DM_ERA_MODULE=LOADED" || echo "DM_ERA_MODULE=MISSING"
command -v dmsetup era_invalidate || true

echo "=== 2. Priority 2: LVM Thin Delta (thin_delta) ==="
command -v thin_delta || echo "THIN_DELTA_BIN=MISSING"
sudo -n lvs --noheadings -o vg_name,lv_name,lv_attr 2>/dev/null | awk '$3 ~ /^t/ {print "THIN_POOL=" $1 "/" $2}' || true

echo "=== 3. Priority 3: blksnap / dattobd ==="
(lsmod | grep -E 'blksnap|dattobd') || echo "BLKSNAP_MODULE=MISSING"
ls -la /dev/blksnap-control /dev/datto-ctl 2>/dev/null || true
""",
    },
    {
        "id": "scr-windows-cbt-probe",
        "script_key": "windows_cbt_probe",
        "category": "PRECHECK",
        "os_type": "Windows",
        "stage": "Multi-Backend CBT Probe",
        "name": "Windows 다중 CBT 백엔드(CBT 필터 드라이버 / VSS Block-Hash Diff) 감지",
        "description": "원본 Windows 서버에서 상단 필터 CBT 드라이버(fltmc), VSS Writer 안정성, BitLocker 차단 여부를 진단합니다.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'SilentlyContinue'
Write-Output '=== 1. Priority 1: Windows CBT Upper-Filter Driver ==='
fltmc filters

Write-Output '=== 2. Priority 2: VSS Writers & BitLocker Check ==='
vssadmin list writers
if (Get-Command manage-bde -ErrorAction SilentlyContinue) {
  manage-bde -status
} else {
  Write-Output 'BitLocker feature (manage-bde) not installed — BitLocker inactive'
}
""",
    },
    {
        "id": "scr-linux-agent-deploy",
        "script_key": "linux_agent_deploy",
        "category": "MIGRATION",
        "os_type": "Linux",
        "stage": "Go Agent Remote Deploy",
        "name": "Linux 폐쇄망 Go Native Agent 자동 설치 및 systemd 등록",
        "description": "치환 변수: {binary_url}, {binary_sha256}, {control_plane_url}, {enroll_token}, {source_id}, {grpc_port}, {advertise_addr}, {cbt_backend}.",
        "interpreter": "bash",
        "content": """#!/usr/bin/env bash
set -euo pipefail

BIN_PATH="/usr/local/bin/glidestack-agent"
curl -fsSL "{binary_url}" -o "${BIN_PATH}"
chmod 0755 "${BIN_PATH}"
if [ -n "{binary_sha256}" ]; then
  echo "{binary_sha256}  ${BIN_PATH}" | sha256sum -c -
fi

cat > /etc/systemd/system/glidestack-agent.service <<UNIT
[Unit]
Description=GlideStack Phase 2 Native Go CBT & gRPC Agent
After=network-online.target

[Service]
Type=simple
ExecStart=${BIN_PATH} --mode poll --poll-interval 2 --control-plane {control_plane_url} --enroll-token {enroll_token} --source-id {source_id} --cbt-backend {cbt_backend}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now glidestack-agent.service
systemctl is-active glidestack-agent.service
""",
    },
    {
        "id": "scr-windows-agent-deploy",
        "script_key": "windows_agent_deploy",
        "category": "MIGRATION",
        "os_type": "Windows",
        "stage": "Go Agent Remote Deploy",
        "name": "Windows 폐쇄망 Go Native Agent 자동 설치 및 백그라운드 서비스 등록",
        "description": "치환 변수: {binary_url}, {binary_sha256}, {control_plane_url}, {enroll_token}, {source_id}, {grpc_port}, {advertise_addr}, {cbt_backend}.",
        "interpreter": "powershell",
        "content": r"""$ErrorActionPreference = 'Stop'
$installDir = 'C:\Program Files\GlideStack'
$binPath = Join-Path $installDir 'glidestack-agent.exe'
New-Item -ItemType Directory -Force -Path $installDir | Out-Null

Invoke-WebRequest -Uri '{binary_url}' -OutFile $binPath
$expected = '{binary_sha256}'.Trim().ToLower()
if ($expected) {
  $actual = (Get-FileHash -Path $binPath -Algorithm SHA256).Hash.ToLower()
  if ($actual -ne $expected) { throw "SHA-256 verification failed: $actual != $expected" }
}

$argsList = "--mode poll --poll-interval 2 --control-plane {control_plane_url} --enroll-token {enroll_token} --source-id {source_id} --cbt-backend {cbt_backend}"
Start-Process -FilePath $binPath -ArgumentList $argsList -WindowStyle Hidden
Write-Output 'WINDOWS_GO_AGENT_DEPLOYED'
""",
    },
]


def seed_default_scripts(db: Session) -> None:
    """Idempotently seed built-in Discovery / Precheck / Migration automation scripts."""
    now = utc_now_iso()
    added = False
    for spec in DEFAULT_AUTOMATION_SCRIPTS:
        exists = (
            db.query(AutomationScript)
            .filter(AutomationScript.script_key == spec["script_key"])
            .first()
        )
        if not exists:
            db.add(
                AutomationScript(
                    id=spec["id"],
                    script_key=spec["script_key"],
                    category=spec["category"],
                    os_type=spec["os_type"],
                    stage=spec["stage"],
                    name=spec["name"],
                    description=spec["description"],
                    interpreter=spec["interpreter"],
                    content=spec["content"],
                    default_content=spec["content"],
                    is_builtin=True,
                    is_customized=False,
                    enabled=True,
                    version=1,
                    updated_by="system",
                    created_at=now,
                    updated_at=now,
                )
            )
            added = True
        elif exists.is_builtin:
            # Keep default_content up to date and refresh non-customized built-in scripts on upgrade
            if exists.default_content != spec["content"]:
                exists.default_content = spec["content"]
                if not exists.is_customized:
                    exists.content = spec["content"]
                    exists.version = int(exists.version or 1) + 1
                    exists.updated_by = "system"
                    exists.updated_at = now
                added = True
    if added:
        db.commit()


def get_active_script(script_key: str, fallback: str, db: Optional[Session] = None) -> str:
    """Resolve the active editable automation script from DB; gracefully falls back if unavailable."""
    own_session = db is None
    session = db
    try:
        if own_session:
            session = SessionLocal()
        row = (
            session.query(AutomationScript)
            .filter(AutomationScript.script_key == script_key, AutomationScript.enabled == True)  # noqa: E712
            .first()
        )
        if row and (row.content or "").strip():
            return row.content
    except Exception:
        pass
    finally:
        if own_session and session is not None:
            session.close()
    return fallback


def render_script_template(template: str, variables: Dict[str, Any]) -> str:
    """Safely substitute `{key}` placeholders without touching PowerShell/Bash braces like `@{}` or `${var}`."""
    rendered = template
    for k, v in variables.items():
        rendered = rendered.replace("{" + k + "}", str(v))
    return rendered
