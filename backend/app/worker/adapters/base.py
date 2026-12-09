from abc import ABC, abstractmethod
from typing import Any, Dict, List


class CaptureAdapter(ABC):
    """
    Common Capture Adapter contract per PRD Section 5.2.
    Separates Linux and Windows OS-specific discovery, snapshot, and block replication.
    """

    @abstractmethod
    def discover(self, source_id: str, connection_info: Dict[str, Any]) -> Dict[str, Any]:
        """Collect OS, CPU, RAM, Firmware (BIOS/UEFI), Internal Disks, Partitions, LVM/VSS, Encryption."""
        ...

    @abstractmethod
    def precheck(self, source_id: str, discovery_data: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate boot compatibility, snapshot capability, COW space, CBT availability, BitLocker/LUKS."""
        ...

    @abstractmethod
    def create_snapshot(self, source_id: str, disk_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Create a point-in-time snapshot and record its consistency level and evidence."""
        ...

    @abstractmethod
    def copy_snapshot(self, snapshot_id: str, destination: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Copy stable snapshot blocks to staging storage with SHA-256 verification."""
        ...

    @abstractmethod
    def verify_snapshot(self, snapshot_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Verify snapshot integrity, COW usage (<100%), and disk identity match."""
        ...

    @abstractmethod
    def delete_snapshot(self, snapshot_id: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Safely release snapshot only after replication & verification completion (PRD Section 7.2 & 17)."""
        ...

