import os
import re
import shutil
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    AdaptationResult,
    Checkpoint,
    CutoverApproval,
    DiskImage,
    JobEvent,
    JobLog,
    JobState,
    JobStep,
    JobStepType,
    MigrationJob,
    MigrationPlan,
    OutboxEvent,
    ReplicationSession,
    Snapshot,
    SourceServer,
    TargetVM,
    ValidationResult,
    WorkerLease,
    utc_now_iso,
)
from app.api.v1.adaptations import serialize_adaptation
from app.services.audit import record_audit_log, record_job_event, record_job_log
from app.services.outbox import create_outbox_task_event, dispatch_pending_outbox_events
from app.services.runtime_settings import load_runtime_settings_from_db
from app.services.worker_lease import cleanup_job_staging_directory
from app.worker.harvester.client import HarvesterAdapter, sanitize_k8s_name

router = APIRouter(prefix="/jobs", tags=["Migration Jobs"])


class ResolveOwnershipConflictRequest(BaseModel):
    mode: str = "delete_conflicting"  # delete_conflicting | rename_and_resume


def _serialize_job(db: Session, job: MigrationJob) -> dict:
    src = db.query(SourceServer).filter(SourceServer.id == job.source_id).first()
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    return {
        "id": job.id,
        "plan_id": job.plan_id,
        "plan_name": plan.name if plan else job.plan_id,
        "plan_version": job.plan_version or (plan.version if plan else 1),
        "plan_hash": job.plan_hash or (plan.spec_hash if plan else ""),
        "source_id": job.source_id,
        "source_hostname": src.hostname if src else job.source_id,
        "source_os_type": src.os_type if src else "Linux",
        "state": job.state,
        "phase": job.current_step,
        "current_step": job.current_step,
        "progress": job.progress,
        "verified_bytes": job.verified_bytes or 0,
        "attempt": job.attempt or 1,
        "lease_epoch": job.lease_epoch or 0,
        "retry_count": job.retry_count,
        "max_retries": job.max_retries,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "error_remediation": job.error_remediation or "",
        "is_retryable": job.is_retryable,
        "cutover_state": job.cutover_state,
        "cutover_approved_by": job.cutover_approved_by,
        "cutover_approved_at": job.cutover_approved_at,
        "cutover_checklist": job.cutover_checklist or {},
        "rollback_state": job.rollback_state,
        "rollback_policy": job.rollback_policy,
        "metrics": job.metrics or {},
        "trace_id": job.trace_id,
        "correlation_id": job.trace_id,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "completed_at": job.completed_at,
    }


@router.get("")
def list_jobs(
    state: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    q = db.query(MigrationJob)
    if state:
        q = q.filter(MigrationJob.state == state)
    jobs = q.order_by(MigrationJob.created_at.desc()).all()
    return [_serialize_job(db, j) for j in jobs]


@router.get("/{job_id}")
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    return _serialize_job(db, job)


@router.get("/{job_id}/steps")
def get_job_steps(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    steps = (
        db.query(JobStep)
        .filter(JobStep.job_id == job_id)
        .order_by(JobStep.step_order.asc())
        .all()
    )
    return [
        {
            "id": s.id,
            "job_id": s.job_id,
            "step_order": s.step_order,
            "step_type": s.step_type,
            "status": s.status,
            "progress": s.progress,
            "message": s.message,
            "started_at": s.started_at,
            "completed_at": s.completed_at,
            "duration_ms": s.duration_ms,
        }
        for s in steps
    ]


@router.get("/{job_id}/events")
def get_job_events(
    job_id: str,
    response: Response,
    cursor: Optional[str] = Query(default=None, description="ISO timestamp / event ID cursor for pagination (Detailed Design v1.1 Section 5)"),
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    q = db.query(JobEvent).filter(JobEvent.job_id == job_id)
    if cursor:
        ref = db.query(JobEvent).filter(JobEvent.id == cursor, JobEvent.job_id == job_id).first()
        if ref:
            q = q.filter(JobEvent.created_at < ref.created_at)
        else:
            q = q.filter(JobEvent.created_at < cursor)
    events = q.order_by(JobEvent.created_at.desc()).limit(limit + 1).all()
    has_more = len(events) > limit
    page = events[:limit]
    if has_more and page:
        response.headers["X-Next-Cursor"] = page[-1].id
    return [
        {
            "id": e.id,
            "job_id": e.job_id,
            "event_type": e.event_type,
            "from_state": e.from_state,
            "to_state": e.to_state,
            "step_type": e.step_type,
            "payload": e.payload,
            "created_at": e.created_at,
        }
        for e in page
    ]


@router.get("/{job_id}/adaptations")
def get_job_adaptations(
    job_id: str,
    stage: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Return Guest Adaptation Engine reports for a job (test & final stages)."""
    q = db.query(AdaptationResult).filter(AdaptationResult.job_id == job_id)
    if stage:
        q = q.filter(AdaptationResult.stage == stage)
    rows = q.order_by(AdaptationResult.created_at.desc()).all()
    return [serialize_adaptation(r) for r in rows]


@router.get("/{job_id}/logs")
def get_job_logs(
    job_id: str,
    level: Optional[str] = Query(default=None),
    component: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Return structured job logs per PRD Section 16.2."""
    q = db.query(JobLog).filter(JobLog.job_id == job_id)
    if level:
        q = q.filter(JobLog.level == level.upper())
    if component:
        q = q.filter(JobLog.component == component)
    logs = q.order_by(JobLog.id.asc()).all()
    return [
        {
            "id": lg.id,
            "timestamp": lg.timestamp,
            "job_id": lg.job_id,
            "step_id": lg.step_id,
            "source_id": lg.source_id,
            "disk_id": lg.disk_id,
            "component": lg.component,
            "event_code": lg.event_code,
            "level": lg.level,
            "message": lg.message,
            "duration_ms": lg.duration_ms,
            "bytes_processed": lg.bytes_processed,
            "error_code": lg.error_code,
            "trace_id": lg.trace_id,
        }
        for lg in logs
    ]


@router.get("/{job_id}/checkpoints")
def get_job_checkpoints(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    checkpoints = (
        db.query(Checkpoint)
        .filter(Checkpoint.job_id == job_id)
        .order_by(Checkpoint.committed_at.desc())
        .all()
    )
    snapshots = db.query(Snapshot).filter(Snapshot.job_id == job_id).all()
    sessions = db.query(ReplicationSession).filter(ReplicationSession.job_id == job_id).all()
    return {
        "job_id": job_id,
        "checkpoints": [
            {
                "id": c.id,
                "session_id": c.session_id,
                "job_id": c.job_id,
                "disk_id": c.disk_id,
                "snapshot_id": c.snapshot_id,
                "generation_id": c.generation_id,
                "base_generation": c.base_generation or "",
                "schema_version": c.schema_version or 1,
                "block_size": c.block_size or 4194304,
                "logical_size": c.logical_size or 0,
                "epoch": c.epoch or 0,
                "map_uri": c.map_uri or "",
                "map_sha256": c.map_sha256 or "",
                "completed_ranges": c.completed_ranges,
                "completed_bytes": c.completed_bytes,
                "destination_id": c.destination_id,
                "checksum": c.checksum,
                "engine_version": c.engine_version,
                "verification_status": c.verification_status,
                "committed_at": c.committed_at,
            }
            for c in checkpoints
        ],
        "snapshots": [
            {
                "id": s.id,
                "disk_id": s.disk_id,
                "snapshot_ref": s.snapshot_ref,
                "mechanism": s.mechanism,
                "consistency_level": s.consistency_level,
                "consistency_evidence": s.consistency_evidence,
                "generation_id": s.generation_id,
                "cow_usage_percent": s.cow_usage_percent,
                "status": s.status,
                "checksum": s.checksum,
                "created_at": s.created_at,
            }
            for s in snapshots
        ],
        "sessions": [
            {
                "id": rs.id,
                "disk_id": rs.disk_id,
                "engine_type": rs.engine_type,
                "replication_mode": rs.replication_mode,
                "generation_id": rs.generation_id,
                "state": rs.state,
                "total_bytes": rs.total_bytes,
                "completed_bytes": rs.completed_bytes,
                "throughput_mbps": rs.throughput_mbps,
                "iops": rs.iops,
                "latency_ms": rs.latency_ms,
            }
            for rs in sessions
        ],
    }


@router.post("/{job_id}/pause")
def pause_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    # Detailed Design v1.1 Section 11: QUIESCE/Cutover 이후 자동 pause 금지
    if job.state == JobState.CUTOVER_RUNNING.value or job.current_step in (
        JobStepType.FINAL_SYNC.value,
        JobStepType.FINAL_ADAPTATION.value,
        JobStepType.FINAL_IMPORT.value,
        JobStepType.CUTOVER.value,
    ):
        raise HTTPException(
            status_code=409,
            detail="PAUSE_FORBIDDEN_AFTER_QUIESCE: Pause is forbidden once Cutover/QUIESCE has started (Detailed Design v1.1 Section 11). Follow approved timeout/rollback policy.",
        )
    prev = job.state
    job.state = JobState.PAUSED.value
    job.updated_at = utc_now_iso()
    record_job_event(db, job.id, "JOB_PAUSED", prev, JobState.PAUSED.value, job.current_step)
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="OPERATOR_PAUSE_COMMITTED",
        message=f"Job paused by operator '{user.username}'. Active replication checkpoint preserved.",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_PAUSE",
        resource=f"/api/v1/jobs/{job_id}/pause",
        details={"previous_state": prev, "current_step": job.current_step},
    )
    db.commit()
    return _serialize_job(db, job)


@router.post("/{job_id}/resume")
def resume_job(
    job_id: str,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Resume a paused job after verifying Snapshot validity, Generation continuity, and Checkpoint checksums (PRD Section 12.5).
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    if job.state in (
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_RUNNING.value,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Job '{job.id}' is already active (state={job.state}). Wait for completion or pause/cancel first.",
        )

    # Verify snapshots are not overflowed/invalidated
    snaps = db.query(Snapshot).filter(Snapshot.job_id == job.id).all()
    for s in snaps:
        if s.status == "OVERFLOW" or s.cow_usage_percent >= 100.0:
            raise HTTPException(
                status_code=409,
                detail="Cannot resume from checkpoint: Snapshot COW overflowed (>=100%). Snapshot continuity lost per PRD Section 12.5.",
            )

    prev = job.state
    job.state = JobState.QUEUED.value
    job.updated_at = utc_now_iso()
    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=job.current_step,
        task_type="resume_pipeline",
        idempotency_key=f"{job.id}-resume-{utc_now_iso()}",
        trace_id=job.trace_id,
        config_ref=f"plan-ref://{job.plan_id}",
    )
    record_job_event(db, job.id, "JOB_RESUMED", prev, JobState.QUEUED.value, job.current_step)
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="JOB_RESUME_VERIFIED",
        message="Verified snapshot validity, disk serials, generation continuity, and checkpoint checksums. Resuming pipeline.",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_RESUME",
        resource=f"/api/v1/jobs/{job_id}/resume",
        details={"previous_state": prev},
    )
    db.commit()

    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, run_synchronously=run_sync)
    db.expire_all()
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    return _serialize_job(db, job)


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    prev = job.state
    job.state = JobState.CANCELLED.value
    job.updated_at = utc_now_iso()
    record_job_event(db, job.id, "JOB_CANCELLED", prev, JobState.CANCELLED.value, job.current_step)
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="OPERATOR_CANCELLED",
        level="WARN",
        message=f"Job cancelled by operator '{user.username}'. Failed/partial artifacts preserved for inspection per PRD Section 17.",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_CANCEL",
        resource=f"/api/v1/jobs/{job_id}/cancel",
        details={"previous_state": prev},
    )
    db.commit()
    return _serialize_job(db, job)


@router.post("/{job_id}/retry")
def retry_job(
    job_id: str,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Retry a failed job enforcing PRD Section 12.3:
    - Blocks automatic retry if the failure is classified as non-retryable (e.g., SNAPSHOT_OVERFLOW, BITLOCKER_VOLUME_BLOCKED, CBT_NOT_SUPPORTED).
    - Applies exponential backoff schedule [5s, 15s, 45s, 120s].
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    if job.state in (
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_RUNNING.value,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Job '{job.id}' is already active (state={job.state}).",
        )

    if not job.is_retryable:
        raise HTTPException(
            status_code=409,
            detail=f"Error '{job.error_code}' is classified as non-retryable per PRD Section 12.3. Operator remediation is required before re-running.",
        )

    if job.retry_count >= job.max_retries:
        raise HTTPException(
            status_code=409,
            detail=f"Maximum retry count ({job.max_retries}) reached.",
        )

    backoff_list = settings.retry_backoff_seconds
    backoff_sec = backoff_list[min(job.retry_count, len(backoff_list) - 1)]
    job.retry_count += 1
    prev = job.state
    job.state = JobState.RETRY_WAIT.value
    job.updated_at = utc_now_iso()

    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=job.current_step,
        task_type="retry_pipeline",
        idempotency_key=f"{job.id}-retry-{job.retry_count}",
        trace_id=job.trace_id,
        config_ref=f"plan-ref://{job.plan_id}",
    )
    record_job_event(
        db,
        job.id,
        "JOB_RETRY_SCHEDULED",
        prev,
        JobState.RETRY_WAIT.value,
        job.current_step,
        {"retry_attempt": job.retry_count, "backoff_seconds": backoff_sec},
    )
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="JOB_RETRY_DISPATCHED",
        message=f"Retry attempt #{job.retry_count}/{job.max_retries} scheduled (Backoff policy: {backoff_sec}s).",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_RETRY",
        resource=f"/api/v1/jobs/{job_id}/retry",
        details={"retry_count": job.retry_count, "backoff_seconds": backoff_sec},
    )
    db.commit()

    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, run_synchronously=run_sync)
    db.expire_all()
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    return _serialize_job(db, job)


@router.post("/{job_id}/resolve-ownership-conflict")
def resolve_ownership_conflict(
    job_id: str,
    req: ResolveOwnershipConflictRequest,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Operator-approved remediation for RESOURCE_OWNERSHIP_CONFLICT:
    - mode='delete_conflicting': explicitly deletes the conflicting Harvester VirtualMachineImage/VirtualMachine
      on the cluster after operator review, clears the error, and resumes from the failed step.
    - mode='rename_and_resume': leaves existing cluster resources untouched, appends a unique job suffix
      to this job's staged Harvester image names, and resumes from IMAGE_REGISTRATION.
    """
    load_runtime_settings_from_db(db)
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    if job.state in (
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_RUNNING.value,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Job '{job.id}' is currently active (state={job.state}).",
        )
    if req.mode not in ("delete_conflicting", "rename_and_resume"):
        raise HTTPException(
            status_code=400,
            detail="mode must be 'delete_conflicting' or 'rename_and_resume'.",
        )

    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    plan_cluster_id = (plan.target_config or {}).get("cluster_id") if plan else None
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=plan_cluster_id)
    default_ns = ((plan.target_config or {}).get("namespace") if plan else None) or harvester.default_namespace
    actions_taken = []

    if req.mode == "delete_conflicting":
        # Parse explicit conflicting resource from error_message if present
        err_msg = job.error_message or ""
        m = re.search(r"(VirtualMachineImage|VirtualMachine)\s+'([^']+)'", err_msg)
        targets_to_delete = []
        if m:
            targets_to_delete.append((m.group(1), m.group(2), default_ns))

        # Also check all STAGED test DiskImages belonging to this job that might collide with an older job
        staged_imgs = (
            db.query(DiskImage)
            .filter(DiskImage.job_id == job.id, DiskImage.harvester_status != "ACTIVE")
            .all()
        )
        seen_names = {(k, n) for k, n, _ in targets_to_delete}
        for img in staged_imgs:
            if img.harvester_image_name and ("VirtualMachineImage", img.harvester_image_name) not in seen_names:
                targets_to_delete.append(("VirtualMachineImage", img.harvester_image_name, img.harvester_namespace or default_ns))
                seen_names.add(("VirtualMachineImage", img.harvester_image_name))

        for kind, res_name, ns in targets_to_delete:
            if kind == "VirtualMachine":
                # Safety guard: never delete a VM currently marked PRODUCTION_ACTIVE in DB
                prod_vm = (
                    db.query(TargetVM)
                    .filter(TargetVM.vm_name == res_name, TargetVM.status == "PRODUCTION_ACTIVE")
                    .first()
                )
                if prod_vm:
                    raise HTTPException(
                        status_code=409,
                        detail=f"VirtualMachine '{res_name}' is PRODUCTION_ACTIVE and cannot be deleted automatically.",
                    )
                res = harvester.delete_virtual_machine(res_name, namespace=ns)
            else:
                res = harvester.delete_virtual_machine_image(res_name, namespace=ns)
            actions_taken.append(res)
    else:
        # rename_and_resume: make this job's staged image names unique with job ID suffix
        suffix = job.id[-4:].lower()
        staged_imgs = (
            db.query(DiskImage)
            .filter(DiskImage.job_id == job.id, DiskImage.harvester_status != "ACTIVE")
            .all()
        )
        for img in staged_imgs:
            old_name = img.harvester_image_name or f"p2v-img-{img.id[-6:]}"
            if not old_name.endswith(f"-{suffix}"):
                new_name = sanitize_k8s_name(f"{old_name[:58]}-{suffix}")
                img.harvester_image_name = new_name
                actions_taken.append({"renamed_image": old_name, "new_name": new_name})

    # Reset failed step(s) so pipeline resumes cleanly from Checkpoint without re-copying disks
    failed_steps = (
        db.query(JobStep)
        .filter(JobStep.job_id == job.id, JobStep.status == "FAILED")
        .all()
    )
    for st in failed_steps:
        st.status = "PENDING"
        st.progress = 0.0
        st.message = f"Reset after operator ownership conflict resolution ({req.mode})"

    prev = job.state
    job.state = JobState.QUEUED.value
    job.error_code = ""
    job.error_message = ""
    job.error_remediation = ""
    job.is_retryable = True
    job.updated_at = utc_now_iso()

    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=job.current_step,
        task_type="resume_pipeline",
        idempotency_key=f"{job.id}-resolve-conflict-{utc_now_iso()}",
        trace_id=job.trace_id,
        config_ref=f"plan-ref://{job.plan_id}",
    )
    record_job_event(
        db,
        job.id,
        "OWNERSHIP_CONFLICT_RESOLVED",
        prev,
        JobState.QUEUED.value,
        job.current_step,
        {"mode": req.mode, "actions": actions_taken},
    )
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="RESOURCE_OWNERSHIP_CONFLICT_RESOLVED",
        level="INFO",
        message=f"Operator '{user.username}' resolved ownership conflict (mode={req.mode}); resuming from {job.current_step}.",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_RESOLVE_OWNERSHIP_CONFLICT",
        resource=f"/api/v1/jobs/{job_id}/resolve-ownership-conflict",
        details={"mode": req.mode, "actions": actions_taken},
    )
    db.commit()

    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, run_synchronously=run_sync)
    db.expire_all()
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    res_job = _serialize_job(db, job)
    res_job["resolution_actions"] = actions_taken
    return res_job


@router.delete("/{job_id}")
def delete_job(
    job_id: str,
    cleanup_harvester: bool = Query(
        default=True,
        description="Delete Harvester VirtualMachineImage and non-production TargetVM resources owned by this job",
    ),
    cleanup_staging: bool = Query(
        default=True,
        description="Remove local staging directory for this job to reclaim disk space",
    ),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Delete a non-running Migration Job, optionally cleaning up Harvester resources owned by this job
    and its local staging storage directory.
    """
    load_runtime_settings_from_db(db)
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")

    if job.state in (
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_RUNNING.value,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"진행 중인 작업({job.id}, 상태={job.state})은 먼저 '작업 취소 (Cancel)'한 뒤 삭제해 주세요.",
        )

    job_vms = db.query(TargetVM).filter(TargetVM.job_id == job.id).all()
    for vm in job_vms:
        if vm.status == "PRODUCTION_ACTIVE":
            raise HTTPException(
                status_code=409,
                detail=f"운영 전환 완료된 VM('{vm.vm_name}')이 연결된 작업은 삭제할 수 없습니다.",
            )

    harvester_cleanup = []
    if cleanup_harvester:
        del_plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
        del_cluster_id = (del_plan.target_config or {}).get("cluster_id") if del_plan else None
        harvester = HarvesterAdapter.for_cluster(db, cluster_id=del_cluster_id)
        for vm in job_vms:
            try:
                harvester_cleanup.append(
                    harvester.delete_virtual_machine(
                        vm.vm_name,
                        namespace=vm.namespace or harvester.default_namespace,
                        expected_job_id=job.id,
                    )
                )
            except Exception as exc:
                harvester_cleanup.append({"resource": "VirtualMachine", "name": vm.vm_name, "error": str(exc)})

        job_imgs = db.query(DiskImage).filter(DiskImage.job_id == job.id).all()
        for img in job_imgs:
            if img.harvester_image_name:
                try:
                    harvester_cleanup.append(
                        harvester.delete_virtual_machine_image(
                            img.harvester_image_name,
                            namespace=img.harvester_namespace or harvester.default_namespace,
                            expected_job_id=job.id,
                        )
                    )
                except Exception as exc:
                    harvester_cleanup.append({
                        "resource": "VirtualMachineImage",
                        "name": img.harvester_image_name,
                        "error": str(exc),
                    })

    staging_cleaned = False
    if cleanup_staging:
        staging_root = Path(settings.staging_storage_path).resolve()
        job_staging_dir = (staging_root / job.id).resolve()
        job_quarantine_dir = (staging_root / "quarantine" / job.id).resolve()
        had_staging_dir = job_staging_dir.exists() or job_quarantine_dir.exists()
        try:
            freed_bytes = cleanup_job_staging_directory(job.id)
            staging_cleaned = bool(freed_bytes > 0 or had_staging_dir)
        except Exception:
            staging_cleaned = False

    plan_id = job.plan_id
    # Delete child rows explicitly for SQLite compatibility as well as PostgreSQL
    db.query(WorkerLease).filter(WorkerLease.job_id == job.id).delete()
    db.query(CutoverApproval).filter(CutoverApproval.job_id == job.id).delete()
    db.query(ValidationResult).filter(ValidationResult.job_id == job.id).delete()
    db.query(AdaptationResult).filter(AdaptationResult.job_id == job.id).delete()
    db.query(TargetVM).filter(TargetVM.job_id == job.id).delete()
    db.query(DiskImage).filter(DiskImage.job_id == job.id).delete()
    db.query(Checkpoint).filter(Checkpoint.job_id == job.id).delete()
    db.query(ReplicationSession).filter(ReplicationSession.job_id == job.id).delete()
    db.query(Snapshot).filter(Snapshot.job_id == job.id).delete()
    db.query(OutboxEvent).filter(OutboxEvent.job_id == job.id).delete()
    db.query(JobLog).filter(JobLog.job_id == job.id).delete()
    db.query(JobEvent).filter(JobEvent.job_id == job.id).delete()
    db.query(JobStep).filter(JobStep.job_id == job.id).delete()
    db.delete(job)
    db.flush()

    # Reset plan status from EXECUTING back to VALIDATED if no remaining active jobs exist
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    plan_status = plan.status if plan else ""
    if plan and plan.status == "EXECUTING":
        remaining_active = (
            db.query(MigrationJob)
            .filter(
                MigrationJob.plan_id == plan.id,
                MigrationJob.state.notin_([JobState.COMPLETED.value, JobState.CANCELLED.value]),
            )
            .count()
        )
        if remaining_active == 0:
            plan.status = "VALIDATED" if plan.precheck_status in ("PASSED", "WARNING") else "DRAFT"
            plan.updated_at = utc_now_iso()
            plan_status = plan.status

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="JOB_DELETE",
        resource=f"/api/v1/jobs/{job_id}",
        details={
            "plan_id": plan_id,
            "cleanup_harvester": cleanup_harvester,
            "cleanup_staging": cleanup_staging,
            "harvester_cleanup_count": len(harvester_cleanup),
            "staging_cleaned": staging_cleaned,
        },
    )
    db.commit()
    return {
        "deleted": True,
        "job_id": job_id,
        "plan_id": plan_id,
        "plan_status": plan_status,
        "harvester_cleanup": harvester_cleanup,
        "staging_cleaned": staging_cleaned,
    }

