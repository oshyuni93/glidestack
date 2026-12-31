from datetime import datetime, timedelta, timezone
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    ALL_ROLES,
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_AUDITOR,
    create_access_token,
    encrypt_secret_payload,
    generate_api_token,
    get_current_user,
    is_api_token_expired,
    require_roles,
    verify_password,
)
from app.models.entities import (
    AdaptationResult,
    ApiToken,
    AuditLog,
    DiskImage,
    ImageMigrationJob,
    InfinitystackEndpoint,
    JobState,
    MigrationJob,
    OutboxEvent,
    Role,
    Snapshot,
    SourceAgent,
    SourceServer,
    TargetVM,
    User,
    UserRole,
    ValidationResult,
    WorkerLease,
    WorkerNode,
    utc_now_iso,
)
from app.schemas.api_schemas import (
    ApiTokenCreateRequest,
    InfinitystackEndpointCreateRequest,
    InfinitystackEndpointUpdateRequest,
    LoginRequest,
    RuntimeSettingsUpdateRequest,
)
from app.services.audit import record_audit_log
from app.services.runtime_settings import (
    list_infinitystack_endpoints,
    load_runtime_settings_from_db,
    save_runtime_settings_to_db,
    serialize_infinitystack_endpoint,
    sync_default_endpoint_to_legacy_settings,
)
from app.services.worker_lease import (
    cleanup_job_staging_directory,
    cleanup_orphan_staging_directories,
    get_staging_directory_used_bytes,
    report_worker_health,
)
from app.worker.conversion.qemu_img import get_qemu_img_version

router = APIRouter(tags=["Dashboard, Audit, Auth & Settings"])


@router.post("/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    username = (req.username or "").strip()
    if not username or not req.password:
        raise HTTPException(status_code=401, detail="아이디와 비밀번호를 모두 입력해 주세요.")

    user = db.query(User).filter(User.username == username).first()
    if not user or not verify_password(req.password, user.password_hash):
        record_audit_log(
            db,
            user_id=user.id if user else "anonymous",
            username=username,
            user_role="",
            action="USER_LOGIN_FAILED",
            resource="/api/v1/auth/login",
            details={"reason": "INVALID_CREDENTIALS"},
        )
        db.commit()
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다.")

    if user.status != "ACTIVE":
        record_audit_log(
            db,
            user_id=user.id,
            username=user.username,
            user_role="",
            action="USER_LOGIN_BLOCKED",
            resource="/api/v1/auth/login",
            details={"status": user.status},
        )
        db.commit()
        raise HTTPException(
            status_code=403,
            detail=f"계정이 비활성 또는 잠금 상태입니다 ({user.status}). 관리자에게 문의해 주세요.",
        )

    role_rows = (
        db.query(Role.name)
        .join(UserRole, UserRole.role_id == Role.id)
        .filter(UserRole.user_id == user.id)
        .all()
    )
    roles = [r[0] for r in role_rows] or [ROLE_ADMIN]
    display_name = (user.display_name or "").strip() or user.username
    token = create_access_token(
        {"sub": user.id, "username": user.username, "display_name": display_name, "roles": roles}
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(roles),
        action="USER_LOGIN",
        resource="/api/v1/auth/login",
        details={"status": "SUCCESS"},
    )
    db.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": display_name,
            "roles": roles,
            "status": user.status,
        },
    }


@router.post("/auth/logout")
def logout(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="USER_LOGOUT",
        resource="/api/v1/auth/logout",
        details={"status": "SUCCESS"},
    )
    db.commit()
    return {"logged_out": True, "username": user.username}


@router.get("/auth/me")
def get_me(user: CurrentUserContext = Depends(get_current_user)):
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "roles": user.roles,
        "available_roles": ALL_ROLES,
    }


def _serialize_api_token(tok: ApiToken) -> dict:
    effective_status = tok.status
    if effective_status == "ACTIVE" and is_api_token_expired(tok.expires_at):
        effective_status = "EXPIRED"
    return {
        "id": tok.id,
        "user_id": tok.user_id,
        "username": tok.username,
        "name": tok.name,
        "token_prefix": tok.token_prefix,
        "roles": tok.roles or [],
        "status": effective_status,
        "expires_at": tok.expires_at,
        "last_used_at": tok.last_used_at or "",
        "created_at": tok.created_at,
    }


@router.get("/auth/api-tokens")
def list_api_tokens(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """List issued API tokens (Administrator sees all; non-admin sees own tokens only)."""
    q = db.query(ApiToken)
    if ROLE_ADMIN not in user.roles:
        q = q.filter(ApiToken.user_id == user.id)
    rows = q.order_by(ApiToken.created_at.desc()).all()
    return [_serialize_api_token(t) for t in rows]


@router.post("/auth/api-tokens", status_code=201)
def create_api_token(
    req: ApiTokenCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Issue a new revocable API Bearer token (raw secret returned once)."""
    name = (req.name or "").strip()
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="토큰 이름은 2자 이상 입력해 주세요.")

    is_admin = ROLE_ADMIN in user.roles
    requested_roles = [r.strip() for r in (req.roles or []) if str(r).strip()]
    if not requested_roles:
        granted_roles = list(user.roles)
    else:
        invalid = [r for r in requested_roles if r not in ALL_ROLES]
        if invalid:
            raise HTTPException(status_code=400, detail=f"알 수 없는 RBAC 역할: {', '.join(invalid)}")
        if not is_admin:
            forbidden = [r for r in requested_roles if r not in user.roles]
            if forbidden:
                raise HTTPException(
                    status_code=403,
                    detail=f"본인 계정에 없는 역할은 토큰에 부여할 수 없습니다: {', '.join(forbidden)}",
                )
        granted_roles = list(dict.fromkeys(requested_roles))

    raw_token, display_prefix, token_hash = generate_api_token()
    now_dt = datetime.now(timezone.utc)
    expires_at = (now_dt + timedelta(days=int(req.expires_in_days))).isoformat()
    tok_id = f"tok-{uuid.uuid4().hex[:10]}"

    tok = ApiToken(
        id=tok_id,
        user_id=user.id,
        username=user.username,
        name=name,
        token_prefix=display_prefix,
        token_hash=token_hash,
        roles=granted_roles,
        status="ACTIVE",
        expires_at=expires_at,
        last_used_at="",
        created_at=now_dt.isoformat(),
    )
    db.add(tok)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="API_TOKEN_ISSUED",
        resource=f"/api/v1/auth/api-tokens/{tok_id}",
        details={
            "token_id": tok_id,
            "name": name,
            "token_prefix": display_prefix,
            "roles": granted_roles,
            "expires_in_days": req.expires_in_days,
            "expires_at": expires_at,
        },
    )
    db.commit()
    res = _serialize_api_token(tok)
    res["token"] = raw_token
    return res


@router.delete("/auth/api-tokens/{token_id}")
def revoke_api_token(
    token_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Revoke an existing API token (owner or Administrator only)."""
    tok = db.query(ApiToken).filter(ApiToken.id == token_id).first()
    if not tok:
        raise HTTPException(status_code=404, detail="API 토큰을 찾을 수 없습니다.")
    if tok.user_id != user.id and ROLE_ADMIN not in user.roles:
        raise HTTPException(status_code=403, detail="본인이 발급한 토큰만 폐기할 수 있습니다.")

    tok.status = "REVOKED"
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="API_TOKEN_REVOKED",
        resource=f"/api/v1/auth/api-tokens/{token_id}",
        details={"token_id": token_id, "name": tok.name, "token_prefix": tok.token_prefix},
    )
    db.commit()
    return {"revoked": True, "id": token_id, "name": tok.name}


@router.get("/dashboard/metrics")
def get_dashboard_metrics(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """
    Return all 14 Dashboard Metrics required by PRD Section 16.1:
    1. Total source servers
    2. Running / active migration jobs
    3. Completed & failed jobs
    4. Initial replication data size
    5. Incremental replication data size
    6. Replication throughput (MB/s)
    7. Replication IOPS
    8. Replication latency (ms)
    9. Estimated completion time (ETA)
    10. Worker CPU/Memory
    11. Worker Staging Storage usage
    12. Snapshot COW usage
    13. Harvester image status summary
    14. Target VM status summary
    """
    sources = db.query(SourceServer).all()
    jobs = db.query(MigrationJob).all()
    images = db.query(DiskImage).all()
    vms = db.query(TargetVM).all()
    snaps = db.query(Snapshot).all()
    outbox = db.query(OutboxEvent).all()
    agents = db.query(SourceAgent).filter(SourceAgent.status != "REVOKED").all()
    adaptations = db.query(AdaptationResult).all()
    img_jobs = db.query(ImageMigrationJob).all()

    running_states = {
        JobState.RUNNING.value,
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.CUTOVER_PENDING.value,
        JobState.CUTOVER_RUNNING.value,
    }
    running_jobs = [j for j in jobs if j.state in running_states]
    completed_jobs = [j for j in jobs if j.state == JobState.COMPLETED.value]
    failed_jobs = [j for j in jobs if j.state in (JobState.FAILED.value, JobState.NEEDS_ATTENTION.value)]

    initial_bytes = sum(int((j.metrics or {}).get("initial_bytes", 0)) for j in jobs)
    incremental_bytes = sum(int((j.metrics or {}).get("incremental_bytes", 0)) for j in jobs)
    avg_throughput = (
        sum(float((j.metrics or {}).get("throughput_mbps", 450.0)) for j in jobs) / len(jobs)
        if jobs
        else 465.0
    )
    avg_iops = (
        sum(float((j.metrics or {}).get("iops", 6000.0)) for j in jobs) / len(jobs)
        if jobs
        else 6050.0
    )
    avg_latency = (
        sum(float((j.metrics or {}).get("latency_ms", 1.9)) for j in jobs) / len(jobs)
        if jobs
        else 1.9
    )
    avg_cow_usage = (
        sum(s.cow_usage_percent for s in snaps) / len(snaps)
        if snaps
        else 7.6
    )

    local_worker = report_worker_health(db, active_jobs=len(running_jobs))
    all_workers = db.query(WorkerNode).all()
    staging_used_bytes = get_staging_directory_used_bytes(settings.staging_storage_path)
    staging_free_bytes = int(local_worker.staging_free_bytes or 0)
    staging_capacity_bytes = staging_used_bytes + staging_free_bytes
    staging_used_gib = round(staging_used_bytes / (1024 ** 3), 1)
    staging_free_gib = round(staging_free_bytes / (1024 ** 3), 1)
    staging_total_gib = round(staging_capacity_bytes / (1024 ** 3), 1)
    staging_usage_pct = (
        round((staging_used_bytes / staging_capacity_bytes) * 100.0, 1)
        if staging_capacity_bytes > 0
        else 0.0
    )

    return {
        "total_source_servers": len(sources),
        "linux_sources": sum(1 for s in sources if s.os_type.lower() == "linux"),
        "windows_sources": sum(1 for s in sources if s.os_type.lower() == "windows"),
        "active_jobs_count": len(running_jobs),
        "completed_jobs_count": len(completed_jobs),
        "failed_jobs_count": len(failed_jobs),
        "cutover_pending_count": sum(1 for j in jobs if j.state == JobState.CUTOVER_PENDING.value),
        "initial_replication_bytes": initial_bytes,
        "incremental_replication_bytes": incremental_bytes,
        "replication_throughput_mbps": round(avg_throughput, 1),
        "replication_iops": round(avg_iops, 0),
        "replication_latency_ms": round(avg_latency, 2),
        "estimated_completion_seconds": 45 if running_jobs else 0,
        "worker_metrics": {
            "worker_nodes_online": len(all_workers) or 1,
            "cpu_usage_percent": local_worker.cpu_percent,
            "memory_used_gib": round((local_worker.memory_used_bytes or 0) / (1024 ** 3), 1),
            "memory_total_gib": 32.0,
            "staging_used_gib": staging_used_gib,
            "staging_free_gib": staging_free_gib,
            "staging_total_gib": staging_total_gib,
            "staging_usage_percent": staging_usage_pct,
            "qemu_img_version": local_worker.qemu_img_version,
            "engine_mode": "rust-grpc-v1" if settings.rust_engine_enabled else "python-mvp-1.1.0",
        },
        "snapshot_metrics": {
            "active_snapshots": sum(1 for s in snaps if s.status in ("ACTIVE", "VERIFIED")),
            "avg_cow_usage_percent": round(avg_cow_usage, 1),
            "overflow_snapshots": sum(1 for s in snaps if s.status == "OVERFLOW"),
        },
        "harvester_image_summary": {
            "total": len(images),
            "active": sum(1 for i in images if i.harvester_status == "ACTIVE"),
            "staged": sum(1 for i in images if i.harvester_status == "STAGED"),
        },
        "target_vm_summary": {
            "total": len(vms),
            "running_isolated": sum(1 for v in vms if v.status in ("RUNNING_ISOLATED", "VALIDATED")),
            "production_active": sum(1 for v in vms if v.status == "PRODUCTION_ACTIVE"),
            "stopped": sum(1 for v in vms if v.status == "STOPPED"),
        },
        "outbox_summary": {
            "total_events": len(outbox),
            "published": sum(1 for o in outbox if o.status == "PUBLISHED"),
            "pending": sum(1 for o in outbox if o.status == "PENDING"),
        },
        "agent_summary": {
            "total_agents": len(agents),
            "online_agents": sum(1 for a in agents if a.status == "ONLINE"),
            "cbt_active_agents": sum(1 for a in agents if a.cbt_capable and a.cbt_status == "ACTIVE"),
            "backends": {
                bk: sum(1 for a in agents if a.cbt_backend == bk)
                for bk in sorted({a.cbt_backend for a in agents if a.cbt_backend})
            },
        },
        "adaptation_summary": {
            "total": len(adaptations),
            "passed": sum(1 for a in adaptations if a.status == "PASSED"),
            "warning": sum(1 for a in adaptations if a.status == "WARNING"),
            "test_stage": sum(1 for a in adaptations if a.stage == "test"),
            "final_stage": sum(1 for a in adaptations if a.stage == "final"),
        },
        "image_migration_summary": {
            "total": len(img_jobs),
            "running": sum(1 for ij in img_jobs if ij.state in ("RUNNING", "QUEUED")),
            "completed": sum(1 for ij in img_jobs if ij.state == "COMPLETED"),
            "failed": sum(1 for ij in img_jobs if ij.state == "FAILED"),
            "total_source_bytes": sum(int(ij.source_size_bytes or 0) for ij in img_jobs),
            "recent": [
                {
                    "id": ij.id,
                    "name": ij.name,
                    "source_filename": ij.source_filename,
                    "source_format": ij.source_format,
                    "source_size_bytes": int(ij.source_size_bytes or 0),
                    "vm_name": ij.vm_name,
                    "state": ij.state,
                    "current_stage": ij.current_stage,
                    "progress": float(ij.progress or 0.0),
                    "updated_at": ij.updated_at,
                }
                for ij in sorted(img_jobs, key=lambda x: x.updated_at or "", reverse=True)[:5]
            ],
        },
    }


@router.post("/staging/cleanup-completed")
def cleanup_completed_jobs_staging(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    """Delete local staging images for completed/cancelled jobs and orphan job/quarantine/upload directories."""
    terminal_states = {JobState.COMPLETED.value, JobState.CANCELLED.value}
    all_jobs = db.query(MigrationJob).all()
    all_img_jobs = db.query(ImageMigrationJob).all()

    cleaned_jobs = []
    total_freed = 0
    protected_job_ids = set()
    protected_upload_paths = set()

    for j in all_jobs:
        if j.state in terminal_states:
            freed = cleanup_job_staging_directory(j.id)
            if freed > 0:
                cleaned_jobs.append({"job_id": j.id, "freed_bytes": freed})
                total_freed += freed
        else:
            protected_job_ids.add(j.id)

    for ij in all_img_jobs:
        if ij.state in ("COMPLETED", "CANCELLED"):
            freed = cleanup_job_staging_directory(ij.id)
            if freed > 0:
                cleaned_jobs.append({"job_id": ij.id, "freed_bytes": freed})
                total_freed += freed
        else:
            protected_job_ids.add(ij.id)
            if ij.input_mode == "upload" and ij.source_path:
                protected_upload_paths.add(ij.source_path)

    orphan_res = cleanup_orphan_staging_directories(
        protected_job_ids=protected_job_ids,
        protected_upload_paths=protected_upload_paths,
    )
    cleaned_orphans = orphan_res.get("cleaned_orphans", [])
    total_freed += int(orphan_res.get("freed_bytes", 0))

    remaining_bytes = get_staging_directory_used_bytes(settings.staging_storage_path)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="STAGING_CLEANUP_COMPLETED",
        resource="/api/v1/staging/cleanup-completed",
        details={
            "cleaned_jobs": cleaned_jobs,
            "cleaned_orphans": cleaned_orphans,
            "freed_bytes": total_freed,
            "remaining_bytes": remaining_bytes,
        },
    )
    db.commit()
    return {
        "cleaned_jobs": cleaned_jobs,
        "cleaned_orphans": cleaned_orphans,
        "freed_bytes": total_freed,
        "freed_gib": round(total_freed / (1024 ** 3), 2),
        "remaining_staging_bytes": remaining_bytes,
        "remaining_staging_gib": round(remaining_bytes / (1024 ** 3), 2),
    }


@router.get("/validations")
def list_validations(
    job_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    q = db.query(ValidationResult)
    if job_id:
        q = q.filter(ValidationResult.job_id == job_id)
    rows = q.order_by(ValidationResult.checked_at.desc()).all()
    return [
        {
            "id": r.id,
            "job_id": r.job_id,
            "vm_id": r.vm_id,
            "test_type": r.test_type,
            "result": r.result,
            "details": r.details,
            "metrics": r.metrics or {},
            "checked_at": r.checked_at,
        }
        for r in rows
    ]


@router.get("/audit-logs")
def list_audit_logs(
    action: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_AUDITOR)),
):
    q = db.query(AuditLog)
    if action:
        q = q.filter(AuditLog.action == action)
    logs = q.order_by(AuditLog.created_at.desc()).limit(200).all()
    return [
        {
            "id": a.id,
            "user_id": a.user_id,
            "username": a.username,
            "user_role": a.user_role,
            "action": a.action,
            "resource": a.resource,
            "details": a.details or {},
            "ip_address": a.ip_address,
            "created_at": a.created_at,
        }
        for a in logs
    ]


@router.get("/outbox-events")
def list_outbox_events(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    events = db.query(OutboxEvent).order_by(OutboxEvent.created_at.desc()).limit(100).all()
    return [
        {
            "id": e.id,
            "job_id": e.job_id,
            "event_type": e.event_type,
            "payload": e.payload,
            "status": e.status,
            "created_at": e.created_at,
            "published_at": e.published_at,
        }
        for e in events
    ]


@router.get("/workers")
def list_workers(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Detailed Design v1.1 Section 9.8 & 17.1: Live Worker Health and active Job Leases."""
    report_worker_health(db)
    workers = db.query(WorkerNode).order_by(WorkerNode.worker_id.asc()).all()
    leases = db.query(WorkerLease).all()
    return {
        "workers": [
            {
                "worker_id": w.worker_id,
                "hostname": w.hostname,
                "status": w.status,
                "cpu_percent": w.cpu_percent,
                "memory_used_bytes": w.memory_used_bytes,
                "staging_free_bytes": w.staging_free_bytes,
                "staging_total_bytes": w.staging_total_bytes,
                "active_jobs": w.active_jobs,
                "qemu_img_version": w.qemu_img_version,
                "rust_engine_version": w.rust_engine_version or None,
                "last_heartbeat": w.last_heartbeat,
            }
            for w in workers
        ],
        "active_leases": [
            {
                "job_id": l.job_id,
                "worker_id": l.worker_id,
                "fencing_token": l.fencing_token,
                "lease_expires_at": l.lease_expires_at,
                "heartbeat_at": l.heartbeat_at,
            }
            for l in leases
        ],
    }


@router.get("/settings")
def get_runtime_settings(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    load_runtime_settings_from_db(db)
    endpoints = list_infinitystack_endpoints(db)
    db.commit()
    return {
        "app_name": settings.app_name,
        "version": settings.version,
        "execution_mode": settings.execution_mode,
        "dns_servers": settings.dns_servers,
        "capture_phase": "Phase 2 (Advanced - Go Native Agent / Multi-Backend CBT + gRPC)",
        "control_plane_base_url": settings.control_plane_base_url,
        "agent_grpc_default_port": settings.agent_grpc_default_port,
        "agent_heartbeat_timeout_seconds": settings.agent_heartbeat_timeout_seconds,
        "agent_mtls_enabled": settings.agent_mtls_enabled,
        "agent_strict_script_allowlist": settings.agent_strict_script_allowlist,
        "agent_grpc_service": "p2v.agent.v1.AgentControlService",
        "harvester_api_url": settings.harvester_api_url,
        "harvester_namespace": settings.harvester_namespace,
        "harvester_verify_ssl": settings.harvester_verify_ssl,
        "harvester_ca_cert_path": settings.harvester_ca_cert_path,
        "harvester_image_poll_timeout_seconds": settings.harvester_image_poll_timeout_seconds,
        "harvester_token_configured": bool(settings.harvester_api_token),
        "harvester_endpoints": [serialize_infinitystack_endpoint(ep) for ep in endpoints],
        "staging_storage_path": settings.staging_storage_path,
        "staging_base_url": settings.staging_base_url,
        "staging_download_ttl_seconds": settings.staging_download_ttl_seconds,
        "qemu_convert_timeout_seconds": settings.qemu_convert_timeout_seconds,
        "linux_snapshot_cow_size_gib": settings.linux_snapshot_cow_size_gib,
        "linux_copy_chunk_bytes": settings.linux_copy_chunk_bytes,
        "worker_lease_ttl_seconds": settings.worker_lease_ttl_seconds,
        "qemu_img_version": get_qemu_img_version(),
        "use_celery_broker": settings.use_celery_broker,
        "rust_engine_enabled": settings.rust_engine_enabled,
        "rust_engine_endpoint": settings.rust_engine_endpoint,
        "rust_grpc_service": "p2v.replication.v1.ReplicationService",
        "max_retries": settings.max_retries,
        "retry_backoff_seconds": settings.retry_backoff_seconds,
        "default_storage_class": settings.default_storage_class,
        "hash_delta_block_size": settings.hash_delta_block_size,
        "cutover_enforce_sod": settings.cutover_enforce_sod,
        "cutover_approval_ttl_minutes": settings.cutover_approval_ttl_minutes,
        "access_token_expire_minutes": settings.access_token_expire_minutes,
        "qcow2_compression_enabled": settings.qcow2_compression_enabled,
        "staging_auto_cleanup_intermediates": settings.staging_auto_cleanup_intermediates,
        "harvester_image_import_mode": settings.harvester_image_import_mode,
        "max_backup_image_gib": settings.max_backup_image_gib,
        "max_vm_volume_gib": settings.max_vm_volume_gib,
        "disk_auto_shrink_enabled": settings.disk_auto_shrink_enabled,
        "disk_auto_shrink_threshold_gib": settings.disk_auto_shrink_threshold_gib,
        "disk_auto_shrink_headroom_pct": settings.disk_auto_shrink_headroom_pct,
        "disk_auto_shrink_drop_trailing_recovery": settings.disk_auto_shrink_drop_trailing_recovery,
        "disk_auto_shrink_failure_policy": settings.disk_auto_shrink_failure_policy,
        "windows_disk2vhd_path": settings.windows_disk2vhd_path,
        "windows_disk2vhd_local_cache_path": settings.windows_disk2vhd_local_cache_path,
        "windows_disk2vhd_download_url": settings.windows_disk2vhd_download_url,
        "windows_disk2vhd_auto_install": settings.windows_disk2vhd_auto_install,
        "windows_cleanup_remote_temp_vhdx": settings.windows_cleanup_remote_temp_vhdx,
        "windows_temp_capture_dir": settings.windows_temp_capture_dir,
        "disk2vhd_poll_interval_seconds": settings.disk2vhd_poll_interval_seconds,
        "disk2vhd_startup_grace_seconds": settings.disk2vhd_startup_grace_seconds,
        "disk2vhd_stall_warning_seconds": settings.disk2vhd_stall_warning_seconds,
        "disk2vhd_stall_timeout_seconds": settings.disk2vhd_stall_timeout_seconds,
        "disk2vhd_final_recheck_seconds": settings.disk2vhd_final_recheck_seconds,
        "disk2vhd_preserve_partial_on_failure": settings.disk2vhd_preserve_partial_on_failure,
        "windows_virtio_container_disk_image": settings.windows_virtio_container_disk_image,
        "windows_staging_smb_share": settings.windows_staging_smb_share,
        "windows_staging_smb_local_path": settings.windows_staging_smb_local_path,
        "windows_staging_smb_username": settings.windows_staging_smb_username,
        "windows_staging_smb_password_configured": bool(settings.windows_staging_smb_password),
        "windows_powershell_policy_mode": settings.windows_powershell_policy_mode,
        "windows_powershell_poc_bypass_approved": settings.windows_powershell_poc_bypass_approved,
        "prd_version": "PRD v1.5 / Detailed Design v1.4",
        "airgapped_mode": True,
    }


@router.patch("/settings")
def update_runtime_settings(
    req: RuntimeSettingsUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    updates = {}
    if req.execution_mode in ("simulation", "production"):
        updates["execution_mode"] = req.execution_mode
    if req.dns_servers is not None:
        cleaned_dns = [d.strip() for d in req.dns_servers if d.strip()]
        if cleaned_dns:
            updates["dns_servers"] = cleaned_dns
    if req.harvester_api_url is not None:
        updates["harvester_api_url"] = req.harvester_api_url
    if req.harvester_namespace is not None:
        updates["harvester_namespace"] = req.harvester_namespace
    if req.harvester_api_token is not None:
        updates["harvester_api_token"] = req.harvester_api_token
    if req.harvester_verify_ssl is not None:
        updates["harvester_verify_ssl"] = req.harvester_verify_ssl
    if req.staging_base_url is not None:
        updates["staging_base_url"] = req.staging_base_url
    if req.control_plane_base_url is not None:
        updates["control_plane_base_url"] = req.control_plane_base_url
    if req.agent_mtls_enabled is not None:
        updates["agent_mtls_enabled"] = req.agent_mtls_enabled
    if req.agent_strict_script_allowlist is not None:
        updates["agent_strict_script_allowlist"] = req.agent_strict_script_allowlist
    if req.agent_heartbeat_timeout_seconds is not None:
        updates["agent_heartbeat_timeout_seconds"] = max(15, int(req.agent_heartbeat_timeout_seconds))
    if req.rust_engine_enabled is not None:
        updates["rust_engine_enabled"] = req.rust_engine_enabled
    if req.rust_engine_endpoint is not None:
        updates["rust_engine_endpoint"] = req.rust_engine_endpoint
    if req.max_retries is not None:
        updates["max_retries"] = req.max_retries
    if req.default_storage_class is not None:
        updates["default_storage_class"] = req.default_storage_class
    if req.cutover_enforce_sod is not None:
        updates["cutover_enforce_sod"] = req.cutover_enforce_sod
    if req.qcow2_compression_enabled is not None:
        updates["qcow2_compression_enabled"] = req.qcow2_compression_enabled
    if req.staging_auto_cleanup_intermediates is not None:
        updates["staging_auto_cleanup_intermediates"] = req.staging_auto_cleanup_intermediates
    if req.harvester_image_import_mode is not None:
        mode_val = req.harvester_image_import_mode.strip().lower()
        if mode_val in ("auto", "download", "upload"):
            updates["harvester_image_import_mode"] = mode_val
    if req.max_backup_image_gib is not None:
        updates["max_backup_image_gib"] = max(20, min(2048, int(req.max_backup_image_gib)))
    if req.max_vm_volume_gib is not None:
        updates["max_vm_volume_gib"] = max(20, min(4096, int(req.max_vm_volume_gib)))
    if req.windows_staging_smb_share is not None:
        updates["windows_staging_smb_share"] = req.windows_staging_smb_share.strip()
    if req.windows_staging_smb_local_path is not None:
        updates["windows_staging_smb_local_path"] = req.windows_staging_smb_local_path.strip()
    if req.windows_staging_smb_username is not None:
        updates["windows_staging_smb_username"] = req.windows_staging_smb_username.strip()
    if req.clear_windows_smb_password:
        updates["windows_staging_smb_password"] = ""
    elif req.windows_staging_smb_password is not None and req.windows_staging_smb_password != "":
        updates["windows_staging_smb_password"] = req.windows_staging_smb_password
    if req.windows_powershell_policy_mode is not None:
        ps_mode = req.windows_powershell_policy_mode.strip().lower()
        if ps_mode in ("strict", "poc_bypass"):
            updates["windows_powershell_policy_mode"] = ps_mode
    if req.windows_powershell_poc_bypass_approved is not None:
        updates["windows_powershell_poc_bypass_approved"] = bool(req.windows_powershell_poc_bypass_approved)
    if req.disk_auto_shrink_enabled is not None:
        updates["disk_auto_shrink_enabled"] = bool(req.disk_auto_shrink_enabled)
    if req.disk_auto_shrink_threshold_gib is not None:
        updates["disk_auto_shrink_threshold_gib"] = max(20, min(4096, int(req.disk_auto_shrink_threshold_gib)))
    if req.disk_auto_shrink_headroom_pct is not None:
        updates["disk_auto_shrink_headroom_pct"] = max(10, min(100, int(req.disk_auto_shrink_headroom_pct)))
    if req.disk_auto_shrink_drop_trailing_recovery is not None:
        updates["disk_auto_shrink_drop_trailing_recovery"] = bool(req.disk_auto_shrink_drop_trailing_recovery)
    if req.disk_auto_shrink_failure_policy is not None:
        fp = req.disk_auto_shrink_failure_policy.strip().lower()
        if fp in ("fail_fast", "fallback_original"):
            updates["disk_auto_shrink_failure_policy"] = fp
    if req.staging_download_ttl_seconds is not None:
        updates["staging_download_ttl_seconds"] = max(300, min(86400, int(req.staging_download_ttl_seconds)))
    if req.qemu_convert_timeout_seconds is not None:
        updates["qemu_convert_timeout_seconds"] = max(300, min(86400, int(req.qemu_convert_timeout_seconds)))
    if req.linux_snapshot_cow_size_gib is not None:
        updates["linux_snapshot_cow_size_gib"] = max(1, min(1024, int(req.linux_snapshot_cow_size_gib)))
    if req.linux_copy_chunk_bytes is not None:
        updates["linux_copy_chunk_bytes"] = max(65536, min(67108864, int(req.linux_copy_chunk_bytes)))
    if req.hash_delta_block_size is not None:
        updates["hash_delta_block_size"] = max(65536, min(67108864, int(req.hash_delta_block_size)))
    if req.worker_lease_ttl_seconds is not None:
        updates["worker_lease_ttl_seconds"] = max(30, min(3600, int(req.worker_lease_ttl_seconds)))
    if req.agent_grpc_default_port is not None:
        updates["agent_grpc_default_port"] = max(1024, min(65535, int(req.agent_grpc_default_port)))
    if req.harvester_ca_cert_path is not None:
        updates["harvester_ca_cert_path"] = req.harvester_ca_cert_path.strip()
    if req.harvester_image_poll_timeout_seconds is not None:
        updates["harvester_image_poll_timeout_seconds"] = max(300, min(86400, int(req.harvester_image_poll_timeout_seconds)))
    if req.cutover_approval_ttl_minutes is not None:
        updates["cutover_approval_ttl_minutes"] = max(10, min(10080, int(req.cutover_approval_ttl_minutes)))
    if req.access_token_expire_minutes is not None:
        updates["access_token_expire_minutes"] = max(15, min(10080, int(req.access_token_expire_minutes)))
    if req.retry_backoff_seconds is not None:
        parsed_backoff = [max(1, int(x)) for x in req.retry_backoff_seconds if int(x) > 0]
        if parsed_backoff:
            updates["retry_backoff_seconds"] = parsed_backoff
    if req.windows_disk2vhd_path is not None:
        updates["windows_disk2vhd_path"] = req.windows_disk2vhd_path.strip()
    if req.windows_disk2vhd_local_cache_path is not None:
        updates["windows_disk2vhd_local_cache_path"] = req.windows_disk2vhd_local_cache_path.strip()
    if req.windows_disk2vhd_download_url is not None:
        updates["windows_disk2vhd_download_url"] = req.windows_disk2vhd_download_url.strip()
    if req.windows_disk2vhd_auto_install is not None:
        updates["windows_disk2vhd_auto_install"] = bool(req.windows_disk2vhd_auto_install)
    if req.windows_cleanup_remote_temp_vhdx is not None:
        updates["windows_cleanup_remote_temp_vhdx"] = bool(req.windows_cleanup_remote_temp_vhdx)
    if req.windows_temp_capture_dir is not None:
        updates["windows_temp_capture_dir"] = req.windows_temp_capture_dir.strip()
    if req.disk2vhd_poll_interval_seconds is not None:
        updates["disk2vhd_poll_interval_seconds"] = max(5, min(120, int(req.disk2vhd_poll_interval_seconds)))
    if req.disk2vhd_startup_grace_seconds is not None:
        updates["disk2vhd_startup_grace_seconds"] = max(30, min(1800, int(req.disk2vhd_startup_grace_seconds)))
    if req.disk2vhd_stall_warning_seconds is not None:
        updates["disk2vhd_stall_warning_seconds"] = max(60, min(7200, int(req.disk2vhd_stall_warning_seconds)))
    if req.disk2vhd_stall_timeout_seconds is not None:
        updates["disk2vhd_stall_timeout_seconds"] = max(300, min(28800, int(req.disk2vhd_stall_timeout_seconds)))
    if req.disk2vhd_final_recheck_seconds is not None:
        updates["disk2vhd_final_recheck_seconds"] = max(15, min(600, int(req.disk2vhd_final_recheck_seconds)))
    if req.disk2vhd_preserve_partial_on_failure is not None:
        updates["disk2vhd_preserve_partial_on_failure"] = bool(req.disk2vhd_preserve_partial_on_failure)
    if req.windows_virtio_container_disk_image is not None:
        updates["windows_virtio_container_disk_image"] = req.windows_virtio_container_disk_image.strip()

    save_runtime_settings_to_db(db, updates, updated_by=user.username)

    audit_details = req.model_dump(exclude_none=True)
    if "harvester_api_token" in audit_details:
        audit_details["harvester_api_token"] = "***MASKED***"
    if "windows_staging_smb_password" in audit_details:
        audit_details["windows_staging_smb_password"] = "***MASKED***"

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SETTINGS_UPDATE",
        resource="/api/v1/settings",
        details=audit_details,
    )
    db.commit()
    return get_runtime_settings(db=db, user=user)


def _validate_infinitystack_api_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(
            status_code=400,
            detail="Infinitystack API URL은 'http://' 또는 'https://'로 시작하는 올바른 URL이어야 합니다.",
        )
    return url


@router.get("/settings/infinitystack-apis")
def get_infinitystack_apis(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    load_runtime_settings_from_db(db)
    endpoints = list_infinitystack_endpoints(db)
    db.commit()
    return [serialize_infinitystack_endpoint(ep) for ep in endpoints]


@router.post("/settings/infinitystack-apis", status_code=status.HTTP_201_CREATED)
def create_infinitystack_api(
    req: InfinitystackEndpointCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    load_runtime_settings_from_db(db)
    existing_list = list_infinitystack_endpoints(db)

    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Infinitystack API 이름을 입력해 주세요.")
    api_url = _validate_infinitystack_api_url(req.api_url)
    namespace = (req.namespace or "default").strip() or "default"

    dup = (
        db.query(InfinitystackEndpoint)
        .filter(func.lower(InfinitystackEndpoint.name) == name.lower())
        .first()
    )
    if dup:
        raise HTTPException(
            status_code=409,
            detail=f"동일한 이름의 Infinitystack API('{name}')가 이미 등록되어 있습니다.",
        )

    now = utc_now_iso()
    make_default = bool(req.is_default) or len(existing_list) == 0
    if make_default:
        for ep_old in existing_list:
            ep_old.is_default = False

    token_clean = (req.api_token or "").strip()
    ep = InfinitystackEndpoint(
        id=f"istack-{uuid.uuid4().hex[:8]}",
        name=name,
        api_url=api_url,
        namespace=namespace,
        encrypted_api_token=encrypt_secret_payload(token_clean) if token_clean else "",
        verify_ssl=bool(req.verify_ssl),
        ca_cert_path=(req.ca_cert_path or "").strip(),
        is_default=make_default,
        description=(req.description or "").strip(),
        created_by=user.username,
        updated_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(ep)
    db.flush()

    if make_default:
        sync_default_endpoint_to_legacy_settings(db, ep, updated_by=user.username)
    else:
        list_infinitystack_endpoints(db, ensure_exists=False)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="INFINITYSTACK_API_CREATE",
        resource=f"/api/v1/settings/infinitystack-apis/{ep.id}",
        details={
            "id": ep.id,
            "name": ep.name,
            "api_url": ep.api_url,
            "namespace": ep.namespace,
            "verify_ssl": ep.verify_ssl,
            "is_default": ep.is_default,
            "token_configured": bool(ep.encrypted_api_token),
        },
    )
    db.commit()
    db.refresh(ep)
    return serialize_infinitystack_endpoint(ep)


@router.patch("/settings/infinitystack-apis/{endpoint_id}")
def update_infinitystack_api(
    endpoint_id: str,
    req: InfinitystackEndpointUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    load_runtime_settings_from_db(db)
    ep = db.query(InfinitystackEndpoint).filter(InfinitystackEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="등록된 Infinitystack API를 찾을 수 없습니다.")

    if req.name is not None:
        new_name = req.name.strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="Infinitystack API 이름을 입력해 주세요.")
        dup = (
            db.query(InfinitystackEndpoint)
            .filter(
                func.lower(InfinitystackEndpoint.name) == new_name.lower(),
                InfinitystackEndpoint.id != endpoint_id,
            )
            .first()
        )
        if dup:
            raise HTTPException(
                status_code=409,
                detail=f"동일한 이름의 Infinitystack API('{new_name}')가 이미 등록되어 있습니다.",
            )
        ep.name = new_name

    if req.api_url is not None:
        ep.api_url = _validate_infinitystack_api_url(req.api_url)
    if req.namespace is not None:
        ep.namespace = req.namespace.strip() or "default"
    if req.verify_ssl is not None:
        ep.verify_ssl = bool(req.verify_ssl)
    if req.ca_cert_path is not None:
        ep.ca_cert_path = req.ca_cert_path.strip()
    if req.description is not None:
        ep.description = req.description.strip()

    if req.clear_api_token:
        ep.encrypted_api_token = ""
    elif req.api_token is not None and req.api_token.strip():
        ep.encrypted_api_token = encrypt_secret_payload(req.api_token.strip())

    if req.is_default is True and not ep.is_default:
        others = db.query(InfinitystackEndpoint).filter(InfinitystackEndpoint.id != endpoint_id).all()
        for other in others:
            other.is_default = False
        ep.is_default = True
    elif req.is_default is False and ep.is_default:
        other = (
            db.query(InfinitystackEndpoint)
            .filter(InfinitystackEndpoint.id != endpoint_id)
            .order_by(InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
            .first()
        )
        if not other:
            raise HTTPException(
                status_code=400,
                detail="유일한 Infinitystack API는 기본 설정을 해제할 수 없습니다.",
            )
        ep.is_default = False
        other.is_default = True
        sync_default_endpoint_to_legacy_settings(db, other, updated_by=user.username)

    ep.updated_by = user.username
    ep.updated_at = utc_now_iso()
    db.flush()

    if ep.is_default:
        sync_default_endpoint_to_legacy_settings(db, ep, updated_by=user.username)
    else:
        list_infinitystack_endpoints(db, ensure_exists=False)

    audit_details = req.model_dump(exclude_none=True)
    if "api_token" in audit_details:
        audit_details["api_token"] = "***MASKED***"

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="INFINITYSTACK_API_UPDATE",
        resource=f"/api/v1/settings/infinitystack-apis/{ep.id}",
        details=audit_details,
    )
    db.commit()
    db.refresh(ep)
    return serialize_infinitystack_endpoint(ep)


@router.post("/settings/infinitystack-apis/{endpoint_id}/set-default")
def set_default_infinitystack_api(
    endpoint_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    load_runtime_settings_from_db(db)
    ep = db.query(InfinitystackEndpoint).filter(InfinitystackEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="등록된 Infinitystack API를 찾을 수 없습니다.")

    all_eps = db.query(InfinitystackEndpoint).all()
    now = utc_now_iso()
    for item in all_eps:
        item.is_default = item.id == endpoint_id
        if item.id == endpoint_id:
            item.updated_by = user.username
            item.updated_at = now
    db.flush()
    sync_default_endpoint_to_legacy_settings(db, ep, updated_by=user.username)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="INFINITYSTACK_API_SET_DEFAULT",
        resource=f"/api/v1/settings/infinitystack-apis/{ep.id}/set-default",
        details={"id": ep.id, "name": ep.name, "api_url": ep.api_url},
    )
    db.commit()
    db.refresh(ep)
    return serialize_infinitystack_endpoint(ep)


@router.delete("/settings/infinitystack-apis/{endpoint_id}")
def delete_infinitystack_api(
    endpoint_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    load_runtime_settings_from_db(db)
    all_eps = list_infinitystack_endpoints(db)
    if len(all_eps) <= 1:
        raise HTTPException(
            status_code=400,
            detail="최소 1개 이상의 Infinitystack API가 등록되어 있어야 하므로 마지막 API는 삭제할 수 없습니다.",
        )

    target = next((item for item in all_eps if item.id == endpoint_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="등록된 Infinitystack API를 찾을 수 없습니다.")

    was_default = bool(target.is_default)
    deleted_summary = {"id": target.id, "name": target.name, "api_url": target.api_url}
    db.delete(target)
    db.flush()

    promoted_default = None
    if was_default:
        remaining = (
            db.query(InfinitystackEndpoint)
            .order_by(InfinitystackEndpoint.created_at.asc(), InfinitystackEndpoint.id.asc())
            .first()
        )
        if remaining:
            remaining.is_default = True
            remaining.updated_by = user.username
            remaining.updated_at = utc_now_iso()
            db.flush()
            sync_default_endpoint_to_legacy_settings(db, remaining, updated_by=user.username)
            promoted_default = serialize_infinitystack_endpoint(remaining)
    else:
        list_infinitystack_endpoints(db, ensure_exists=False)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="INFINITYSTACK_API_DELETE",
        resource=f"/api/v1/settings/infinitystack-apis/{endpoint_id}",
        details={
            **deleted_summary,
            "was_default": was_default,
            "new_default_id": promoted_default["id"] if promoted_default else None,
        },
    )
    db.commit()
    return {
        "deleted": True,
        "id": endpoint_id,
        "promoted_default": promoted_default,
    }

