from datetime import datetime, timezone
from enum import Enum
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    BigInteger,
)
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobState(str, Enum):
    """PRD Section 12.1 Job States."""
    CREATED = "CREATED"
    PREFLIGHT = "PREFLIGHT"
    READY = "READY"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    PAUSED = "PAUSED"
    RETRY_WAIT = "RETRY_WAIT"
    CUTOVER_PENDING = "CUTOVER_PENDING"
    CUTOVER_RUNNING = "CUTOVER_RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    NEEDS_ATTENTION = "NEEDS_ATTENTION"


class JobStepType(str, Enum):
    """PRD v1.2 Section 9 & Detailed Design v1.1 Section 11 Job Steps."""
    DISCOVERY = "DISCOVERY"
    PRECHECK = "PRECHECK"
    SNAPSHOT = "SNAPSHOT"
    INITIAL_COPY = "INITIAL_COPY"
    INCREMENTAL_SYNC = "INCREMENTAL_SYNC"
    TEST_ADAPTATION = "TEST_ADAPTATION"
    CONVERSION = "CONVERSION"
    IMAGE_REGISTRATION = "IMAGE_REGISTRATION"
    VM_PROVISIONING = "VM_PROVISIONING"
    VM_VALIDATION = "VM_VALIDATION"
    CUTOVER_PRECHECK = "CUTOVER_PRECHECK"
    FINAL_SYNC = "FINAL_SYNC"
    FINAL_ADAPTATION = "FINAL_ADAPTATION"
    FINAL_IMPORT = "FINAL_IMPORT"
    CUTOVER = "CUTOVER"
    COMPLETED = "COMPLETED"


ORDERED_JOB_STEPS = [
    JobStepType.DISCOVERY.value,
    JobStepType.PRECHECK.value,
    JobStepType.SNAPSHOT.value,
    JobStepType.INITIAL_COPY.value,
    JobStepType.INCREMENTAL_SYNC.value,
    JobStepType.TEST_ADAPTATION.value,
    JobStepType.CONVERSION.value,
    JobStepType.IMAGE_REGISTRATION.value,
    JobStepType.VM_PROVISIONING.value,
    JobStepType.VM_VALIDATION.value,
    JobStepType.CUTOVER_PRECHECK.value,
    JobStepType.FINAL_SYNC.value,
    JobStepType.FINAL_ADAPTATION.value,
    JobStepType.FINAL_IMPORT.value,
    JobStepType.CUTOVER.value,
    JobStepType.COMPLETED.value,
]


class SupportGrade(str, Enum):
    """PRD Section 6.4 OS Support Grades."""
    SUPPORTED = "Supported"
    CONDITIONAL = "Conditional"
    EXPERIMENTAL = "Experimental"
    UNSUPPORTED = "Unsupported"


class ConsistencyLevel(str, Enum):
    """PRD Section 7.1 Consistency Levels."""
    CRASH_CONSISTENT = "Crash-consistent"
    FILESYSTEM_CONSISTENT = "Filesystem-consistent"
    APPLICATION_CONSISTENT = "Application-consistent"


class User(Base):
    __tablename__ = "users"

    id = Column(String(64), primary_key=True)
    username = Column(String(128), unique=True, nullable=False, index=True)
    display_name = Column(String(128), nullable=False, default="")
    password_hash = Column(String(256), nullable=False)
    status = Column(String(32), default="ACTIVE", nullable=False)
    created_at = Column(String(64), default=utc_now_iso)


class Role(Base):
    __tablename__ = "roles"

    id = Column(String(64), primary_key=True)
    name = Column(String(64), unique=True, nullable=False)


class UserRole(Base):
    __tablename__ = "user_roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_id = Column(String(64), ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)


class SourceServer(Base):
    __tablename__ = "source_servers"

    id = Column(String(64), primary_key=True)
    hostname = Column(String(255), nullable=False)
    os_type = Column(String(32), nullable=False)  # Linux | Windows
    os_version = Column(String(128), default="Unidentified (Pending Discovery)")
    address = Column(String(255), nullable=False)
    port = Column(Integer, default=22)
    connection_method = Column(String(32), default="SSH")  # SSH | WinRM | Agent
    architecture = Column(String(64), default="x86_64")
    cpu_cores = Column(Integer, default=0)
    cpu_threads = Column(Integer, default=0)
    memory_bytes = Column(BigInteger, default=0)
    firmware_type = Column(String(32), default="UNKNOWN")  # BIOS | UEFI
    partition_style = Column(String(32), default="UNKNOWN")  # MBR | GPT
    bootloader = Column(String(128), default="UNKNOWN")
    support_grade = Column(String(32), default="Unverified")
    cbt_capable = Column(Boolean, default=False)
    cbt_mechanism = Column(String(128), default="None")
    snapshot_capable = Column(Boolean, default=False)
    snapshot_mechanism = Column(String(128), default="None")
    encryption_detected = Column(Boolean, default=False)
    encryption_type = Column(String(64), default="None")  # None | LUKS | BitLocker
    discovery_status = Column(String(32), default="NEVER_RUN")  # NEVER_RUN | COMPLETED | FAILED
    precheck_status = Column(String(32), default="PENDING")  # PENDING | PASSED | WARNING | BLOCKED
    precheck_report = Column(JSON, default=dict)
    discovery_metadata = Column(JSON, default=dict)
    status = Column(String(32), default="ONLINE")  # ONLINE | QUIESCED | FENCED | OFFLINE
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class SourceDisk(Base):
    __tablename__ = "source_disks"

    id = Column(String(64), primary_key=True)
    source_id = Column(String(64), ForeignKey("source_servers.id", ondelete="CASCADE"), nullable=False, index=True)
    device = Column(String(128), nullable=False)  # e.g., /dev/sda or \\.\PhysicalDrive0
    serial = Column(String(128), nullable=False)
    wwn = Column(String(128), default="")
    device_uuid = Column(String(128), default="")
    model = Column(String(128), default="Generic Disk")
    size_bytes = Column(BigInteger, nullable=False)
    used_bytes = Column(BigInteger, default=0)
    is_internal = Column(Boolean, default=True)  # PRD: Only internal disks migrated
    is_boot_disk = Column(Boolean, default=False)
    partition_table = Column(String(32), default="GPT")  # MBR | GPT
    storage_layout = Column(String(64), default="Standard")  # LVM | ThinLVM | Standard | DynamicDisk | RAID
    encryption = Column(String(64), default="None")  # None | LUKS | BitLocker
    disk_metadata = Column(JSON, default=dict)  # LVM VG/LV path, mountpoints, sector_size, Windows volume letters


class SourcePartition(Base):
    __tablename__ = "source_partitions"

    id = Column(String(64), primary_key=True)
    disk_id = Column(String(64), ForeignKey("source_disks.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(128), nullable=False)
    start_offset = Column(BigInteger, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    fs_type = Column(String(64), nullable=False)  # ext4, xfs, ntfs, vfat, swap, LVM2_member
    mountpoint = Column(String(255), default="")
    fs_uuid = Column(String(128), default="")
    is_efi = Column(Boolean, default=False)
    is_system_reserved = Column(Boolean, default=False)


class SourceCredential(Base):
    __tablename__ = "source_credentials"

    id = Column(String(64), primary_key=True)
    source_id = Column(String(64), ForeignKey("source_servers.id", ondelete="CASCADE"), nullable=False, index=True)
    auth_type = Column(String(32), default="ssh_key")  # ssh_key | password | winrm_cert
    username = Column(String(128), default="root")
    secret_ref = Column(String(255), nullable=False)
    encrypted_payload = Column(Text, nullable=False)
    created_at = Column(String(64), default=utc_now_iso)


class MigrationPlan(Base):
    __tablename__ = "migration_plans"

    id = Column(String(64), primary_key=True)
    name = Column(String(255), nullable=False)
    source_id = Column(String(64), ForeignKey("source_servers.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, default=1, nullable=False)
    spec_hash = Column(String(128), default="", nullable=False)
    target_config = Column(JSON, nullable=False)  # platform, namespace, storage_class, vm_name, cpu, memory_gib, firmware, network, disk_bus
    disk_policy = Column(JSON, nullable=False)  # include_internal_disks, selected_disk_ids, format: qcow2
    consistency_policy = Column(JSON, nullable=False)  # required_level, allow_crash_consistent
    replication_policy = Column(JSON, nullable=False)  # initial_copy, incremental_copy, replication_mode, cutover_required, rollback_policy
    status = Column(String(32), default="CREATED")  # CREATED | VALIDATED | BLOCKED | EXECUTING | COMPLETED
    precheck_status = Column(String(32), default="PENDING")  # PENDING | PASSED | WARNING | FAILED
    precheck_details = Column(JSON, default=dict)
    created_by = Column(String(128), default="admin")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class MigrationJob(Base):
    __tablename__ = "migration_jobs"

    id = Column(String(64), primary_key=True)
    plan_id = Column(String(64), ForeignKey("migration_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_version = Column(Integer, default=1, nullable=False)
    plan_hash = Column(String(128), default="", nullable=False)
    source_id = Column(String(64), nullable=False, index=True)
    state = Column(String(32), default=JobState.CREATED.value, nullable=False)
    current_step = Column(String(64), default=JobStepType.DISCOVERY.value)
    progress = Column(Float, default=0.0)
    verified_bytes = Column(BigInteger, default=0)
    attempt = Column(Integer, default=1, nullable=False)
    lease_epoch = Column(BigInteger, default=0, nullable=False)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=4)
    error_code = Column(String(128), default="")
    error_message = Column(Text, default="")
    error_remediation = Column(Text, default="")
    is_retryable = Column(Boolean, default=True)
    cutover_state = Column(String(64), default="NOT_STARTED")
    cutover_approved_by = Column(String(128), default="")
    cutover_approved_at = Column(String(64), default="")
    cutover_checklist = Column(JSON, default=dict)
    rollback_state = Column(String(64), default="NONE")
    rollback_policy = Column(String(64), default="READ_ONLY_UNTIL_VALIDATED")
    metrics = Column(JSON, default=dict)  # throughput_mbps, iops, latency_ms, initial_bytes, incremental_bytes, eta_seconds
    trace_id = Column(String(64), default="")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)
    completed_at = Column(String(64), default="")


class JobStep(Base):
    __tablename__ = "job_steps"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    step_order = Column(Integer, nullable=False)
    step_type = Column(String(64), nullable=False)
    status = Column(String(32), default="PENDING", nullable=False)  # PENDING | RUNNING | COMPLETED | SKIPPED | FAILED | PAUSED
    progress = Column(Float, default=0.0)
    message = Column(Text, default="")
    started_at = Column(String(64), default="")
    completed_at = Column(String(64), default="")
    duration_ms = Column(Integer, default=0)


class JobEvent(Base):
    __tablename__ = "job_events"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    from_state = Column(String(64), default="")
    to_state = Column(String(64), default="")
    step_type = Column(String(64), default="")
    payload = Column(JSON, default=dict)
    created_at = Column(String(64), default=utc_now_iso)


class OutboxEvent(Base):
    """Transactional Outbox table (PRD Section 5.1)."""
    __tablename__ = "outbox_events"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    payload = Column(JSON, nullable=False)  # WorkerTaskMessage schema v1.0 (no plaintext secrets!)
    status = Column(String(32), default="PENDING", index=True)  # PENDING | PUBLISHED | FAILED
    created_at = Column(String(64), default=utc_now_iso)
    published_at = Column(String(64), default="")


class Snapshot(Base):
    __tablename__ = "snapshots"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    disk_id = Column(String(64), nullable=False, index=True)
    snapshot_ref = Column(String(255), nullable=False)
    mechanism = Column(String(64), nullable=False)  # LVM_COW | THIN_LVM | VSS | FS_FREEZE
    consistency_level = Column(String(64), nullable=False)  # Application-consistent | Filesystem-consistent | Crash-consistent
    consistency_evidence = Column(Text, default="")
    generation_id = Column(String(64), nullable=False)
    cow_allocated_bytes = Column(BigInteger, default=0)
    cow_used_bytes = Column(BigInteger, default=0)
    cow_usage_percent = Column(Float, default=0.0)
    status = Column(String(32), default="ACTIVE")  # ACTIVE | VERIFIED | OVERFLOW | RELEASED
    checksum = Column(String(128), default="")
    created_at = Column(String(64), default=utc_now_iso)
    released_at = Column(String(64), default="")


class ReplicationSession(Base):
    __tablename__ = "replication_sessions"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    disk_id = Column(String(64), nullable=False)
    snapshot_id = Column(String(64), nullable=False)
    engine_type = Column(String(64), default="python-mvp-v1")  # python-mvp-v1 | rust-grpc-v1
    replication_mode = Column(String(64), default="INITIAL_COPY")  # INITIAL_COPY | INCREMENTAL_SYNC | FINAL_SYNC
    generation_id = Column(String(64), nullable=False)
    state = Column(String(32), default="RUNNING")  # RUNNING | PAUSED | COMPLETED | FAILED | CANCELLED
    total_bytes = Column(BigInteger, default=0)
    completed_bytes = Column(BigInteger, default=0)
    block_size_bytes = Column(Integer, default=4194304)  # 4 MiB
    throughput_mbps = Column(Float, default=0.0)
    iops = Column(Float, default=0.0)
    latency_ms = Column(Float, default=0.0)
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class Checkpoint(Base):
    """PRD v1.2 Section 7.3 & Detailed Design v1.1 Section 8.3 Checkpoint Model."""
    __tablename__ = "checkpoints"

    id = Column(String(64), primary_key=True)
    session_id = Column(String(64), ForeignKey("replication_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String(64), nullable=False, index=True)
    disk_id = Column(String(64), nullable=False)
    snapshot_id = Column(String(64), nullable=False)
    generation_id = Column(String(64), nullable=False)
    base_generation = Column(String(64), default="")
    schema_version = Column(Integer, default=1, nullable=False)
    block_size = Column(Integer, default=4194304, nullable=False)
    logical_size = Column(BigInteger, default=0, nullable=False)
    epoch = Column(BigInteger, default=0, nullable=False)
    map_uri = Column(String(512), default="")
    map_sha256 = Column(String(128), default="")
    completed_ranges = Column(JSON, nullable=False)  # e.g. [{"start": 0, "end": 1073741824}]
    completed_bytes = Column(BigInteger, default=0)
    destination_id = Column(String(255), nullable=False)
    checksum = Column(String(128), nullable=False)
    engine_version = Column(String(64), default="python-mvp-1.2.0")
    verification_status = Column(String(32), default="VERIFIED")  # VERIFIED | INVALIDATED
    committed_at = Column(String(64), default=utc_now_iso)


class DiskImage(Base):
    """PRD v1.2 Section 8 & Detailed Design v1.1 Section 6 Disk Images (test vs final separation)."""
    __tablename__ = "disk_images"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    disk_id = Column(String(64), nullable=False)
    generation = Column(Integer, default=1, nullable=False)
    image_stage = Column(String(32), default="test", nullable=False)  # test | final
    adaptation_id = Column(String(64), default="")
    source_format = Column(String(32), default="raw")  # raw | vhd | vhdx | vmdk
    format = Column(String(32), default="qcow2")
    staging_path = Column(String(512), nullable=False)
    staging_url = Column(String(512), nullable=False)
    virtual_size_bytes = Column(BigInteger, default=0)
    actual_size_bytes = Column(BigInteger, default=0)
    checksum = Column(String(128), nullable=False)
    qemu_check_status = Column(String(64), default="PASSED")
    harvester_image_name = Column(String(255), default="")
    harvester_namespace = Column(String(128), default="default")
    harvester_status = Column(String(64), default="STAGED")  # STAGED | IMPORTING | ACTIVE | FAILED
    harvester_manifest = Column(JSON, default=dict)
    created_at = Column(String(64), default=utc_now_iso)


class TargetVM(Base):
    """PRD v1.2 Section 8 & Detailed Design v1.1 Section 10 Target VMs in Infinitystack Harvester."""
    __tablename__ = "target_vms"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(String(64), nullable=False)
    vm_stage = Column(String(32), default="test", nullable=False)  # test | final
    storage_class = Column(String(128), default="harvester-longhorn", nullable=False)
    namespace = Column(String(128), default="default", nullable=False)
    vm_name = Column(String(255), nullable=False, unique=True)
    vm_uid = Column(String(128), nullable=False)
    cpu_cores = Column(Integer, default=4)
    memory_gib = Column(Integer, default=8)
    firmware = Column(String(32), default="UEFI")  # BIOS | UEFI
    disk_bus = Column(String(32), default="virtio")  # virtio | sata | scsi
    nic_model = Column(String(32), default="virtio")
    run_strategy = Column(String(64), default="RerunOnFailure")
    network_isolated = Column(Boolean, default=True)
    status = Column(String(64), default="PROVISIONED")  # PROVISIONED | RUNNING_ISOLATED | VALIDATED | HALTED_FINAL | PRODUCTION_ACTIVE | STOPPED
    ip_address = Column(String(64), default="")
    production_writes_started_at = Column(String(64), default="")
    manifest_yaml = Column(Text, default="")
    created_at = Column(String(64), default=utc_now_iso)


class AdaptationResult(Base):
    """PRD v1.2 Section 6 & Detailed Design v1.1 Section 9 Guest Adaptation Engine Results."""
    __tablename__ = "adaptation_results"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    disk_id = Column(String(64), nullable=False, index=True)
    stage = Column(String(32), default="test", nullable=False)  # test | final
    generation = Column(Integer, default=1, nullable=False)
    ruleset_id = Column(String(128), nullable=False)
    os_family = Column(String(32), nullable=False)  # Linux | Windows
    os_version = Column(String(128), default="")
    architecture = Column(String(32), default="x86_64")
    firmware = Column(String(32), default="UEFI")
    disk_bus = Column(String(32), default="virtio")
    nic_model = Column(String(32), default="virtio")
    source_sha256 = Column(String(128), nullable=False)
    output_sha256 = Column(String(128), nullable=False)
    source_immutable_verified = Column(Boolean, default=True, nullable=False)
    work_image_path = Column(String(512), default="")
    status = Column(String(32), default="PASSED", nullable=False)  # PASSED | WARNING | BLOCKED | FAILED
    boot_validation = Column(String(32), default="pending", nullable=False)  # pending | passed | failed
    changes = Column(JSON, default=list)
    warnings = Column(JSON, default=list)
    manifest = Column(JSON, default=dict)
    created_at = Column(String(64), default=utc_now_iso)


class CutoverApproval(Base):
    """PRD v1.2 Section 3 & Detailed Design v1.1 Section 6 Cutover Approvals bound to plan_hash."""
    __tablename__ = "cutover_approvals"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(String(64), nullable=False, index=True)
    plan_version = Column(Integer, default=1, nullable=False)
    plan_hash = Column(String(128), nullable=False)
    approver = Column(String(128), nullable=False)
    approver_role = Column(String(128), default="")
    recovery_owner = Column(String(128), default="")
    estimated_downtime_seconds = Column(Integer, default=300)
    approval_note = Column(Text, default="")
    status = Column(String(32), default="ACTIVE", nullable=False)  # ACTIVE | USED | INVALIDATED | EXPIRED
    expires_at = Column(String(64), nullable=False)
    used_at = Column(String(64), default="")
    invalidated_reason = Column(Text, default="")
    created_at = Column(String(64), default=utc_now_iso)


class ValidationResult(Base):
    __tablename__ = "validation_results"

    id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    vm_id = Column(String(64), default="")
    test_type = Column(String(64), nullable=False)  # CHECKSUM | PARTITION_TABLE | FILESYSTEM | BOOT_COMPATIBILITY | OS_BOOT | VIRTIO_DRIVER | APPLICATION_SERVICE
    result = Column(String(32), nullable=False)  # PASSED | WARNING | FAILED
    details = Column(Text, default="")
    metrics = Column(JSON, default=dict)
    checked_at = Column(String(64), default=utc_now_iso)


class JobLog(Base):
    """PRD Section 16.2 Structured Job Log Standard."""
    __tablename__ = "job_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(String(64), default=utc_now_iso, index=True)
    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    step_id = Column(String(64), default="")
    source_id = Column(String(64), default="")
    disk_id = Column(String(64), default="")
    component = Column(String(64), nullable=False)  # control-plane | worker | linux-adapter | windows-adapter | qemu-img | harvester-adapter | replication-engine
    event_code = Column(String(64), nullable=False)
    level = Column(String(16), default="INFO")  # INFO | WARN | ERROR
    message = Column(Text, nullable=False)
    duration_ms = Column(Integer, default=0)
    bytes_processed = Column(BigInteger, default=0)
    error_code = Column(String(64), default="")
    trace_id = Column(String(64), default="")


class AuditLog(Base):
    """PRD Section 13.1 & 15.3 Audit Log."""
    __tablename__ = "audit_logs"

    id = Column(String(64), primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    username = Column(String(128), nullable=False)
    user_role = Column(String(128), default="")
    action = Column(String(128), nullable=False, index=True)
    resource = Column(String(255), nullable=False)
    details = Column(JSON, default=dict)
    ip_address = Column(String(64), default="127.0.0.1")
    created_at = Column(String(64), default=utc_now_iso, index=True)


class IdempotencyRecord(Base):
    """PRD v1.2 Section 10 & Detailed Design v1.1 Section 5 API Idempotency-Key store with request hash."""
    __tablename__ = "idempotency_records"

    idempotency_key = Column(String(255), primary_key=True)
    endpoint = Column(String(255), nullable=False)
    request_hash = Column(String(128), default="", nullable=False)
    resource_id = Column(String(64), nullable=False)
    response_payload = Column(JSON, nullable=False)
    created_at = Column(String(64), default=utc_now_iso)


class WorkerNode(Base):
    """Detailed Design v1.1 Section 8.2.3 & 17.1 Worker Health & Capacity Tracking."""
    __tablename__ = "workers"

    worker_id = Column(String(128), primary_key=True)
    hostname = Column(String(255), default="localhost")
    status = Column(String(32), default="READY", nullable=False)  # READY | BUSY | DRAINING | OFFLINE
    cpu_percent = Column(Float, default=0.0)
    memory_used_bytes = Column(BigInteger, default=0)
    staging_free_bytes = Column(BigInteger, default=0)
    staging_total_bytes = Column(BigInteger, default=0)
    active_jobs = Column(Integer, default=0)
    qemu_img_version = Column(String(128), default="unknown")
    rust_engine_version = Column(String(128), default="")
    last_heartbeat = Column(String(64), default=utc_now_iso)


class WorkerLease(Base):
    """Detailed Design v1.1 Section 7.4 Job Execution Lease & Fencing."""
    __tablename__ = "job_leases"

    job_id = Column(String(64), ForeignKey("migration_jobs.id", ondelete="CASCADE"), primary_key=True)
    worker_id = Column(String(128), nullable=False, index=True)
    lease_token = Column(String(64), nullable=False)
    fencing_token = Column(BigInteger, default=1, nullable=False)
    lease_expires_at = Column(String(64), nullable=False, index=True)
    heartbeat_at = Column(String(64), default=utc_now_iso)


class AutomationScript(Base):
    """Editable Discovery / Precheck / Migration automation scripts for heterogeneous environments."""
    __tablename__ = "automation_scripts"

    id = Column(String(64), primary_key=True)
    script_key = Column(String(96), unique=True, nullable=False, index=True)
    category = Column(String(32), nullable=False, index=True)  # DISCOVERY | PRECHECK | MIGRATION
    os_type = Column(String(32), nullable=False, default="Linux")  # Linux | Windows | Common
    stage = Column(String(64), nullable=False)
    name = Column(String(128), nullable=False)
    description = Column(Text, default="")
    interpreter = Column(String(32), nullable=False, default="bash")  # bash | powershell | sh
    content = Column(Text, nullable=False)
    default_content = Column(Text, nullable=False)
    is_builtin = Column(Boolean, default=True, nullable=False)
    is_customized = Column(Boolean, default=False, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    version = Column(Integer, default=1, nullable=False)
    updated_by = Column(String(128), default="system")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class SourceAgent(Base):
    """Phase 2 Go Native Source Agent with Multi-Backend CBT & gRPC Streaming."""
    __tablename__ = "source_agents"

    id = Column(String(64), primary_key=True)
    source_id = Column(String(64), ForeignKey("source_servers.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_name = Column(String(128), nullable=False)
    hostname = Column(String(255), default="")
    os_type = Column(String(32), nullable=False)  # Linux | Windows
    architecture = Column(String(32), default="amd64")
    agent_version = Column(String(64), default="2.0.0-go-grpc")
    communication_mode = Column(String(16), default="POLL", nullable=False)  # POLL (Outbound Pull) | HYBRID | PUSH
    poll_interval_seconds = Column(Integer, default=2, nullable=False)
    last_poll_at = Column(String(64), default="")
    grpc_endpoint = Column(String(255), default="")  # Optional in pure POLL mode; used in HYBRID/PUSH
    grpc_port = Column(Integer, default=50052)
    tls_enabled = Column(Boolean, default=False)
    mtls_fingerprint = Column(String(128), default="")
    auth_token_encrypted = Column(Text, default="")
    auth_token_hash = Column(String(128), default="")
    status = Column(String(32), default="ONLINE", nullable=False)  # ONLINE | DEGRADED | OFFLINE | REVOKED
    cbt_capable = Column(Boolean, default=False)
    cbt_backend = Column(String(64), default="none")  # dm-era | lvm_thin_delta | blksnap | windows_cbt_filter | vss_block_hash_diff | none
    cbt_status = Column(String(32), default="UNSUPPORTED")  # ACTIVE | STANDBY | CONTINUITY_LOST | UNSUPPORTED
    cbt_mechanism_label = Column(String(255), default="None")
    cbt_available_backends = Column(JSON, default=list)
    tracked_disks = Column(JSON, default=list)
    cpu_percent = Column(Float, default=0.0)
    memory_used_bytes = Column(BigInteger, default=0)
    last_heartbeat = Column(String(64), default=utc_now_iso)
    registered_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class AgentEnrollmentToken(Base):
    """One-time / time-bounded enrollment token for air-gapped Source Agent registration."""
    __tablename__ = "agent_enrollment_tokens"

    id = Column(String(64), primary_key=True)
    source_id = Column(String(64), ForeignKey("source_servers.id", ondelete="CASCADE"), nullable=False, index=True)
    token_prefix = Column(String(24), nullable=False)
    token_hash = Column(String(128), nullable=False, index=True)
    preferred_cbt_backend = Column(String(64), default="auto")
    expires_at = Column(String(64), nullable=False)
    used_at = Column(String(64), default="")
    status = Column(String(32), default="ACTIVE", nullable=False)  # ACTIVE | USED | EXPIRED | REVOKED
    created_by = Column(String(128), default="admin")
    created_at = Column(String(64), default=utc_now_iso)


class AgentCommandExecution(Base):
    """Audit & output history for remote script execution and Agent control actions via gRPC."""
    __tablename__ = "agent_command_executions"

    id = Column(String(64), primary_key=True)
    agent_id = Column(String(64), ForeignKey("source_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(String(64), nullable=False, index=True)
    execution_type = Column(String(32), nullable=False, default="SCRIPT")  # SCRIPT | CONTROL
    script_key = Column(String(96), default="")
    script_name = Column(String(160), default="")
    interpreter = Column(String(32), default="bash")
    script_content = Column(Text, default="")
    action = Column(String(64), default="")  # execute_script | probe_cbt | update_config | reload | restart | self_upgrade
    dispatch_mode = Column(String(16), default="POLL", nullable=False)  # POLL | PUSH
    parameters = Column(JSON, default=dict)
    status = Column(String(32), default="QUEUED")  # QUEUED | RUNNING | SUCCEEDED | FAILED | TIMEOUT
    exit_code = Column(Integer, default=0)
    stdout = Column(Text, default="")
    stderr = Column(Text, default="")
    duration_ms = Column(Integer, default=0)
    live_grpc_used = Column(Boolean, default=False)
    executed_by = Column(String(128), default="admin")
    claimed_at = Column(String(64), default="")
    completed_at = Column(String(64), default="")
    created_at = Column(String(64), default=utc_now_iso, index=True)


class SystemSetting(Base):
    """Persistent runtime configuration & system bootstrap markers stored in DB."""
    __tablename__ = "system_settings"

    key = Column(String(128), primary_key=True)
    value_json = Column(JSON, nullable=True)
    encrypted_value = Column(Text, default="")
    is_secret = Column(Boolean, default=False, nullable=False)
    updated_by = Column(String(128), default="system")
    updated_at = Column(String(64), default=utc_now_iso)


class InfinitystackEndpoint(Base):
    """Registered Infinitystack v1.8.2 (Harvester) API endpoints (1 or more required)."""
    __tablename__ = "infinitystack_endpoints"

    id = Column(String(64), primary_key=True)
    name = Column(String(128), unique=True, nullable=False, index=True)
    api_url = Column(String(512), nullable=False)
    namespace = Column(String(128), default="default", nullable=False)
    encrypted_api_token = Column(Text, default="", nullable=False)
    verify_ssl = Column(Boolean, default=True, nullable=False)
    ca_cert_path = Column(String(512), default="", nullable=False)
    is_default = Column(Boolean, default=False, nullable=False, index=True)
    description = Column(Text, default="", nullable=False)
    created_by = Column(String(128), default="system")
    updated_by = Column(String(128), default="system")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class ImageMigrationJob(Base):
    """Standalone VHDX / VMDK / OVA -> QCOW2 -> Infinitystack Image Registration -> Auto VM Provisioning job."""
    __tablename__ = "image_migration_jobs"

    id = Column(String(64), primary_key=True)
    name = Column(String(160), nullable=False)
    input_mode = Column(String(32), default="upload", nullable=False)  # upload | staging_file
    source_filename = Column(String(255), nullable=False)
    source_format = Column(String(32), nullable=False)  # vhdx | vhd | vmdk | ova | qcow2 | raw
    source_path = Column(String(512), nullable=False)
    source_size_bytes = Column(BigInteger, default=0)

    # Target Infinitystack Harvester VM config
    cluster_id = Column(String(64), default="infinitystack-local")
    namespace = Column(String(128), default="default")
    storage_class = Column(String(128), default="harvester-longhorn")
    network_name = Column(String(128), default="management")
    nic_model = Column(String(32), default="virtio")
    disk_bus = Column(String(32), default="virtio")
    vm_name = Column(String(128), nullable=False)
    os_type = Column(String(32), default="Linux")  # Linux | Windows
    firmware = Column(String(16), default="UEFI")  # UEFI | BIOS
    cpu = Column(Integer, default=4)
    memory_gib = Column(Integer, default=8)
    target_volume_gib = Column(Integer, default=0)  # 0 = auto (capped by max_vm_volume_gib)
    auto_create_vm = Column(Boolean, default=True, nullable=False)
    virtio_container_disk_image = Column(String(255), default="")
    ssh_key_names = Column(JSON, default=list)

    # Pipeline state & outputs
    state = Column(String(32), default="QUEUED", nullable=False, index=True)  # QUEUED | RUNNING | COMPLETED | FAILED
    current_stage = Column(String(64), default="QUEUED")  # QUEUED | EXTRACTING | CONVERTING | REGISTERING_IMAGE | PROVISIONING_VM | COMPLETED | FAILED
    progress = Column(Float, default=0.0)
    speed_mbps = Column(Float, default=0.0)
    stage_message = Column(Text, default="")
    error_message = Column(Text, default="")

    qcow2_paths = Column(JSON, default=list)
    harvester_image_names = Column(JSON, default=list)
    harvester_vm_name = Column(String(128), default="")
    vm_manifest_yaml = Column(Text, default="")
    metrics = Column(JSON, default=dict)

    created_by = Column(String(128), default="admin")
    created_at = Column(String(64), default=utc_now_iso, index=True)
    updated_at = Column(String(64), default=utc_now_iso)
    completed_at = Column(String(64), default="")


class MappingProfile(Base):
    """Reusable Target Network / StorageClass / Policy template for bulk Migration Plan generation (100~200 servers)."""
    __tablename__ = "mapping_profiles"

    id = Column(String(64), primary_key=True)
    name = Column(String(128), unique=True, nullable=False, index=True)
    description = Column(Text, default="")
    cluster_id = Column(String(64), default="infinitystack-local", nullable=False)
    namespace = Column(String(128), default="default", nullable=False)
    storage_class = Column(String(128), default="harvester-longhorn", nullable=False)
    network_name = Column(String(128), default="management", nullable=False)
    subnet_network_map = Column(JSON, default=dict)  # e.g. {"192.168.10.": "default/vlan-10"}
    nic_model = Column(String(32), default="virtio", nullable=False)
    disk_bus = Column(String(32), default="virtio", nullable=False)
    virtio_container_disk_image = Column(String(255), default="registry.suse.com/suse/vmdp/vmdp:2.5.5")
    ssh_key_names = Column(JSON, default=list)
    cutover_mode = Column(String(32), default="direct", nullable=False)  # direct | two_stage
    incremental_copy = Column(String(32), default="disabled", nullable=False)  # disabled | optional | required
    replication_mode = Column(String(32), default="auto", nullable=False)  # auto | cbt | hash_delta | full_recopy
    per_disk_streaming = Column(Boolean, default=True, nullable=False)
    max_vm_volume_gib = Column(Integer, default=500, nullable=False)
    vm_name_prefix = Column(String(32), default="")
    vm_name_suffix = Column(String(32), default="-vm")
    created_by = Column(String(128), default="admin")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class ProtectionGroup(Base):
    """Service-level Migration Wave / Protection Group with Tier boot-order & concurrency control."""
    __tablename__ = "protection_groups"

    id = Column(String(64), primary_key=True)
    name = Column(String(160), unique=True, nullable=False, index=True)
    description = Column(Text, default="")
    max_concurrency = Column(Integer, default=2, nullable=False)  # Recommended default: 2 (protects 678GB staging)
    on_failure_policy = Column(String(32), default="PAUSE_ON_FAILURE", nullable=False)  # PAUSE_ON_FAILURE | CONTINUE_OTHERS
    state = Column(String(32), default="DRAFT", nullable=False, index=True)  # DRAFT | READY | RUNNING | PAUSED | CUTOVER_PENDING | COMPLETED | PARTIAL_FAILED
    created_by = Column(String(128), default="admin")
    created_at = Column(String(64), default=utc_now_iso, index=True)
    updated_at = Column(String(64), default=utc_now_iso)


class ProtectionGroupMember(Base):
    """Ordered member Plan inside a ProtectionGroup (boot_order Tier 1: DB -> Tier 2: WAS -> Tier 3: WEB)."""
    __tablename__ = "protection_group_members"

    id = Column(String(64), primary_key=True)
    group_id = Column(String(64), ForeignKey("protection_groups.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(String(64), ForeignKey("migration_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(String(64), nullable=False, index=True)
    boot_order = Column(Integer, default=1, nullable=False)
    member_state = Column(String(32), default="PENDING", nullable=False)  # PENDING | RUNNING | CUTOVER_PENDING | COMPLETED | FAILED | SKIPPED
    latest_job_id = Column(String(64), default="")
    error_summary = Column(Text, default="")
    created_at = Column(String(64), default=utc_now_iso)
    updated_at = Column(String(64), default=utc_now_iso)


class ApiToken(Base):
    """Revocable Personal / Automation API Bearer Token (SHA-256 hashed at rest)."""
    __tablename__ = "api_tokens"

    id = Column(String(64), primary_key=True)
    user_id = Column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    username = Column(String(128), nullable=False, index=True)
    name = Column(String(128), nullable=False)
    token_prefix = Column(String(32), nullable=False)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    roles = Column(JSON, default=list)
    status = Column(String(32), default="ACTIVE", nullable=False, index=True)  # ACTIVE | REVOKED
    expires_at = Column(String(64), nullable=False)
    last_used_at = Column(String(64), default="")
    created_at = Column(String(64), default=utc_now_iso, index=True)




