from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import decrypt_secret_payload, encrypt_secret_payload
from app.models.entities import InfinitystackEndpoint, SystemSetting, utc_now_iso

# Runtime-configurable setting keys persisted in `system_settings`
PERSISTED_SETTING_KEYS = {
    "execution_mode",
    "dns_servers",
    "harvester_api_url",
    "harvester_namespace",
    "harvester_api_token",
    "harvester_verify_ssl",
    "harvester_ca_cert_path",
    "harvester_image_poll_timeout_seconds",
    "staging_base_url",
    "staging_download_ttl_seconds",
    "qemu_convert_timeout_seconds",
    "linux_snapshot_cow_size_gib",
    "linux_copy_chunk_bytes",
    "hash_delta_block_size",
    "control_plane_base_url",
    "agent_grpc_default_port",
    "agent_mtls_enabled",
    "agent_strict_script_allowlist",
    "agent_heartbeat_timeout_seconds",
    "worker_lease_ttl_seconds",
    "rust_engine_enabled",
    "rust_engine_endpoint",
    "max_retries",
    "retry_backoff_seconds",
    "default_storage_class",
    "cutover_enforce_sod",
    "cutover_approval_ttl_minutes",
    "access_token_expire_minutes",
    "qcow2_compression_enabled",
    "staging_auto_cleanup_intermediates",
    "harvester_image_import_mode",
    "max_backup_image_gib",
    "max_vm_volume_gib",
    "disk_auto_shrink_enabled",
    "disk_auto_shrink_threshold_gib",
    "disk_auto_shrink_headroom_pct",
    "disk_auto_shrink_drop_trailing_recovery",
    "disk_auto_shrink_failure_policy",
    "windows_disk2vhd_path",
    "windows_disk2vhd_local_cache_path",
    "windows_disk2vhd_download_url",
    "windows_disk2vhd_auto_install",
    "windows_cleanup_remote_temp_vhdx",
    "windows_temp_capture_dir",
    "disk2vhd_poll_interval_seconds",
    "disk2vhd_startup_grace_seconds",
    "disk2vhd_stall_warning_seconds",
    "disk2vhd_stall_timeout_seconds",
    "disk2vhd_final_recheck_seconds",
    "disk2vhd_preserve_partial_on_failure",
    "windows_virtio_container_disk_image",
    "windows_staging_smb_share",
    "windows_staging_smb_local_path",
    "windows_staging_smb_username",
    "windows_staging_smb_password",
    "windows_powershell_policy_mode",
    "windows_powershell_poc_bypass_approved",
}

SECRET_SETTING_KEYS = {
    "harvester_api_token",
    "windows_staging_smb_password",
}

LEGACY_HARVESTER_KEYS = {
    "harvester_api_url",
    "harvester_namespace",
    "harvester_api_token",
    "harvester_verify_ssl",
}

DEFAULT_INFINITYSTACK_ENDPOINT_ID = "infinitystack-local"
DEFAULT_INFINITYSTACK_ENDPOINT_NAME = "기본 Infinitystack 클러스터"

# Internal bootstrap seed markers
BOOTSTRAP_SEED_COMPLETED_KEY = "system.bootstrap_seed_completed"
AGENT_SEED_COMPLETED_KEY = "system.agent_seed_completed"

# In-memory cache of configured Infinitystack bearer tokens for exception/log masking
_CACHED_HARVESTER_TOKENS: List[str] = []


def get_all_configured_harvester_tokens() -> List[str]:
    tokens = list(_CACHED_HARVESTER_TOKENS)
    if settings.harvester_api_token and settings.harvester_api_token not in tokens:
        tokens.append(settings.harvester_api_token)
    return [t for t in tokens if t]


def decrypt_endpoint_token(ep: InfinitystackEndpoint) -> str:
    if not ep or not ep.encrypted_api_token:
        return ""
    try:
        return decrypt_secret_payload(ep.encrypted_api_token).strip()
    except Exception:
        return ""


def serialize_infinitystack_endpoint(ep: InfinitystackEndpoint) -> Dict[str, Any]:
    return {
        "id": ep.id,
        "name": ep.name,
        "api_url": ep.api_url,
        "namespace": ep.namespace or "default",
        "verify_ssl": bool(ep.verify_ssl),
        "ca_cert_path": ep.ca_cert_path or "",
        "token_configured": bool(ep.encrypted_api_token),
        "is_default": bool(ep.is_default),
        "description": ep.description or "",
        "created_by": ep.created_by or "system",
        "updated_by": ep.updated_by or "system",
        "created_at": ep.created_at or "",
        "updated_at": ep.updated_at or "",
    }


def _refresh_token_cache_from_endpoints(endpoints: List[InfinitystackEndpoint]) -> None:
    global _CACHED_HARVESTER_TOKENS
    tokens: List[str] = []
    for ep in endpoints:
        tok = decrypt_endpoint_token(ep)
        if tok and tok not in tokens:
            tokens.append(tok)
    if settings.harvester_api_token and settings.harvester_api_token not in tokens:
        tokens.append(settings.harvester_api_token)
    _CACHED_HARVESTER_TOKENS = tokens


def ensure_default_infinitystack_endpoint(
    db: Session,
    updated_by: str = "system",
) -> InfinitystackEndpoint:
    """Guarantee at least one InfinitystackEndpoint exists and exactly one is marked default."""
    endpoints = (
        db.query(InfinitystackEndpoint)
        .order_by(InfinitystackEndpoint.is_default.desc(), InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
        .all()
    )
    if not endpoints:
        now = utc_now_iso()
        ep = InfinitystackEndpoint(
            id=DEFAULT_INFINITYSTACK_ENDPOINT_ID,
            name=DEFAULT_INFINITYSTACK_ENDPOINT_NAME,
            api_url=(settings.harvester_api_url or "https://harvester.infinitystack.internal:6443").strip(),
            namespace=(settings.harvester_namespace or "default").strip() or "default",
            encrypted_api_token=(
                encrypt_secret_payload(settings.harvester_api_token.strip())
                if settings.harvester_api_token
                else ""
            ),
            verify_ssl=bool(settings.harvester_verify_ssl),
            ca_cert_path=(settings.harvester_ca_cert_path or "").strip(),
            is_default=True,
            description="플랫폼 기본 Infinitystack v1.8.2 API 엔드포인트",
            created_by=updated_by,
            updated_by=updated_by,
            created_at=now,
            updated_at=now,
        )
        db.add(ep)
        db.flush()
        _refresh_token_cache_from_endpoints([ep])
        return ep

    defaults = [ep for ep in endpoints if ep.is_default]
    if not defaults:
        endpoints[0].is_default = True
        endpoints[0].updated_at = utc_now_iso()
        db.flush()
        default_ep = endpoints[0]
    else:
        default_ep = defaults[0]
        for extra in defaults[1:]:
            extra.is_default = False
        if len(defaults) > 1:
            db.flush()
    _refresh_token_cache_from_endpoints(endpoints)
    return default_ep


def list_infinitystack_endpoints(db: Session, ensure_exists: bool = True) -> List[InfinitystackEndpoint]:
    if ensure_exists:
        ensure_default_infinitystack_endpoint(db)
    endpoints = (
        db.query(InfinitystackEndpoint)
        .order_by(InfinitystackEndpoint.is_default.desc(), InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
        .all()
    )
    _refresh_token_cache_from_endpoints(endpoints)
    return endpoints


def resolve_infinitystack_endpoint(
    db: Optional[Session],
    cluster_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve effective Infinitystack API connection settings by cluster_id (or default)."""
    if db is not None:
        try:
            endpoints = (
                db.query(InfinitystackEndpoint)
                .order_by(InfinitystackEndpoint.is_default.desc(), InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
                .all()
            )
            if endpoints:
                selected: Optional[InfinitystackEndpoint] = None
                cid = (cluster_id or "").strip()
                if cid:
                    for ep in endpoints:
                        if ep.id == cid:
                            selected = ep
                            break
                    if selected is None:
                        for ep in endpoints:
                            if ep.name == cid:
                                selected = ep
                                break
                if selected is None:
                    selected = next((ep for ep in endpoints if ep.is_default), endpoints[0])
                return {
                    "cluster_id": selected.id,
                    "cluster_name": selected.name,
                    "api_url": (selected.api_url or "").strip(),
                    "namespace": (selected.namespace or "default").strip() or "default",
                    "api_token": decrypt_endpoint_token(selected),
                    "verify_ssl": bool(selected.verify_ssl),
                    "ca_cert_path": (selected.ca_cert_path or "").strip(),
                }
        except Exception:
            pass

    return {
        "cluster_id": (cluster_id or DEFAULT_INFINITYSTACK_ENDPOINT_ID).strip() or DEFAULT_INFINITYSTACK_ENDPOINT_ID,
        "cluster_name": DEFAULT_INFINITYSTACK_ENDPOINT_NAME,
        "api_url": (settings.harvester_api_url or "").strip(),
        "namespace": (settings.harvester_namespace or "default").strip() or "default",
        "api_token": (settings.harvester_api_token or "").strip(),
        "verify_ssl": bool(settings.harvester_verify_ssl),
        "ca_cert_path": (settings.harvester_ca_cert_path or "").strip(),
    }


def sync_default_endpoint_to_legacy_settings(
    db: Session,
    ep: InfinitystackEndpoint,
    updated_by: str = "admin",
) -> None:
    """Keep legacy single-endpoint settings & SystemSetting rows aligned with the default endpoint."""
    token = decrypt_endpoint_token(ep)
    save_runtime_settings_to_db(
        db,
        {
            "harvester_api_url": ep.api_url,
            "harvester_namespace": ep.namespace or "default",
            "harvester_verify_ssl": bool(ep.verify_ssl),
            "harvester_api_token": token,
        },
        updated_by=updated_by,
        _sync_default_endpoint=False,
    )
    settings.harvester_ca_cert_path = ep.ca_cert_path or ""


def _sync_legacy_updates_to_default_endpoint(
    db: Session,
    updates: Dict[str, Any],
    updated_by: str = "admin",
) -> None:
    if not any(k in updates for k in LEGACY_HARVESTER_KEYS):
        return
    ep = ensure_default_infinitystack_endpoint(db, updated_by=updated_by)
    if "harvester_api_url" in updates and updates["harvester_api_url"] is not None:
        ep.api_url = str(updates["harvester_api_url"]).strip()
    if "harvester_namespace" in updates and updates["harvester_namespace"] is not None:
        ep.namespace = str(updates["harvester_namespace"]).strip() or "default"
    if "harvester_verify_ssl" in updates and updates["harvester_verify_ssl"] is not None:
        ep.verify_ssl = bool(updates["harvester_verify_ssl"])
    if "harvester_api_token" in updates and updates["harvester_api_token"] is not None:
        tok = str(updates["harvester_api_token"])
        ep.encrypted_api_token = encrypt_secret_payload(tok) if tok else ""
    ep.updated_by = updated_by
    ep.updated_at = utc_now_iso()
    db.flush()


def _apply_setting_value(key: str, value: Any) -> None:
    """Safely apply a persisted setting value onto the global `settings` object."""
    if key not in PERSISTED_SETTING_KEYS or value is None:
        return
    if key == "execution_mode":
        if value in ("simulation", "production"):
            settings.execution_mode = str(value)
    elif key == "dns_servers":
        if isinstance(value, list):
            cleaned = [str(d).strip() for d in value if str(d).strip()]
            if cleaned:
                settings.dns_servers = cleaned
    elif key == "retry_backoff_seconds":
        if isinstance(value, list):
            parsed = [max(1, int(x)) for x in value if str(x).strip().isdigit()]
            if parsed:
                settings.retry_backoff_seconds = parsed
    elif key == "disk_auto_shrink_failure_policy":
        val = str(value).strip().lower()
        if val in ("fail_fast", "fallback_original"):
            settings.disk_auto_shrink_failure_policy = val
    elif key == "harvester_image_import_mode":
        val = str(value).strip().lower()
        if val in ("auto", "download", "upload"):
            settings.harvester_image_import_mode = val
    elif key == "windows_powershell_policy_mode":
        val = str(value).strip().lower()
        if val in ("strict", "poc_bypass"):
            settings.windows_powershell_policy_mode = val
    elif key in (
        "agent_heartbeat_timeout_seconds",
        "agent_grpc_default_port",
        "max_retries",
        "max_backup_image_gib",
        "max_vm_volume_gib",
        "disk_auto_shrink_threshold_gib",
        "disk_auto_shrink_headroom_pct",
        "staging_download_ttl_seconds",
        "qemu_convert_timeout_seconds",
        "linux_snapshot_cow_size_gib",
        "linux_copy_chunk_bytes",
        "hash_delta_block_size",
        "worker_lease_ttl_seconds",
        "harvester_image_poll_timeout_seconds",
        "cutover_approval_ttl_minutes",
        "access_token_expire_minutes",
        "disk2vhd_poll_interval_seconds",
        "disk2vhd_startup_grace_seconds",
        "disk2vhd_stall_warning_seconds",
        "disk2vhd_stall_timeout_seconds",
        "disk2vhd_final_recheck_seconds",
    ):
        bounds = {
            "agent_heartbeat_timeout_seconds": (15, 3600),
            "agent_grpc_default_port": (1024, 65535),
            "max_retries": (0, 20),
            "max_backup_image_gib": (20, 4096),
            "max_vm_volume_gib": (20, 16384),
            "disk_auto_shrink_threshold_gib": (20, 4096),
            "disk_auto_shrink_headroom_pct": (10, 100),
            "staging_download_ttl_seconds": (300, 86400),
            "qemu_convert_timeout_seconds": (300, 86400),
            "linux_snapshot_cow_size_gib": (1, 1024),
            "linux_copy_chunk_bytes": (65536, 67108864),
            "hash_delta_block_size": (65536, 67108864),
            "worker_lease_ttl_seconds": (30, 3600),
            "harvester_image_poll_timeout_seconds": (300, 86400),
            "cutover_approval_ttl_minutes": (10, 10080),
            "access_token_expire_minutes": (15, 10080),
            "disk2vhd_poll_interval_seconds": (5, 120),
            "disk2vhd_startup_grace_seconds": (30, 1800),
            "disk2vhd_stall_warning_seconds": (60, 7200),
            "disk2vhd_stall_timeout_seconds": (300, 28800),
            "disk2vhd_final_recheck_seconds": (15, 600),
        }
        lo, hi = bounds[key]
        setattr(settings, key, max(lo, min(hi, int(value))))
    elif key in (
        "harvester_verify_ssl",
        "agent_mtls_enabled",
        "agent_strict_script_allowlist",
        "rust_engine_enabled",
        "cutover_enforce_sod",
        "qcow2_compression_enabled",
        "staging_auto_cleanup_intermediates",
        "disk_auto_shrink_enabled",
        "disk_auto_shrink_drop_trailing_recovery",
        "windows_disk2vhd_auto_install",
        "windows_cleanup_remote_temp_vhdx",
        "windows_powershell_poc_bypass_approved",
        "disk2vhd_preserve_partial_on_failure",
    ):
        if isinstance(value, str):
            setattr(settings, key, value.strip().lower() in ("true", "1", "yes", "on"))
        else:
            setattr(settings, key, bool(value))
    else:
        setattr(settings, key, str(value))


def load_runtime_settings_from_db(db: Session) -> Dict[str, Any]:
    """Load all persisted runtime settings from DB and apply them to `settings`."""
    applied: Dict[str, Any] = {}
    rows = (
        db.query(SystemSetting)
        .filter(SystemSetting.key.in_(PERSISTED_SETTING_KEYS))
        .all()
    )
    for row in rows:
        if row.is_secret or row.key in SECRET_SETTING_KEYS:
            if row.encrypted_value:
                try:
                    val: Any = decrypt_secret_payload(row.encrypted_value)
                except Exception:
                    continue
            else:
                val = ""
            _apply_setting_value(row.key, val)
            applied[row.key] = "***MASKED***" if val else ""
        else:
            val = row.value_json
            _apply_setting_value(row.key, val)
            applied[row.key] = val

    # Sync default InfinitystackEndpoint (if present) and refresh secret token cache
    try:
        endpoints = (
            db.query(InfinitystackEndpoint)
            .order_by(InfinitystackEndpoint.is_default.desc(), InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
            .all()
        )
        if endpoints:
            default_ep = next((ep for ep in endpoints if ep.is_default), endpoints[0])
            settings.harvester_api_url = (default_ep.api_url or "").strip()
            settings.harvester_namespace = (default_ep.namespace or "default").strip() or "default"
            settings.harvester_verify_ssl = bool(default_ep.verify_ssl)
            settings.harvester_ca_cert_path = (default_ep.ca_cert_path or "").strip()
            settings.harvester_api_token = decrypt_endpoint_token(default_ep)
            _refresh_token_cache_from_endpoints(endpoints)
        else:
            _refresh_token_cache_from_endpoints([])
    except Exception:
        pass

    return applied


def save_runtime_settings_to_db(
    db: Session,
    updates: Dict[str, Any],
    updated_by: str = "admin",
    _sync_default_endpoint: bool = True,
) -> Dict[str, Any]:
    """
    Persist updated runtime settings into `system_settings` and update in-memory `settings`.
    Secrets (e.g., `harvester_api_token`) are encrypted via AES-256-GCM before storage.
    Caller is responsible for committing the DB transaction.
    """
    now = utc_now_iso()
    saved: Dict[str, Any] = {}
    for key, raw_val in updates.items():
        if key not in PERSISTED_SETTING_KEYS or raw_val is None:
            continue

        _apply_setting_value(key, raw_val)
        effective_val = getattr(settings, key)

        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        is_secret = key in SECRET_SETTING_KEYS
        if row is None:
            row = SystemSetting(key=key)
            db.add(row)

        row.is_secret = is_secret
        if is_secret:
            row.value_json = None
            row.encrypted_value = (
                encrypt_secret_payload(str(effective_val))
                if str(effective_val)
                else ""
            )
            saved[key] = "***MASKED***" if effective_val else ""
        else:
            row.value_json = effective_val
            row.encrypted_value = ""
            saved[key] = effective_val
        row.updated_by = updated_by
        row.updated_at = now

    if _sync_default_endpoint:
        _sync_legacy_updates_to_default_endpoint(db, updates, updated_by=updated_by)

    try:
        endpoints = db.query(InfinitystackEndpoint).all()
        _refresh_token_cache_from_endpoints(endpoints)
    except Exception:
        pass

    return saved


def sync_runtime_settings_from_db(db: Optional[Session] = None) -> Dict[str, Any]:
    """Safe helper for API startup and Celery workers to refresh `settings` from DB."""
    own_session = db is None
    session = db
    try:
        if own_session:
            session = SessionLocal()
        return load_runtime_settings_from_db(session)
    except Exception:
        return {}
    finally:
        if own_session and session is not None:
            session.close()


def get_system_marker(db: Session, key: str) -> Optional[Any]:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row is None:
        return None
    return row.value_json


def set_system_marker(
    db: Session,
    key: str,
    value: Any,
    updated_by: str = "system",
) -> None:
    now = utc_now_iso()
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if row is None:
        row = SystemSetting(key=key)
        db.add(row)
    row.is_secret = False
    row.value_json = value
    row.encrypted_value = ""
    row.updated_by = updated_by
    row.updated_at = now
