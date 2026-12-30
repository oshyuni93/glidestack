from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

SUPPORTED_NIC_MODELS = ("virtio", "e1000", "e1000e", "ne2k_pci", "pcnet", "rtl8139")


def _normalize_and_validate_nic_model(value: str) -> str:
    cleaned = (value or "virtio").strip().lower()
    if cleaned not in SUPPORTED_NIC_MODELS:
        allowed = ", ".join(SUPPORTED_NIC_MODELS)
        raise ValueError(f"Unsupported nic_model '{value}'. Allowed values: {allowed}")
    return cleaned


# --- Worker Task Message Schema v1.0 (PRD Section 5.1) ---
class WorkerTaskMessage(BaseModel):
    schema_version: str = "1.0"
    task_id: str
    job_id: str
    step_id: str
    task_type: str
    idempotency_key: str
    trace_id: str
    config_ref: str
    created_at: str


# --- Auth & Users ---
class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: Dict[str, Any]


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=6)


class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    display_name: str = Field(default="", max_length=128)
    password: str = Field(..., min_length=6, max_length=128)
    roles: List[str] = Field(default_factory=lambda: ["Viewer"])
    status: str = Field(default="ACTIVE", description="ACTIVE | LOCKED | DISABLED")


class UserUpdateRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=128)
    roles: Optional[List[str]] = None
    status: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)


# --- Source Server Schemas (PRD Section 14.1) ---
class SourceCreateRequest(BaseModel):
    hostname: str
    os_type: str = Field(..., description="Linux or Windows")
    address: str
    port: int = 22
    connection_method: str = "SSH"
    auth_type: Optional[str] = Field(
        default=None,
        description="ssh_key | ssh_password | winrm_password | winrm_ntlm | winrm_cert",
    )
    username: str = "root"
    secret_payload: str = "ssh-rsa-or-winrm-secret"
    os_version_hint: Optional[str] = None
    simulation_profile: Optional[str] = Field(
        default="standard",
        description="standard | legacy_bios | bitlocker_enabled | non_lvm_no_cbt",
    )
    workload_profile: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional AS-IS SW analysis metadata (cpu_cores, memory_gib, disk_gib, kernel, nic, services, nfs_storage_gib)",
    )


class SourceUpdateRequest(BaseModel):
    hostname: Optional[str] = None
    os_type: Optional[str] = None
    address: Optional[str] = None
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    connection_method: Optional[str] = None
    os_version: Optional[str] = None
    auth_type: Optional[str] = None
    username: Optional[str] = None
    secret_payload: Optional[str] = None
    simulation_profile: Optional[str] = None


# --- Migration Plan Schemas (PRD v1.2 Section 10 & Detailed Design v1.1 Section 5) ---
class TargetConfigSchema(BaseModel):
    platform: str = "harvester"
    cluster_id: str = "infinitystack-local"
    namespace: str = "default"
    storage_class: str = "harvester-longhorn"
    vm_name: str
    cpu: int = 4
    memory_gib: int = 8
    firmware: Optional[str] = None  # Preserve source BIOS/UEFI if omitted or 'preserve'
    disk_bus: str = "virtio"
    nic_model: str = "virtio"
    network_name: str = "management"
    ssh_key_names: List[str] = Field(default_factory=list)
    virtio_container_disk_image: Optional[str] = Field(
        default=None,
        description="Windows VirtIO driver containerDisk image (None=default, empty string=disable CD-ROM)",
    )

    @field_validator("nic_model")
    @classmethod
    def validate_nic_model(cls, v: str) -> str:
        return _normalize_and_validate_nic_model(v)


class DiskPolicySchema(BaseModel):
    include_internal_disks: bool = True
    selected_disk_ids: Optional[List[str]] = None
    target_volume_sizes_gib: Optional[Dict[str, int]] = Field(
        default=None,
        description="Optional per-disk target VM volume size override in GiB (capped by max_vm_volume_gib, default 500 GiB)",
    )
    per_disk_streaming: bool = Field(
        default=False,
        description="Process one disk at a time (Capture -> Adapt -> Convert -> Register -> Immediate Cleanup) to minimize staging footprint",
    )
    auto_shrink_enabled: bool = Field(
        default=True,
        description="Enable staging-side offline disk shrink (2-Tier: In-place + New Target Disk Rebuild) for disks >= threshold",
    )
    auto_shrink_threshold_gib: int = Field(default=300, ge=20, le=4096)
    auto_shrink_headroom_pct: int = Field(default=30, ge=10, le=100)
    auto_shrink_drop_trailing_recovery: bool = True
    shrink_failure_policy: str = Field(
        default="fail_fast",
        description="fail_fast (abort conversion if target shrunk virtual-size cannot be achieved) | fallback_original (keep original virtual size and align PVC)",
    )
    format: str = "qcow2"


class ConsistencyPolicySchema(BaseModel):
    required_level: str = "filesystem-consistent"
    allow_crash_consistent: bool = False
    app_quiesce_command: Optional[str] = Field(
        default=None,
        description="Optional Linux pre-snapshot quiesce/flush hook (e.g. PostgreSQL/MySQL quiesce) required for application-consistent snapshots",
    )


class ReplicationPolicySchema(BaseModel):
    initial_copy: bool = True
    incremental_copy: str = "optional"  # required | optional | disabled
    replication_mode: str = Field(
        default="auto",
        description="auto | cbt | hash_delta | full_recopy (PRD v1.2 Section 7.2 & Detailed Design v1.1 Section 8)",
    )
    cutover_mode: str = Field(
        default="direct",
        description="direct (1-Pass: reuse Step 8-9 verified image & promote existing VM) | two_stage (final delta sync, final image import & VM replacement)",
    )
    block_size_bytes: int = Field(default=4194304, ge=65536, le=67108864)
    cutover_required: bool = True
    rollback_policy: str = "READ_ONLY_UNTIL_VALIDATED"  # READ_ONLY_UNTIL_VALIDATED | REVERSE_SYNC | OPERATOR_ACKNOWLEDGED_DIVERGENCE
    max_downtime_minutes: int = 15
    max_downtime_seconds: Optional[int] = None


class MigrationPlanCreateRequest(BaseModel):
    name: str
    source_id: str
    target: TargetConfigSchema
    disk_policy: DiskPolicySchema = Field(default_factory=DiskPolicySchema)
    consistency_policy: ConsistencyPolicySchema = Field(default_factory=ConsistencyPolicySchema)
    replication_policy: ReplicationPolicySchema = Field(default_factory=ReplicationPolicySchema)


class MigrationPlanUpdateRequest(BaseModel):
    name: Optional[str] = None
    target: Optional[TargetConfigSchema] = None
    disk_policy: Optional[DiskPolicySchema] = None
    consistency_policy: Optional[ConsistencyPolicySchema] = None
    replication_policy: Optional[ReplicationPolicySchema] = None


# --- Target Image & VM Schemas (PRD Section 14.4) ---
class ImageRegisterRequest(BaseModel):
    job_id: str
    disk_image_id: str
    namespace: str = "default"
    display_name: Optional[str] = None


class VMCreateRequest(BaseModel):
    job_id: str
    namespace: str = "default"
    vm_name: str
    cpu_cores: int = 4
    memory_gib: int = 8
    firmware: str = "UEFI"
    disk_bus: str = "virtio"
    nic_model: str = "virtio"
    isolated_boot: bool = True

    @field_validator("nic_model")
    @classmethod
    def validate_vm_nic_model(cls, v: str) -> str:
        return _normalize_and_validate_nic_model(v)


# --- Cutover & Rollback Schemas (PRD Section 9 & 14.5) ---
class CutoverPrepareRequest(BaseModel):
    verify_cbt_continuity: bool = True
    estimated_downtime_minutes: int = 5
    notes: str = ""


class CutoverApproveRequest(BaseModel):
    approval_note: str = "Approved by Cutover Approver after maintenance window confirmation"
    acknowledge_write_freeze: bool = True
    recovery_owner: str = "ops-oncall"
    estimated_downtime_seconds: int = Field(default=300, ge=10, le=86400)
    expires_in_minutes: int = Field(default=240, ge=5, le=10080)
    expected_plan_hash: Optional[str] = None


class CutoverExecuteRequest(BaseModel):
    fence_action: str = "SHUTDOWN_OR_ISOLATE_NIC"  # SHUTDOWN_OR_ISOLATE_NIC | POWER_OFF | UNKNOWN
    switch_dns_and_vip: bool = True
    source_fencing_verified: bool = True


class RollbackPrepareRequest(BaseModel):
    reason: str = "Application validation failure on target VM"


class RollbackExecuteRequest(BaseModel):
    rollback_mode: str = "READ_ONLY_UNTIL_VALIDATED"  # READ_ONLY_UNTIL_VALIDATED | REVERSE_SYNC | OPERATOR_ACKNOWLEDGED_DIVERGENCE
    acknowledge_data_divergence_risk: bool = False
    divergence_analysis_note: str = ""


# --- Settings Update ---
class RuntimeSettingsUpdateRequest(BaseModel):
    execution_mode: Optional[str] = None
    dns_servers: Optional[List[str]] = None
    harvester_api_url: Optional[str] = None
    harvester_namespace: Optional[str] = None
    harvester_api_token: Optional[str] = None
    harvester_verify_ssl: Optional[bool] = None
    harvester_ca_cert_path: Optional[str] = None
    harvester_image_poll_timeout_seconds: Optional[int] = None
    staging_base_url: Optional[str] = None
    staging_download_ttl_seconds: Optional[int] = None
    qemu_convert_timeout_seconds: Optional[int] = None
    linux_snapshot_cow_size_gib: Optional[int] = None
    linux_copy_chunk_bytes: Optional[int] = None
    hash_delta_block_size: Optional[int] = None
    control_plane_base_url: Optional[str] = None
    agent_grpc_default_port: Optional[int] = None
    agent_mtls_enabled: Optional[bool] = None
    agent_strict_script_allowlist: Optional[bool] = None
    agent_heartbeat_timeout_seconds: Optional[int] = None
    worker_lease_ttl_seconds: Optional[int] = None
    rust_engine_enabled: Optional[bool] = None
    rust_engine_endpoint: Optional[str] = None
    max_retries: Optional[int] = None
    retry_backoff_seconds: Optional[List[int]] = None
    default_storage_class: Optional[str] = None
    cutover_enforce_sod: Optional[bool] = None
    cutover_approval_ttl_minutes: Optional[int] = None
    access_token_expire_minutes: Optional[int] = None
    qcow2_compression_enabled: Optional[bool] = None
    staging_auto_cleanup_intermediates: Optional[bool] = None
    harvester_image_import_mode: Optional[str] = None
    max_backup_image_gib: Optional[int] = None
    max_vm_volume_gib: Optional[int] = None
    disk_auto_shrink_enabled: Optional[bool] = None
    disk_auto_shrink_threshold_gib: Optional[int] = None
    disk_auto_shrink_headroom_pct: Optional[int] = None
    disk_auto_shrink_drop_trailing_recovery: Optional[bool] = None
    disk_auto_shrink_failure_policy: Optional[str] = None
    windows_disk2vhd_path: Optional[str] = None
    windows_disk2vhd_local_cache_path: Optional[str] = None
    windows_disk2vhd_download_url: Optional[str] = None
    windows_disk2vhd_auto_install: Optional[bool] = None
    windows_cleanup_remote_temp_vhdx: Optional[bool] = None
    windows_temp_capture_dir: Optional[str] = None
    disk2vhd_poll_interval_seconds: Optional[int] = None
    disk2vhd_startup_grace_seconds: Optional[int] = None
    disk2vhd_stall_warning_seconds: Optional[int] = None
    disk2vhd_stall_timeout_seconds: Optional[int] = None
    disk2vhd_final_recheck_seconds: Optional[int] = None
    disk2vhd_preserve_partial_on_failure: Optional[bool] = None
    windows_virtio_container_disk_image: Optional[str] = None
    windows_staging_smb_share: Optional[str] = None
    windows_staging_smb_local_path: Optional[str] = None
    windows_staging_smb_username: Optional[str] = None
    windows_staging_smb_password: Optional[str] = None
    clear_windows_smb_password: Optional[bool] = False
    windows_powershell_policy_mode: Optional[str] = None
    windows_powershell_poc_bypass_approved: Optional[bool] = None


class InfinitystackEndpointCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    api_url: str = Field(..., min_length=1, max_length=512)
    namespace: str = Field(default="default", min_length=1, max_length=128)
    api_token: str = Field(default="")
    verify_ssl: bool = True
    ca_cert_path: str = Field(default="", max_length=512)
    is_default: bool = False
    description: str = Field(default="", max_length=500)


class InfinitystackEndpointUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    api_url: Optional[str] = Field(default=None, min_length=1, max_length=512)
    namespace: Optional[str] = Field(default=None, min_length=1, max_length=128)
    api_token: Optional[str] = None
    clear_api_token: bool = False
    verify_ssl: Optional[bool] = None
    ca_cert_path: Optional[str] = Field(default=None, max_length=512)
    is_default: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=500)


# --- Phase 2 Source Agent & Multi-Backend CBT Schemas ---
class AgentTokenCreateRequest(BaseModel):
    source_id: str
    preferred_cbt_backend: str = Field(
        default="auto",
        description="auto | dm-era | lvm_thin_delta | blksnap | windows_cbt_filter | vss_block_hash_diff",
    )
    communication_mode: str = Field(default="POLL", description="POLL | HYBRID | PUSH")
    ttl_minutes: int = Field(default=60, ge=5, le=1440)
    control_plane_url: Optional[str] = None


class AgentRegisterRequest(BaseModel):
    enrollment_token: str
    source_id: Optional[str] = None
    agent_name: str = ""
    hostname: str = ""
    os_type: str = "Linux"
    architecture: str = "amd64"
    agent_version: str = "2.0.0-go-grpc"
    communication_mode: str = Field(default="POLL", description="POLL | HYBRID | PUSH")
    poll_interval_seconds: int = Field(default=2, ge=1, le=300)
    grpc_endpoint: str = ""
    grpc_port: int = 50052
    tls_enabled: bool = False
    mtls_fingerprint: str = ""
    cbt_capable: bool = False
    cbt_backend: str = "none"
    cbt_status: str = "UNSUPPORTED"
    cbt_mechanism_label: str = "None"
    cbt_available_backends: List[Dict[str, Any]] = Field(default_factory=list)
    tracked_disks: List[Dict[str, Any]] = Field(default_factory=list)


class AgentHeartbeatRequest(BaseModel):
    agent_version: Optional[str] = None
    status: str = "ONLINE"
    cbt_capable: Optional[bool] = None
    cbt_backend: Optional[str] = None
    cbt_status: Optional[str] = None
    cbt_available_backends: Optional[List[Dict[str, Any]]] = None
    tracked_disks: Optional[List[Dict[str, Any]]] = None
    cpu_percent: float = 0.0
    memory_used_bytes: int = 0


class AgentPollRequest(BaseModel):
    max_commands: int = Field(default=1, ge=1, le=10)
    agent_version: Optional[str] = None
    status: str = "ONLINE"
    cbt_capable: Optional[bool] = None
    cbt_backend: Optional[str] = None
    cbt_status: Optional[str] = None
    cbt_available_backends: Optional[List[Dict[str, Any]]] = None
    tracked_disks: Optional[List[Dict[str, Any]]] = None
    cpu_percent: float = 0.0
    memory_used_bytes: int = 0


class AgentExecutionReportRequest(BaseModel):
    status: str = Field(..., description="SUCCEEDED | FAILED | TIMEOUT")
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    result_payload: Dict[str, Any] = Field(default_factory=dict)


class AgentProbeCBTRequest(BaseModel):
    preferred_backend: str = Field(
        default="auto",
        description="auto | dm-era | lvm_thin_delta | blksnap | windows_cbt_filter | vss_block_hash_diff",
    )
    dispatch_mode: Optional[str] = Field(default=None, description="POLL | PUSH (defaults to agent.communication_mode)")
    wait_seconds: int = Field(default=6, ge=0, le=30)


class AgentRemoteDeployRequest(BaseModel):
    source_id: str
    preferred_cbt_backend: str = "auto"
    communication_mode: str = Field(default="POLL", description="POLL | HYBRID | PUSH")
    grpc_port: int = 50052
    control_plane_url: Optional[str] = None
    tls_enabled: bool = False


class AgentExecuteScriptRequest(BaseModel):
    script_key: Optional[str] = Field(
        default=None,
        description="Optional AutomationScript script_key to load and execute",
    )
    script_name: Optional[str] = None
    interpreter: Optional[str] = Field(default=None, description="bash | sh | powershell")
    content: Optional[str] = Field(
        default=None,
        description="Optional inline/edited script body; overrides AutomationScript content when provided",
    )
    variables: Dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=60, ge=1, le=300)
    save_to_registry: bool = Field(
        default=False,
        description="If true and script_key is provided, persist edited content back to AutomationScript registry",
    )
    dispatch_mode: Optional[str] = Field(default=None, description="POLL | PUSH (defaults to agent.communication_mode)")
    wait_seconds: int = Field(default=6, ge=0, le=30)


class AgentControlRequest(BaseModel):
    action: str = Field(..., description="update_config | reload | restart | self_upgrade")
    preferred_cbt_backend: Optional[str] = None
    heartbeat_interval_seconds: Optional[int] = Field(default=None, ge=2, le=300)
    log_level: Optional[str] = Field(default=None, description="DEBUG | INFO | WARN | ERROR")
    control_plane_url: Optional[str] = None
    dispatch_mode: Optional[str] = Field(default=None, description="POLL | PUSH (defaults to agent.communication_mode)")
    wait_seconds: int = Field(default=6, ge=0, le=30)


# --- Automation Scripts (Discovery / Precheck / Migration) ---
class AutomationScriptCreateRequest(BaseModel):
    script_key: str = Field(..., min_length=2, max_length=96)
    category: str = Field(..., description="DISCOVERY | PRECHECK | MIGRATION")
    os_type: str = Field(default="Linux", description="Linux | Windows | Common")
    stage: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=128)
    description: str = Field(default="", max_length=1000)
    interpreter: str = Field(default="bash", description="bash | powershell | sh")
    content: str = Field(..., min_length=1)
    enabled: bool = True


class AutomationScriptUpdateRequest(BaseModel):
    category: Optional[str] = None
    os_type: Optional[str] = None
    stage: Optional[str] = None
    name: Optional[str] = Field(default=None, min_length=2, max_length=128)
    description: Optional[str] = None
    interpreter: Optional[str] = None
    content: Optional[str] = Field(default=None, min_length=1)
    enabled: Optional[bool] = None


class ApiTokenCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=128)
    expires_in_days: int = Field(default=30, ge=1, le=365)
    roles: Optional[List[str]] = None


