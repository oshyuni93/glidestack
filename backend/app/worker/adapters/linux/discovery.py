import json
import re
from typing import Any, Dict, List, Optional
from app.core.config import settings
from app.models.entities import SupportGrade
from app.worker.adapters.linux.ssh_client import open_ssh_client, run_ssh_command

# PRD Section 16.3: Harvester v1.8 tested Linux distributions (reference matrix)
HARVESTER_V18_SUPPORTED_LINUX = [
    "Ubuntu 22.04",
    "Ubuntu 24.04",
    "RHEL 9",
    "RHEL 10",
    "Red Hat Enterprise Linux 9",
    "Red Hat Enterprise Linux 10",
    "SLES 15 SP6",
    "SLES 15 SP7",
    "SUSE Linux Micro 6.0",
    "SUSE Linux Micro 6.1",
]


def classify_linux_support_grade(os_version: str) -> str:
    for supported in HARVESTER_V18_SUPPORTED_LINUX:
        if supported.lower() in os_version.lower():
            return SupportGrade.SUPPORTED.value
    if any(k in os_version.lower() for k in ("ubuntu 20.04", "rhel 8", "rocky 8", "rocky 9", "almalinux 9", "sles 15")):
        return SupportGrade.CONDITIONAL.value
    if any(k in os_version.lower() for k in ("centos 7", "rhel 7", "ubuntu 18.04", "debian 11", "debian 12")):
        return SupportGrade.EXPERIMENTAL.value
    return SupportGrade.UNSUPPORTED.value


_ISO9660_UUID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}$")
_EPHEMERAL_SEED_LABELS = {"cidata", "config-2", "cloud-init", "oemdrv", "ignition"}


def _is_ephemeral_seed_or_optical_disk(dev: Dict[str, Any]) -> bool:
    """
    Detect cloud-init NoCloud/ConfigDrive seed disks and virtual ISO/optical drives
    attached as block disks (e.g. /dev/vdb 1 MiB iso9660 'cidata' with ISO-9660 timestamp UUID).
    These should not be migrated as persistent OS/data volumes.
    """
    size_b = int(dev.get("size") or 0)
    fstype = (dev.get("fstype") or "").strip().lower()
    label = (dev.get("label") or "").strip().lower()
    uuid_val = (dev.get("uuid") or "").strip()
    ro_raw = dev.get("ro")
    is_ro = ro_raw in (True, 1, "1", "true", "True")
    rm_raw = dev.get("rm")
    is_rm = rm_raw in (True, 1, "1", "true", "True")
    mountpoint = (dev.get("mountpoint") or "").strip()

    if fstype in ("iso9660", "udf"):
        return True
    if label in _EPHEMERAL_SEED_LABELS:
        return True
    if _ISO9660_UUID_RE.match(uuid_val) and size_b <= 256 * 1024 * 1024 and not mountpoint:
        return True
    if is_ro and size_b <= 256 * 1024 * 1024 and not mountpoint:
        return True
    if is_rm and size_b <= 256 * 1024 * 1024 and not mountpoint and not (dev.get("children") or []):
        return True

    children = dev.get("children") or []
    if children and size_b <= 256 * 1024 * 1024:
        child_fses = {(c.get("fstype") or "").strip().lower() for c in children}
        child_labels = {(c.get("label") or "").strip().lower() for c in children}
        if child_fses.intersection({"iso9660", "udf"}) or child_labels.intersection(_EPHEMERAL_SEED_LABELS):
            return True
    return False


def _parse_meminfo_bytes(meminfo_text: str) -> int:
    for line in meminfo_text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return 0


def _collect_partitions_recursive(node: Dict[str, Any], out: List[Dict[str, Any]], lvs_out: List[Dict[str, Any]]):
    for child in node.get("children", []) or []:
        ctype = (child.get("type") or "").lower()
        name = child.get("name") or ""
        dev_path = f"/dev/mapper/{name}" if ctype == "lvm" else f"/dev/{name}"
        mnt = child.get("mountpoint") or ""
        fstype = child.get("fstype") or ""
        size_b = int(child.get("size") or 0)
        start_sectors = int(child.get("start") or 0)
        if ctype in ("part", "lvm", "crypt"):
            out.append({
                "name": dev_path,
                "start_offset": start_sectors * 512,
                "size_bytes": size_b,
                "fs_type": fstype or ctype,
                "mountpoint": mnt,
                "fs_uuid": child.get("uuid") or child.get("partuuid") or "",
                "is_efi": mnt.lower() == "/boot/efi" or (fstype.lower() == "vfat" and "efi" in mnt.lower()),
                "is_system_reserved": mnt.lower() == "/boot",
            })
        if ctype == "lvm":
            lvs_out.append({
                "name": name,
                "device_path": dev_path,
                "size_bytes": size_b,
                "fs_type": fstype,
                "mountpoint": mnt,
            })
        if child.get("children"):
            _collect_partitions_recursive(child, out, lvs_out)


def _parse_lvm_json(raw_json: str, report_key: str) -> List[Dict[str, Any]]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
        reports = parsed.get("report") or []
        if reports and isinstance(reports[0], dict):
            return reports[0].get(report_key) or []
    except Exception:
        return []
    return []


def _parse_ip_interfaces(ip_json_raw: str, fallback_addr: str) -> List[Dict[str, Any]]:
    interfaces: List[Dict[str, Any]] = []
    if ip_json_raw:
        try:
            items = json.loads(ip_json_raw)
            for item in items:
                ifname = item.get("ifname", "")
                if ifname == "lo":
                    continue
                mac = item.get("address", "")
                ipv4s = [
                    a.get("local")
                    for a in item.get("addr_info", [])
                    if a.get("family") == "inet" and a.get("local")
                ]
                interfaces.append({
                    "name": ifname,
                    "mac": mac,
                    "ip": ipv4s[0] if ipv4s else "",
                })
        except Exception:
            pass
    if not interfaces:
        interfaces.append({"name": "eth0", "mac": "", "ip": fallback_addr})
    return interfaces


def run_linux_ssh_discovery(connection_info: Dict[str, Any]) -> Dict[str, Any]:
    """
    Agentless Linux Discovery over SSH (production mode) or deterministic profile (simulation mode).
    Collects OS, Kernel, CPU, RAM, BIOS/UEFI, Disks, Partitions, LVM VG/LV, Mounts, Network Interfaces.
    """
    profile = connection_info.get("simulation_profile", "standard")
    os_hint = connection_info.get("os_version_hint") or "Ubuntu 24.04.1 LTS (Noble Numbat)"

    if settings.execution_mode == "production":
        ssh = open_ssh_client(connection_info, timeout=15)
        commands_executed: List[str] = []
        try:
            def _exec(cmd: str, sudo: bool = False) -> str:
                commands_executed.append(cmd)
                _, out, _ = run_ssh_command(ssh, cmd, timeout=20, sudo=sudo)
                return out

            uname_out = _exec("uname -a")
            arch_out = _exec("uname -m") or "x86_64"
            os_rel = _exec("cat /etc/os-release")
            nproc_out = _exec("nproc")
            meminfo_out = _exec("cat /proc/meminfo")
            efi_check = _exec("test -d /sys/firmware/efi && echo UEFI || echo BIOS")
            lsblk_raw = _exec(
                "lsblk -J -b -o NAME,KNAME,SIZE,TYPE,FSTYPE,LABEL,RO,RM,MOUNTPOINT,MODEL,SERIAL,WWN,UUID,PTTYPE,PARTUUID,TRAN,START"
            )
            vgs_raw = _exec("vgs --units b --nosuffix --reportformat json 2>/dev/null || true", sudo=True)
            lvs_raw = _exec("lvs --units b --nosuffix --reportformat json -o lv_name,vg_name,lv_path,lv_size,lv_attr 2>/dev/null || true", sudo=True)
            pvs_raw = _exec("pvs --units b --nosuffix --reportformat json -o pv_name,vg_name,pv_size,pv_free 2>/dev/null || true", sudo=True)
            ip_raw = _exec("ip -j addr 2>/dev/null || true")
            efiboot_out = _exec("efibootmgr -v 2>/dev/null || true", sudo=True)
            dm_era_out = _exec("lsmod 2>/dev/null | grep -E 'dm_era|blksnap|dattobd' || true")
        finally:
            ssh.close()

        os_pretty = os_hint
        for line in os_rel.splitlines():
            if line.startswith("PRETTY_NAME="):
                os_pretty = line.split("=", 1)[1].strip().strip('"')
                break

        cpu_threads = int(nproc_out) if nproc_out.isdigit() else 4
        memory_bytes = _parse_meminfo_bytes(meminfo_out) or 8589934592
        firmware = "UEFI" if efi_check.strip() == "UEFI" else "BIOS"

        vg_list = _parse_lvm_json(vgs_raw, "vg")
        lv_list = _parse_lvm_json(lvs_raw, "lv")
        pv_list = _parse_lvm_json(pvs_raw, "pv")

        vg_by_name: Dict[str, Dict[str, Any]] = {}
        for vg in vg_list:
            vname = vg.get("vg_name", "")
            if vname:
                vg_by_name[vname] = {
                    "vg_name": vname,
                    "vg_size_bytes": int(float(vg.get("vg_size") or 0)),
                    "vg_free_bytes": int(float(vg.get("vg_free") or 0)),
                }

        pv_to_vg: Dict[str, str] = {}
        for pv in pv_list:
            if pv.get("pv_name") and pv.get("vg_name"):
                pv_to_vg[pv["pv_name"]] = pv["vg_name"]

        lvs_by_vg: Dict[str, List[Dict[str, Any]]] = {}
        for lv in lv_list:
            vname = lv.get("vg_name", "")
            if vname:
                lvs_by_vg.setdefault(vname, []).append({
                    "lv_name": lv.get("lv_name", ""),
                    "lv_path": lv.get("lv_path") or f"/dev/{vname}/{lv.get('lv_name', '')}",
                    "lv_size_bytes": int(float(lv.get("lv_size") or 0)),
                    "lv_attr": lv.get("lv_attr", ""),
                })

        lsblk_json = json.loads(lsblk_raw) if lsblk_raw else {"blockdevices": []}
        disks: List[Dict[str, Any]] = []
        any_luks = False
        has_btrfs_or_zfs = False

        for dev in lsblk_json.get("blockdevices", []):
            if (dev.get("type") or "").lower() != "disk":
                continue
            dev_name = dev.get("name", "sda")
            if dev_name.startswith(("loop", "ram", "sr", "fd")):
                continue
            if _is_ephemeral_seed_or_optical_disk(dev):
                continue
            tran = (dev.get("tran") or "").lower()
            is_internal = tran not in ("iscsi", "fc", "usb")
            size_b = int(dev.get("size") or 0)
            pttype = (dev.get("pttype") or ("gpt" if firmware == "UEFI" else "dos")).upper()
            part_table = "GPT" if pttype == "GPT" else "MBR"

            partitions: List[Dict[str, Any]] = []
            disk_lvs_mounted: List[Dict[str, Any]] = []
            _collect_partitions_recursive(dev, partitions, disk_lvs_mounted)

            disk_vg_name: Optional[str] = None
            for p in partitions:
                if p["name"] in pv_to_vg:
                    disk_vg_name = pv_to_vg[p["name"]]
                    break
                if "luks" in (p.get("fs_type") or "").lower():
                    any_luks = True
                if (p.get("fs_type") or "").lower() in ("btrfs", "zfs_member"):
                    has_btrfs_or_zfs = True

            is_boot = any(
                p.get("is_efi") or p.get("mountpoint") in ("/", "/boot", "/boot/efi")
                for p in partitions
            ) or dev_name in ("sda", "vda", "nvme0n1")

            vg_info = vg_by_name.get(disk_vg_name, {}) if disk_vg_name else {}
            vg_lvs = lvs_by_vg.get(disk_vg_name, []) if disk_vg_name else []
            primary_lv = vg_lvs[0] if vg_lvs else None
            primary_mount = next(
                (p["mountpoint"] for p in partitions if p.get("mountpoint") in ("/", "/var", "/data")),
                next((p["mountpoint"] for p in partitions if p.get("mountpoint")), ""),
            )

            disks.append({
                "device": f"/dev/{dev_name}",
                "serial": dev.get("serial") or f"SN-{dev_name.upper()}",
                "wwn": dev.get("wwn") or "",
                "device_uuid": dev.get("uuid") or f"disk-{dev_name}",
                "model": (dev.get("model") or "Internal Disk").strip(),
                "size_bytes": size_b,
                "used_bytes": size_b,
                "is_internal": is_internal,
                "is_boot_disk": is_boot,
                "partition_table": part_table,
                "storage_layout": "LVM" if disk_vg_name else "Standard",
                "encryption": "LUKS" if any_luks else "None",
                "partitions": partitions,
                "disk_metadata": {
                    "tran": tran,
                    "vg_name": disk_vg_name,
                    "vg_free_bytes": vg_info.get("vg_free_bytes", 0),
                    "vg_size_bytes": vg_info.get("vg_size_bytes", 0),
                    "primary_lv_path": primary_lv["lv_path"] if primary_lv else None,
                    "primary_mountpoint": primary_mount,
                    "lvs": vg_lvs,
                },
            })

        if not disks:
            raise RuntimeError("DISCOVERY_FAILED: No block disks discovered on Linux source host over SSH.")

        has_lvm = bool(vg_by_name)
        total_vg_free = sum(v.get("vg_free_bytes", 0) for v in vg_by_name.values())
        if has_lvm and total_vg_free > 0:
            snapshot_capable = True
            snapshot_mech = "LVM_COW"
        elif has_btrfs_or_zfs:
            snapshot_capable = True
            snapshot_mech = "BTRFS_ZFS"
        else:
            # Non-LVM (standard ext4/xfs partitions) or LVM with 0 free VG space:
            # allow direct block capture via FS_FREEZE / sync fallback (with precheck WARNING)
            snapshot_capable = True
            snapshot_mech = "FS_FREEZE"
        # PRD v1.1: LVM Snapshot alone is NEVER treated as CBT
        cbt_capable = bool(dm_era_out.strip())
        cbt_mech = (
            f"Kernel Block Tracker Detected ({dm_era_out.splitlines()[0].split()[0]})"
            if cbt_capable
            else "None (Agentless MVP: LVM Snapshot is not CBT per PRD v1.1)"
        )

        primary_part_style = next((d["partition_table"] for d in disks if d["is_boot_disk"]), disks[0]["partition_table"])

        return {
            "os_type": "Linux",
            "os_version": os_pretty,
            "kernel": uname_out,
            "architecture": arch_out,
            "cpu_cores": max(1, cpu_threads // 2) if cpu_threads > 1 else 1,
            "cpu_threads": cpu_threads,
            "memory_bytes": memory_bytes,
            "firmware_type": firmware,
            "partition_style": primary_part_style,
            "bootloader": "GRUB2 (efi-x86_64)" if firmware == "UEFI" else "GRUB2 (i386-pc)",
            "support_grade": classify_linux_support_grade(os_pretty),
            "snapshot_capable": snapshot_capable,
            "snapshot_mechanism": snapshot_mech,
            "cbt_capable": cbt_capable,
            "cbt_mechanism": cbt_mech,
            "encryption_detected": any_luks,
            "encryption_type": "LUKS" if any_luks else "None",
            "disks": disks,
            "commands_executed": commands_executed,
            "efiboot_entries": efiboot_out[:1024] if efiboot_out else "",
            "lvm_metadata": {
                "volume_groups": list(vg_by_name.values()),
                "total_vg_free_bytes": total_vg_free,
                "note": "Agentless SSH discovery completed. LVM Snapshot is COW-based and is NOT CBT.",
            },
            "network_interfaces": _parse_ip_interfaces(ip_raw, connection_info.get("address", "")),
        }

    # --- Simulation mode (deterministic local verification & SW analysis profiles) ---
    is_legacy = profile == "legacy_bios"
    is_no_cbt = profile == "non_lvm_no_cbt"
    wp = connection_info.get("workload_profile") or {}

    firmware = wp.get("firmware_type") or ("BIOS" if is_legacy else "UEFI")
    part_style = "MBR" if firmware == "BIOS" else "GPT"
    storage_layout = "Standard" if is_no_cbt else "LVM"
    sim_cpu_cores = int(wp.get("cpu_cores") or 8)
    sim_cpu_threads = int(wp.get("cpu_threads") or sim_cpu_cores)
    sim_mem_bytes = int(wp.get("memory_gib") or 32) * (1024 ** 3)
    sim_kernel = wp.get("kernel") or "Linux 6.8.0-45-generic #45-Ubuntu SMP PREEMPT_DYNAMIC x86_64"
    sim_nic_name = wp.get("nic") or "eno1"
    sim_disk_gib = int(wp.get("disk_gib") or 0)

    if sim_disk_gib > 0:
        disk_bytes = sim_disk_gib * (1024 ** 3)
        disks = [
            {
                "device": "/dev/sda",
                "serial": f"SN-SWANALYSIS-{sim_disk_gib}G-001",
                "wwn": "0x600050e0a1b2c3d400000101",
                "device_uuid": "scsi-3600050e0a1b2c3d400000101",
                "model": wp.get("disk_model") or "Physical Server Internal Disk",
                "size_bytes": disk_bytes,
                "used_bytes": int(disk_bytes * 0.65),
                "is_internal": True,
                "is_boot_disk": True,
                "partition_table": part_style,
                "storage_layout": storage_layout,
                "encryption": "None",
                "disk_metadata": {
                    "vg_name": None if is_no_cbt else "vg_root",
                    "vg_free_bytes": 0 if is_no_cbt else max(4 * (1024 ** 3), int(disk_bytes * 0.25)),
                    "primary_lv_path": None if is_no_cbt else "/dev/vg_root/lv_root",
                    "primary_mountpoint": "/",
                },
                "partitions": [
                    {
                        "name": "/dev/sda1",
                        "start_offset": 1048576,
                        "size_bytes": 536870912,
                        "fs_type": "vfat" if firmware == "UEFI" else "ext4",
                        "mountpoint": "/boot/efi" if firmware == "UEFI" else "/boot",
                        "fs_uuid": "4A2B-8F01" if firmware == "UEFI" else "b91a2c3d-1111-4222-8333-000000000001",
                        "is_efi": firmware == "UEFI",
                        "is_system_reserved": firmware == "BIOS",
                    },
                    {
                        "name": "/dev/sda2",
                        "start_offset": 537919488,
                        "size_bytes": max(1024 ** 3, disk_bytes - 537919488),
                        "fs_type": "LVM2_member" if storage_layout == "LVM" else "ext4",
                        "mountpoint": "/" if storage_layout != "LVM" else "/dev/mapper/vg_root-lv_root (/)",
                        "fs_uuid": "d73c4e5f-3333-4444-a555-000000000003",
                        "is_efi": False,
                        "is_system_reserved": False,
                    },
                ],
            }
        ]
    else:
        disks = [
            {
                "device": "/dev/sda",
                "serial": "SN-DELL-PERC-H755-001A",
                "wwn": "0x600050e0a1b2c3d400000001",
                "device_uuid": "scsi-3600050e0a1b2c3d400000001",
                "model": "PERC H755 Adapter RAID1 Logical Volume",
                "size_bytes": 107374182400,  # 100 GiB
                "used_bytes": 45097156608,   # 42 GiB
                "is_internal": True,
                "is_boot_disk": True,
                "partition_table": part_style,
                "storage_layout": storage_layout,
                "encryption": "None",
                "disk_metadata": {
                    "vg_name": None if is_no_cbt else "vg_root",
                    "vg_free_bytes": 0 if is_no_cbt else 32212254720,
                    "primary_lv_path": None if is_no_cbt else "/dev/vg_root/lv_root",
                    "primary_mountpoint": "/",
                },
                "partitions": [
                    {
                        "name": "/dev/sda1",
                        "start_offset": 1048576,
                        "size_bytes": 536870912,
                        "fs_type": "vfat" if firmware == "UEFI" else "ext4",
                        "mountpoint": "/boot/efi" if firmware == "UEFI" else "/boot",
                        "fs_uuid": "4A2B-8F01" if firmware == "UEFI" else "b91a2c3d-1111-4222-8333-000000000001",
                        "is_efi": firmware == "UEFI",
                        "is_system_reserved": False,
                    },
                    {
                        "name": "/dev/sda2",
                        "start_offset": 537919488,
                        "size_bytes": 1073741824,
                        "fs_type": "ext4",
                        "mountpoint": "/boot",
                        "fs_uuid": "c82b3d4e-2222-4333-9444-000000000002",
                        "is_efi": False,
                        "is_system_reserved": False,
                    },
                    {
                        "name": "/dev/sda3",
                        "start_offset": 1611661312,
                        "size_bytes": 105762521088,
                        "fs_type": "LVM2_member" if storage_layout == "LVM" else "xfs",
                        "mountpoint": "/" if storage_layout != "LVM" else "/dev/mapper/vg_root-lv_root (/)",
                        "fs_uuid": "d73c4e5f-3333-4444-a555-000000000003",
                        "is_efi": False,
                        "is_system_reserved": False,
                    },
                ],
            },
            {
                "device": "/dev/sdb",
                "serial": "SN-INTEL-NVME-P5520-002B",
                "wwn": "0x55cd2e4153000002",
                "device_uuid": "nvme-eui.55cd2e4153000002",
                "model": "Intel SSDPF2KX038TZ Internal NVMe",
                "size_bytes": 214748364800,  # 200 GiB
                "used_bytes": 85899345920,   # 80 GiB
                "is_internal": True,
                "is_boot_disk": False,
                "partition_table": "GPT",
                "storage_layout": storage_layout,
                "encryption": "None",
                "disk_metadata": {
                    "vg_name": None if is_no_cbt else "vg_data",
                    "vg_free_bytes": 0 if is_no_cbt else 32212254720,
                    "primary_lv_path": None if is_no_cbt else "/dev/vg_data/lv_app",
                    "primary_mountpoint": "/var/lib/app_data",
                },
                "partitions": [
                    {
                        "name": "/dev/sdb1",
                        "start_offset": 1048576,
                        "size_bytes": 214747316224,
                        "fs_type": "xfs",
                        "mountpoint": "/var/lib/app_data",
                        "fs_uuid": "e64d5f6a-4444-4555-b666-000000000004",
                        "is_efi": False,
                        "is_system_reserved": False,
                    }
                ],
            },
            {
                "device": "/dev/sdc",
                "serial": "SN-NETAPP-SAN-LUN-990",
                "wwn": "0x600a09803830445566778899",
                "device_uuid": "mpath-3600a09803830445566778899",
                "model": "NetApp iSCSI External SAN LUN (Excluded)",
                "size_bytes": 1099511627776,  # 1 TiB
                "used_bytes": 549755813888,
                "is_internal": False,
                "is_boot_disk": False,
                "partition_table": "GPT",
                "storage_layout": "External_SAN",
                "encryption": "None",
                "disk_metadata": {},
                "partitions": [],
            },
        ]

    return {
        "os_type": "Linux",
        "os_version": os_hint,
        "kernel": sim_kernel,
        "architecture": "x86_64",
        "cpu_cores": sim_cpu_cores,
        "cpu_threads": sim_cpu_threads,
        "memory_bytes": sim_mem_bytes,
        "firmware_type": firmware,
        "partition_style": part_style,
        "bootloader": "GRUB2 (efi-x86_64)" if firmware == "UEFI" else "GRUB2 (i386-pc)",
        "support_grade": classify_linux_support_grade(os_hint),
        "snapshot_capable": True,
        "snapshot_mechanism": "LVM_COW" if not is_no_cbt else "FS_FREEZE",
        "cbt_capable": not is_no_cbt,
        "cbt_mechanism": "dm-era Block Change Tracking + LVM Thin/COW Delta" if not is_no_cbt else "None",
        "encryption_detected": False,
        "encryption_type": "None",
        "disks": disks,
        "workload_profile": wp,
        "commands_executed": [
            "uname -a",
            "cat /etc/os-release",
            "lsblk -J -b -o NAME,KNAME,SIZE,TYPE,FSTYPE,LABEL,RO,RM,MOUNTPOINT,MODEL,SERIAL,WWN,UUID,PTTYPE,PARTUUID,TRAN,START",
            "vgs --units b --nosuffix --reportformat json",
            "lvs --units b --nosuffix --reportformat json",
            "pvs --units b --nosuffix --reportformat json",
            "ip -j addr",
            "efibootmgr -v",
        ],
        "lvm_metadata": {
            "vg_name": "vg_root" if not is_no_cbt else None,
            "vg_free_bytes": 32212254720 if not is_no_cbt else 0,
            "cow_reserve_recommended_bytes": 16106127360,
            "note": "LVM Snapshot is COW-based and is NOT automatically CBT (PRD v1.1 Section 6.1).",
        },
        "network_interfaces": [
            {"name": sim_nic_name, "mac": "00:1b:21:aa:bb:01", "ip": connection_info.get("address", "10.20.10.11")},
        ],
    }
