from typing import Any, Dict
from app.worker.adapters.base import CaptureAdapter
from app.worker.adapters.linux.discovery import run_linux_ssh_discovery
from app.worker.adapters.linux.snapshot import (
    create_linux_snapshot,
    delete_linux_snapshot,
    verify_linux_snapshot_health,
)
from app.worker.adapters.linux.replication import (
    copy_linux_snapshot_to_staging,
    collect_linux_changed_blocks,
)


class LinuxCaptureAdapter(CaptureAdapter):
    """Linux OS Capture Adapter implementing discovery, precheck, LVM/FS snapshot, and replication."""

    def discover(self, source_id: str, connection_info: Dict[str, Any]) -> Dict[str, Any]:
        return run_linux_ssh_discovery(connection_info)

    def precheck(self, source_id: str, discovery_data: Dict[str, Any]) -> Dict[str, Any]:
        checks = []
        internal_disks = [d for d in discovery_data.get("disks", []) if d.get("is_internal", True)]
        external_disks = [d for d in discovery_data.get("disks", []) if not d.get("is_internal", True)]

        checks.append({
            "check": "INTERNAL_DISKS_ONLY",
            "status": "PASSED" if internal_disks else "BLOCKED",
            "detail": f"{len(internal_disks)} internal disk(s) selected; {len(external_disks)} external SAN/NAS LUN(s) excluded per PRD Section 1.3.",
        })
        checks.append({
            "check": "BOOT_FIRMWARE_DETECTION",
            "status": "PASSED",
            "detail": f"Firmware: {discovery_data.get('firmware_type')}, Partition Table: {discovery_data.get('partition_style')}, Bootloader: {discovery_data.get('bootloader')}",
        })
        snap_ok = bool(discovery_data.get("snapshot_capable"))
        snap_mech = discovery_data.get("snapshot_mechanism") or "UNSUPPORTED_NON_LVM"
        if not snap_ok:
            snap_status = "BLOCKED"
            snap_detail = (
                f"Mechanism: {snap_mech}. Online snapshot unavailable (no LVM VG free space or supported snapshot filesystem)."
            )
        elif snap_mech == "FS_FREEZE":
            snap_status = "WARNING"
            snap_detail = (
                "Mechanism: FS_FREEZE (Non-LVM Direct Block Capture). LVM COW 스냅샷 미지원 환경으로 "
                "sync/fsfreeze 기반 직접 블록 복제를 사용합니다. 유지보수 창(쓰기 최소화) 또는 Plan에서 Crash-consistent 허용 후 진행하세요."
            )
        else:
            snap_status = "PASSED"
            snap_detail = f"Mechanism: {snap_mech}. VG free space verified for COW allocation."

        checks.append({
            "check": "SNAPSHOT_CAPABILITY",
            "status": snap_status,
            "detail": snap_detail,
        })
        cbt_ok = discovery_data.get("cbt_capable", False)
        checks.append({
            "check": "INCREMENTAL_CBT_ELIGIBILITY",
            "status": "PASSED" if cbt_ok else "WARNING",
            "detail": (
                f"CBT Verified ({discovery_data.get('cbt_mechanism')})"
                if cbt_ok
                else "No CBT mechanism detected. LVM Snapshot alone is NOT CBT (PRD Section 7.2). Incremental sync disabled; full copy at cutover required."
            ),
        })
        support_grade = discovery_data.get("support_grade", "Unsupported")
        checks.append({
            "check": "OS_SUPPORT_MATRIX",
            "status": "PASSED" if support_grade in ("Supported", "Conditional") else "WARNING",
            "detail": (
                f"OS '{discovery_data.get('os_version')}' classified as {support_grade} for Infinitystack v1.8.2."
                + (
                    " Legacy/EOL OS detected: test SATA disk bus first and verify virtio initramfs drivers."
                    if support_grade in ("Experimental", "Unsupported")
                    else ""
                )
            ),
        })

        nics = discovery_data.get("network_interfaces") or []
        pci_nics = [n.get("name") for n in nics if (n.get("name") or "").startswith(("enp", "eno", "ens"))]
        if pci_nics:
            checks.append({
                "check": "NIC_INTERFACE_RENAMING_CHECK",
                "status": "WARNING",
                "detail": f"Physical NIC name(s) {pci_nics} use predictable PCI naming; verify /etc/network/interfaces or netplan after KVM virtual NIC switch.",
            })

        wp = discovery_data.get("workload_profile") or {}
        services = [str(s).lower() for s in (wp.get("services") or [])]
        db_svcs = [s for s in services if any(k in s for k in ("postgres", "mysql", "mariadb", "oracle", "mssql"))]
        if db_svcs:
            checks.append({
                "check": "DB_WORKLOAD_CONSISTENCY",
                "status": "WARNING",
                "detail": f"Database workload detected ({', '.join(db_svcs)}). LVM snapshot alone is not application-consistent; configure app_quiesce_command or stop DB before Cutover.",
            })

        nfs_gib = wp.get("nfs_storage_gib") or 0
        if nfs_gib:
            checks.append({
                "check": "EXTERNAL_NFS_STORAGE_CHECK",
                "status": "WARNING",
                "detail": f"Shared NFS file storage ({nfs_gib} GB) is excluded from P2V block capture per PRD v1.1 Section 1.3; migrate separately via NFS/rsync.",
            })

        overall = "PASSED"
        if any(c["status"] == "BLOCKED" for c in checks):
            overall = "BLOCKED"
        elif any(c["status"] == "WARNING" for c in checks):
            overall = "WARNING"

        return {
            "source_id": source_id,
            "overall_status": overall,
            "incremental_supported": cbt_ok,
            "checks": checks,
        }

    def create_snapshot(self, source_id: str, disk_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        return create_linux_snapshot(source_id, disk_id, options)

    def copy_snapshot(self, snapshot_id: str, destination: str, options: Dict[str, Any]) -> Dict[str, Any]:
        return copy_linux_snapshot_to_staging(
            snapshot_ref=snapshot_id,
            destination_path=destination,
            disk_size_bytes=int(options.get("disk_size_bytes", 107374182400)),
            options=options,
        )

    def verify_snapshot(self, snapshot_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        meta = dict(options)
        meta.setdefault("snapshot_ref", snapshot_id)
        return verify_linux_snapshot_health(meta)

    def delete_snapshot(self, snapshot_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        return delete_linux_snapshot(snapshot_id, options)

    def collect_changed_blocks(
        self,
        source_id: str,
        disk_id: str,
        baseline_gen: str,
        target_gen: str,
        cbt_capable: bool,
    ) -> Dict[str, Any]:
        return collect_linux_changed_blocks(source_id, disk_id, baseline_gen, target_gen, cbt_capable)

