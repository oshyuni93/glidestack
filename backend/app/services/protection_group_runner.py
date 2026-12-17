import uuid
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import (
    JobState,
    JobStep,
    JobStepType,
    MigrationJob,
    MigrationPlan,
    ProtectionGroup,
    ProtectionGroupMember,
    SourceServer,
    utc_now_iso,
)
from app.services.audit import record_job_event, record_job_log
from app.services.outbox import create_outbox_task_event, dispatch_pending_outbox_events

ACTIVE_JOB_STATES = {
    JobState.QUEUED.value,
    JobState.PREFLIGHT.value,
    JobState.RUNNING.value,
    JobState.RETRY_WAIT.value,
    JobState.CUTOVER_RUNNING.value,
}

DONE_REPL_STATES = {
    JobState.CUTOVER_PENDING.value,
    JobState.COMPLETED.value,
}


def sync_protection_group_state(db: Session, group: ProtectionGroup) -> List[ProtectionGroupMember]:
    """Synchronize each member's state from its latest MigrationJob and recompute group aggregate state."""
    members = (
        db.query(ProtectionGroupMember)
        .filter(ProtectionGroupMember.group_id == group.id)
        .order_by(ProtectionGroupMember.boot_order.asc(), ProtectionGroupMember.created_at.asc())
        .all()
    )
    if not members:
        if group.state not in ("DRAFT", "PAUSED"):
            group.state = "DRAFT"
            group.updated_at = utc_now_iso()
        return members

    any_running = False
    any_failed = False
    any_pending = False
    all_completed = True
    all_cutover_or_done = True

    for m in members:
        job = None
        if m.latest_job_id:
            job = db.query(MigrationJob).filter(MigrationJob.id == m.latest_job_id).first()
        if job:
            if job.state in ACTIVE_JOB_STATES:
                m.member_state = "RUNNING"
                m.error_summary = ""
                any_running = True
                all_completed = False
                all_cutover_or_done = False
            elif job.state == JobState.COMPLETED.value:
                m.member_state = "COMPLETED"
                m.error_summary = ""
            elif job.state == JobState.CUTOVER_PENDING.value:
                m.member_state = "CUTOVER_PENDING"
                m.error_summary = ""
                all_completed = False
            elif job.state in (JobState.FAILED.value, JobState.CANCELLED.value, JobState.NEEDS_ATTENTION.value):
                m.member_state = "FAILED"
                m.error_summary = (job.error_message or job.error_code or job.state)[:300]
                any_failed = True
                all_completed = False
                all_cutover_or_done = False
            elif job.state == JobState.PAUSED.value:
                m.member_state = "PENDING"
                any_pending = True
                all_completed = False
                all_cutover_or_done = False
            m.updated_at = utc_now_iso()
        else:
            if m.member_state == "SKIPPED":
                all_completed = False
            else:
                m.member_state = "PENDING"
                any_pending = True
                all_completed = False
                all_cutover_or_done = False

    if all_completed:
        group.state = "COMPLETED"
    elif all_cutover_or_done and not any_running and not any_pending:
        group.state = "CUTOVER_PENDING"
    elif any_failed and group.on_failure_policy == "PAUSE_ON_FAILURE" and group.state == "RUNNING":
        group.state = "PAUSED"
    elif any_failed and not any_running and not any_pending:
        group.state = "PARTIAL_FAILED"
    elif any_running and group.state != "PAUSED":
        group.state = "RUNNING"

    group.updated_at = utc_now_iso()
    db.flush()
    return members


def _launch_member_plan_job(
    db: Session,
    plan: MigrationPlan,
    triggered_by: str = "protection-group",
    sync: Optional[bool] = None,
) -> MigrationJob:
    """Create MigrationJob + 16 JobSteps + OutboxEvent for a member Plan and dispatch via Celery/sync."""
    now = utc_now_iso()
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    trace_id = f"trc-{uuid.uuid4().hex[:10]}"
    job = MigrationJob(
        id=job_id,
        plan_id=plan.id,
        source_id=plan.source_id,
        plan_version=plan.version or 1,
        plan_hash=plan.spec_hash or "",
        state=JobState.QUEUED.value,
        current_step=JobStepType.DISCOVERY.value,
        progress=0.0,
        retry_count=0,
        max_retries=settings.max_retries,
        is_retryable=True,
        trace_id=trace_id,
        metrics={"triggered_by": triggered_by},
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    for idx, step_enum in enumerate(JobStepType, start=1):
        db.add(
            JobStep(
                id=f"stp-{uuid.uuid4().hex[:8]}",
                job_id=job.id,
                step_order=idx,
                step_type=step_enum.value,
                status="PENDING",
                progress=0.0,
                message="Waiting...",
            )
        )

    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=JobStepType.DISCOVERY.value,
        task_type="execute_pipeline",
        idempotency_key=f"{job.id}-initial",
        trace_id=trace_id,
        config_ref=f"plan-ref://{plan.id}",
    )
    record_job_event(
        db,
        job.id,
        "JOB_CREATED",
        "NONE",
        JobState.QUEUED.value,
        JobStepType.DISCOVERY.value,
        {"plan_id": plan.id, "triggered_by": triggered_by},
    )
    record_job_log(
        db,
        job_id=job.id,
        step_id=JobStepType.DISCOVERY.value,
        source_id=plan.source_id,
        component="protection-group",
        event_code="PROTECTION_GROUP_JOB_DISPATCHED",
        message=f"Dispatched by Protection Group runner for plan '{plan.name}'.",
        trace_id=trace_id,
    )
    db.commit()

    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, sync=run_sync, limit=1)
    return job


def advance_protection_group(
    db: Session,
    group_id: str,
    *,
    triggered_by: str = "protection-group",
    sync: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Advance a RUNNING ProtectionGroup by dispatching up to `max_concurrency` eligible PENDING
    members in the lowest incomplete `boot_order` Tier.
    """
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        return {"error": "Protection group not found", "dispatched": []}

    members = sync_protection_group_state(db, group)
    if group.state != "RUNNING":
        db.commit()
        return {"group_id": group.id, "state": group.state, "dispatched": []}

    # Count currently active members
    active_count = sum(1 for m in members if m.member_state == "RUNNING")
    max_conc = max(1, min(5, int(group.max_concurrency or 2)))
    slots = max(0, max_conc - active_count)
    if slots == 0:
        db.commit()
        return {"group_id": group.id, "state": group.state, "dispatched": []}

    # Find lowest boot_order Tier that still has incomplete members (Tier gate)
    tiers = sorted({int(m.boot_order or 1) for m in members})
    active_tier: Optional[int] = None
    for t in tiers:
        t_members = [m for m in members if int(m.boot_order or 1) == t]
        if any(m.member_state not in ("CUTOVER_PENDING", "COMPLETED", "SKIPPED") for m in t_members):
            active_tier = t
            break

    if active_tier is None:
        sync_protection_group_state(db, group)
        db.commit()
        return {"group_id": group.id, "state": group.state, "dispatched": []}

    # Only dispatch PENDING members in active_tier
    eligible = [
        m
        for m in members
        if int(m.boot_order or 1) == active_tier and m.member_state == "PENDING"
    ]
    dispatched: List[Dict[str, Any]] = []
    for m in eligible[:slots]:
        plan = db.query(MigrationPlan).filter(MigrationPlan.id == m.plan_id).first()
        if not plan or plan.status == "BLOCKED":
            m.member_state = "FAILED"
            m.error_summary = "Plan이 BLOCKED 상태여서 실행할 수 없습니다. Precheck를 확인하세요."
            m.updated_at = utc_now_iso()
            if group.on_failure_policy == "PAUSE_ON_FAILURE":
                group.state = "PAUSED"
                break
            continue

        # Guard against duplicate active job on same source
        existing_active = (
            db.query(MigrationJob)
            .filter(MigrationJob.source_id == plan.source_id, MigrationJob.state.in_(list(ACTIVE_JOB_STATES)))
            .first()
        )
        if existing_active:
            m.latest_job_id = existing_active.id
            m.member_state = "RUNNING"
            m.updated_at = utc_now_iso()
            continue

        job = _launch_member_plan_job(db, plan, triggered_by=triggered_by, sync=sync)
        m.latest_job_id = job.id
        m.member_state = "RUNNING"
        m.error_summary = ""
        m.updated_at = utc_now_iso()
        db.commit()
        dispatched.append({"member_id": m.id, "plan_id": plan.id, "job_id": job.id, "boot_order": m.boot_order})

    sync_protection_group_state(db, group)
    db.commit()
    return {"group_id": group.id, "state": group.state, "dispatched": dispatched}


def advance_protection_groups_for_job(db: Session, job_id: str) -> None:
    """Hook called by orchestrator when a MigrationJob reaches CUTOVER_PENDING / COMPLETED / FAILED."""
    try:
        members = (
            db.query(ProtectionGroupMember)
            .filter(ProtectionGroupMember.latest_job_id == job_id)
            .all()
        )
        group_ids = list({m.group_id for m in members})
        for gid in group_ids:
            advance_protection_group(db, gid, triggered_by=f"job-hook:{job_id}")
    except Exception:
        # Never fail the primary job because of a wave-advance hook error
        db.rollback()
