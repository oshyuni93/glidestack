import os
from pathlib import Path
from typing import List
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_SQLITE_PATH = BASE_DIR / "p2v_platform.db"
DEFAULT_STAGING_DIR = BASE_DIR / "staging_storage"


class Settings(BaseModel):
    app_name: str = "Infinitystack Migration Platform (P2V) — PRD v1.2"
    version: str = "1.2.0"
    api_prefix: str = "/api/v1"
    database_url: str = os.getenv(
        "DATABASE_URL", f"sqlite:///{DEFAULT_SQLITE_PATH}"
    )
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    use_celery_broker: bool = os.getenv("USE_CELERY_BROKER", "false").lower() == "true"

    # simulation | production
    execution_mode: str = os.getenv("EXECUTION_MODE", "simulation")

    # DNS configuration (MVP default: 8.8.8.8; configurable via DNS_SERVERS or /api/v1/settings)
    dns_servers: List[str] = [
        s.strip()
        for s in os.getenv("DNS_SERVERS", "8.8.8.8,8.8.4.4").split(",")
        if s.strip()
    ]

    # Staging storage & URL import settings (Section 11.2)
    staging_storage_path: str = os.getenv(
        "STAGING_STORAGE_PATH", str(DEFAULT_STAGING_DIR)
    )
    staging_base_url: str = os.getenv(
        "STAGING_BASE_URL", "http://localhost:8000/staging-images"
    )
    staging_download_secret: str = os.getenv(
        "STAGING_DOWNLOAD_SECRET", "p2v-staging-download-hmac-secret-v1"
    )
    staging_download_ttl_seconds: int = int(os.getenv("STAGING_DOWNLOAD_TTL_SECONDS", "14400"))

    # Agentless Phase 1 MVP capture & conversion settings
    qemu_convert_timeout_seconds: int = int(os.getenv("QEMU_CONVERT_TIMEOUT_SECONDS", "3600"))
    linux_snapshot_cow_size_gib: int = int(os.getenv("LINUX_SNAPSHOT_COW_SIZE_GIB", "16"))
    linux_copy_chunk_bytes: int = int(os.getenv("LINUX_COPY_CHUNK_BYTES", str(4 * 1024 * 1024)))
    windows_disk2vhd_path: str = os.getenv("WINDOWS_DISK2VHD_PATH", r"C:\Tools\disk2vhd64.exe")
    windows_disk2vhd_local_cache_path: str = os.getenv(
        "WINDOWS_DISK2VHD_LOCAL_CACHE_PATH", "/var/lib/p2v/tools/disk2vhd64.exe"
    )
    windows_disk2vhd_download_url: str = os.getenv(
        "WINDOWS_DISK2VHD_DOWNLOAD_URL", "https://download.sysinternals.com/files/Disk2vhd.zip"
    )
    windows_disk2vhd_auto_install: bool = (
        os.getenv("WINDOWS_DISK2VHD_AUTO_INSTALL", "true").lower() == "true"
    )
    windows_cleanup_remote_temp_vhdx: bool = (
        os.getenv("WINDOWS_CLEANUP_REMOTE_TEMP_VHDX", "true").lower() == "true"
    )
    windows_temp_capture_dir: str = os.getenv("WINDOWS_TEMP_CAPTURE_DIR", r"C:\P2VTemp")
    # REP-003 / REP-006: Configurable Disk2vhd Multi-Metric Stall Detection & Partial VHDX lifecycle
    disk2vhd_poll_interval_seconds: int = int(os.getenv("DISK2VHD_POLL_INTERVAL_SECONDS", "15"))
    disk2vhd_startup_grace_seconds: int = int(os.getenv("DISK2VHD_STARTUP_GRACE_SECONDS", "300"))
    disk2vhd_stall_warning_seconds: int = int(os.getenv("DISK2VHD_STALL_WARNING_SECONDS", "900"))
    disk2vhd_stall_timeout_seconds: int = int(os.getenv("DISK2VHD_STALL_TIMEOUT_SECONDS", "3600"))
    disk2vhd_final_recheck_seconds: int = int(os.getenv("DISK2VHD_FINAL_RECHECK_SECONDS", "120"))
    disk2vhd_preserve_partial_on_failure: bool = (
        os.getenv("DISK2VHD_PRESERVE_PARTIAL_ON_FAILURE", "false").lower() == "true"
    )
    windows_staging_smb_share: str = os.getenv("WINDOWS_STAGING_SMB_SHARE", "")
    windows_staging_smb_local_path: str = os.getenv("WINDOWS_STAGING_SMB_LOCAL_PATH", "")
    windows_staging_smb_username: str = os.getenv("WINDOWS_STAGING_SMB_USERNAME", "")
    windows_staging_smb_password: str = os.getenv("WINDOWS_STAGING_SMB_PASSWORD", "")
    # Windows PowerShell Execution Policy compliance (strict by default; poc_bypass requires explicit approval)
    windows_powershell_policy_mode: str = os.getenv(
        "WINDOWS_POWERSHELL_POLICY_MODE", "strict"
    )  # strict (honor org policy / signed scripts) | poc_bypass (process-scoped Bypass only when explicitly approved)
    windows_powershell_poc_bypass_approved: bool = (
        os.getenv("WINDOWS_POWERSHELL_POC_BYPASS_APPROVED", "false").lower() == "true"
    )

    # Staging space optimization policies (QCOW2 compression & intermediate artifact cleanup)
    qcow2_compression_enabled: bool = (
        os.getenv("QCOW2_COMPRESSION_ENABLED", "true").lower() == "true"
    )
    staging_auto_cleanup_intermediates: bool = (
        os.getenv("STAGING_AUTO_CLEANUP_INTERMEDIATES", "true").lower() == "true"
    )
    harvester_image_import_mode: str = os.getenv(
        "HARVESTER_IMAGE_IMPORT_MODE", "auto"
    )  # auto (prefer URL download when reachable) | download | upload
    max_backup_image_gib: int = int(os.getenv("MAX_BACKUP_IMAGE_GIB", "300"))
    max_vm_volume_gib: int = int(os.getenv("MAX_VM_VOLUME_GIB", "500"))
    # Staging-side offline disk shrink policy (for >=300 GiB disks -> used * 1.30)
    disk_auto_shrink_enabled: bool = (
        os.getenv("DISK_AUTO_SHRINK_ENABLED", "true").lower() == "true"
    )
    disk_auto_shrink_threshold_gib: int = int(os.getenv("DISK_AUTO_SHRINK_THRESHOLD_GIB", "300"))
    disk_auto_shrink_headroom_pct: int = int(os.getenv("DISK_AUTO_SHRINK_HEADROOM_PCT", "30"))
    disk_auto_shrink_drop_trailing_recovery: bool = (
        os.getenv("DISK_AUTO_SHRINK_DROP_TRAILING_RECOVERY", "true").lower() == "true"
    )
    disk_auto_shrink_failure_policy: str = os.getenv(
        "DISK_AUTO_SHRINK_FAILURE_POLICY", "fail_fast"
    ).strip().lower()  # fail_fast | fallback_original

    # Worker identity & lease settings
    worker_id: str = os.getenv("WORKER_ID", f"p2v-worker-{os.getpid()}")
    worker_lease_ttl_seconds: int = int(os.getenv("WORKER_LEASE_TTL_SECONDS", "120"))

    # Infinitystack v1.8.2 settings (Section 11)
    harvester_api_url: str = os.getenv(
        "HARVESTER_API_URL", "https://harvester.infinitystack.internal:6443"
    )
    harvester_namespace: str = os.getenv("HARVESTER_NAMESPACE", "default")
    harvester_verify_ssl: bool = os.getenv("HARVESTER_VERIFY_SSL", "true").lower() == "true"
    harvester_ca_cert_path: str = os.getenv("HARVESTER_CA_CERT_PATH", "")
    harvester_api_token: str = os.getenv("HARVESTER_API_TOKEN", "")
    harvester_token_secret_ref: str = os.getenv(
        "HARVESTER_TOKEN_SECRET_REF", "secret://harvester/v1.8.2/service-account-token"
    )
    harvester_image_poll_timeout_seconds: int = int(
        os.getenv("HARVESTER_IMAGE_POLL_TIMEOUT_SECONDS", "7200")
    )
    # Default VirtIO driver containerDisk image for Windows VMs (overridable per Migration Plan or via env; empty disables CD-ROM)
    windows_virtio_container_disk_image: str = os.getenv(
        "WINDOWS_VIRTIO_CONTAINER_DISK_IMAGE", "registry.suse.com/suse/vmdp/vmdp:2.5.5"
    )

    # Phase 2 Native Go Agent + Multi-Backend CBT + gRPC settings
    agent_binaries_dir: str = os.getenv(
        "AGENT_BINARIES_DIR", str(BASE_DIR / "agent_binaries")
    )
    control_plane_base_url: str = os.getenv(
        "CONTROL_PLANE_BASE_URL", "http://localhost:8000"
    )
    agent_grpc_default_port: int = int(os.getenv("AGENT_GRPC_DEFAULT_PORT", "50052"))
    agent_heartbeat_timeout_seconds: int = int(
        os.getenv("AGENT_HEARTBEAT_TIMEOUT_SECONDS", "90")
    )
    agent_mtls_enabled: bool = os.getenv("AGENT_MTLS_ENABLED", "false").lower() == "true"
    agent_strict_script_allowlist: bool = (
        os.getenv("AGENT_STRICT_SCRIPT_ALLOWLIST", "false").lower() == "true"
    )

    # Optional Rust Replication Engine (Section 5.3)
    rust_engine_enabled: bool = os.getenv("RUST_ENGINE_ENABLED", "false").lower() == "true"
    rust_engine_endpoint: str = os.getenv("RUST_ENGINE_ENDPOINT", "localhost:50051")
    rust_engine_mtls_enabled: bool = True

    # Retry & Backoff policy (Section 12.3)
    max_retries: int = int(os.getenv("MAX_RETRIES", "4"))
    retry_backoff_seconds: List[int] = [5, 15, 45, 120]

    # PRD v1.2 / Detailed Design v1.1 policies
    default_storage_class: str = os.getenv("DEFAULT_STORAGE_CLASS", "harvester-longhorn")
    hash_delta_block_size: int = int(os.getenv("HASH_DELTA_BLOCK_SIZE", str(4 * 1024 * 1024)))
    cutover_enforce_sod: bool = os.getenv("CUTOVER_ENFORCE_SOD", "false").lower() == "true"
    cutover_approval_ttl_minutes: int = int(os.getenv("CUTOVER_APPROVAL_TTL_MINUTES", "240"))

    # Security & JWT
    jwt_secret_key: str = os.getenv(
        "JWT_SECRET_KEY", "p2v-infinitystack-control-plane-jwt-secret-key-2026"
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480
    credential_encryption_key: str = os.getenv(
        "CREDENTIAL_ENCRYPTION_KEY", "p2v-credential-master-encryption-key-v1"
    )


settings = Settings()
os.makedirs(settings.staging_storage_path, exist_ok=True)

