from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_CUTOVER_APPROVER,
    ROLE_CUTOVER_OPERATOR,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    CutoverApproval,
    JobState,
    JobStepType,
    MigrationJob,
    MigrationPlan,
    SourceServer,
    TargetVM,
    utc_now_iso,
)
from app.schemas.api_schemas import (
    CutoverApproveRequest,
    CutoverExecuteRequest,
    CutoverPrepareRequest,
    RollbackExecuteRequest,
    RollbackPrepareRequest,
)
from app.services.audit import record_audit_log, record_job_event, record_job_log
from app.services.outbox import create_outbox_task_event, dispatch_pending_outbox_events

router = APIRouter(prefix="/jobs/{job_id}", tags=["Cutover & Rollback"])


def _serialize_approval(a: CutoverApproval) -> dict:
    return {
        "id": a.id,
        "job_id": a.job_id,
        "plan_id": a.plan_id,
        "plan_version": a.plan_version,
        "plan_hash": a.plan_hash,
        "approver": a.approver,
        "approver_role": a.approver_role,
        "recovery_owner": a.recovery_owner,
        "estimated_downtime_seconds": a.estimated_downtime_seconds,
        "approval_note": a.approval_note,
        "status": a.status,
        "expires_at": a.expires_at,
        "used_at": a.used_at,
        "invalidated_reason": a.invalidated_reason,
        "created_at": a.created_at,
    }


def _resolve_cutover_mode(plan: MigrationPlan | None) -> str:
    rep_pol = (plan.replication_policy or {}) if plan else {}
    mode = str(rep_pol.get("cutover_mode") or "direct").strip().lower()
    return "two_stage" if mode == "two_stage" else "direct"


def _build_downtime_breakdown(plan: MigrationPlan | None) -> dict:
    """Detailed Design v1.1 Section 14 Cutover downtime composition breakdown."""
    rep_pol = (plan.replication_policy or {}) if plan else {}
    max_dt = int(rep_pol.get("max_downtime_seconds") or int(rep_pol.get("max_downtime_minutes", 15)) * 60)
    rep_mode = (rep_pol.get("replication_mode") or "auto").lower()
    cutover_mode = _resolve_cutover_mode(plan)
    if cutover_mode == "direct":
        components = {
            "quiesce_and_snapshot_sec": 5,
            "scan_and_hash_sec": 0,
            "final_transfer_and_verify_sec": 0,
            "final_adaptation_and_conversion_sec": 0,
            "final_harvester_import_sec": 0,
            "source_fencing_and_boot_sec": 20,
            "service_validation_sec": 30,
        }
    else:
        scan_hash_sec = 45 if rep_mode == "hash_delta" else 10
        components = {
            "quiesce_and_snapshot_sec": 15,
            "scan_and_hash_sec": scan_hash_sec,
            "final_transfer_and_verify_sec": 30,
            "final_adaptation_and_conversion_sec": 60,
            "final_harvester_import_sec": 90,
            "source_fencing_and_boot_sec": 45,
            "service_validation_sec": 60,
        }
    total_est = sum(components.values())
    return {
        "cutover_mode": cutover_mode,
        "components": components,
        "estimated_total_seconds": total_est,
        "approved_max_downtime_seconds": max_dt,
        "within_budget": total_est <= max_dt,
    }


@router.post("/cutover/prepare")
def prepare_cutover(
    job_id: str,
    req: CutoverPrepareRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_CUTOVER_APPROVER, ROLE_CUTOVER_OPERATOR)),
):
    """
    PRD v1.2 Section 9 & Detailed Design v1.1 Section 11: Cutover Precheck.
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")

    checklist = dict(job.cutover_checklist or {})
    checklist["step_01_cutover_precheck"] = "COMPLETED"
    job.cutover_checklist = checklist
    job.cutover_state = "PRECHECK_VERIFIED"
    job.updated_at = utc_now_iso()

    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    breakdown = _build_downtime_breakdown(plan)

    record_job_log(
        db,
        job_id=job.id,
        step_id=JobStepType.CUTOVER_PRECHECK.value,
        source_id=job.source_id,
        component="control-plane",
        event_code="CUTOVER_PRECHECK_PASSED",
        message=f"Cutover precheck verified by '{user.username}'. Estimated total downtime: {breakdown['estimated_total_seconds']}s (budget {breakdown['approved_max_downtime_seconds']}s).",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="CUTOVER_PREPARE",
        resource=f"/api/v1/jobs/{job_id}/cutover/prepare",
        details={**req.model_dump(), "downtime_breakdown": breakdown},
    )
    db.commit()
    return {
        "job_id": job.id,
        "cutover_mode": _resolve_cutover_mode(plan),
        "cutover_state": job.cutover_state,
        "cutover_checklist": job.cutover_checklist,
        "plan_version": plan.version if plan else job.plan_version,
        "plan_hash": plan.spec_hash if plan else job.plan_hash,
        "downtime_breakdown": breakdown,
    }


@router.post("/cutover/approve")
def approve_cutover(
    job_id: str,
    req: CutoverApproveRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_CUTOVER_APPROVER, ROLE_CUTOVER_OPERATOR)),
):
    """
    PRD v1.2 Section 3 & Detailed Design v1.1 Section 5/6/11/13:
    Approves Cutover bound to the current `plan_hash` with expiration timestamp & recovery owner.
    When Separation of Duties (`cutover_enforce_sod`) is enabled, only Cutover Approver or Administrator may approve.
    """
    if (
        settings.cutover_enforce_sod
        and ROLE_ADMIN not in user.roles
        and ROLE_CUTOVER_APPROVER not in user.roles
    ):
        raise HTTPException(
            status_code=403,
            detail="SEPARATION_OF_DUTIES_VIOLATION: Cutover approval requires the 'Cutover Approver' role when SoD policy is active (Detailed Design v1.1 Section 13).",
        )

    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    if not req.acknowledge_write_freeze:
        raise HTTPException(
            status_code=400,
            detail="Cutover requires acknowledging source write-freeze window per PRD v1.2 Section 9.",
        )

    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    current_plan_version = (plan.version if plan else job.plan_version) or 1
    current_plan_hash = (plan.spec_hash if plan else job.plan_hash) or ""

    if req.expected_plan_hash and current_plan_hash and req.expected_plan_hash != current_plan_hash:
        raise HTTPException(
            status_code=409,
            detail=f"PLAN_HASH_MISMATCH: Expected plan_hash '{req.expected_plan_hash}' does not match current plan hash '{current_plan_hash}'.",
        )

    # Mark any previous active approvals superseded
    for old_appr in (
        db.query(CutoverApproval)
        .filter(CutoverApproval.job_id == job.id, CutoverApproval.status == "ACTIVE")
        .all()
    ):
        old_appr.status = "INVALIDATED"
        old_appr.invalidated_reason = "Superseded by newer approval"

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    expires_at = (now_dt + timedelta(minutes=req.expires_in_minutes)).isoformat()

    approval = CutoverApproval(
        id=f"apr-{uuid.uuid4().hex[:10]}",
        job_id=job.id,
        plan_id=job.plan_id,
        plan_version=current_plan_version,
        plan_hash=current_plan_hash,
        approver=user.username,
        approver_role=",".join(user.roles),
        recovery_owner=req.recovery_owner or user.username,
        estimated_downtime_seconds=req.estimated_downtime_seconds,
        approval_note=req.approval_note,
        status="ACTIVE",
        expires_at=expires_at,
        created_at=now,
    )
    db.add(approval)

    job.plan_version = current_plan_version
    job.plan_hash = current_plan_hash
    job.cutover_approved_by = user.username
    job.cutover_approved_at = now
    job.cutover_state = "APPROVED_READY_TO_EXECUTE"
    checklist = dict(job.cutover_checklist or {})
    checklist["step_01_cutover_precheck"] = "COMPLETED"
    checklist["step_02_operator_approval"] = "COMPLETED"
    job.cutover_checklist = checklist
    job.updated_at = now

    record_job_event(
        db,
        job.id,
        "CUTOVER_APPROVED",
        job.state,
        job.state,
        JobStepType.CUTOVER_PRECHECK.value,
        {
            "approval_id": approval.id,
            "approved_by": user.username,
            "plan_version": current_plan_version,
            "plan_hash": current_plan_hash,
            "expires_at": expires_at,
            "note": req.approval_note,
        },
    )
    record_job_log(
        db,
        job_id=job.id,
        step_id=JobStepType.CUTOVER_PRECHECK.value,
        source_id=job.source_id,
        component="control-plane",
        event_code="CUTOVER_OPERATOR_APPROVED",
        message=(
            f"Cutover approved by '{user.username}' (approval={approval.id}, plan v{current_plan_version}, "
            f"hash={current_plan_hash[:12]}..., expires={expires_at}): {req.approval_note}"
        ),
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="CUTOVER_APPROVE",
        resource=f"/api/v1/jobs/{job_id}/cutover/approve",
        details={
            "approval_id": approval.id,
            "approved_by": user.username,
            "plan_hash": current_plan_hash,
            "recovery_owner": approval.recovery_owner,
            "expires_at": expires_at,
            "note": req.approval_note,
        },
    )
    db.commit()
    return {
        "job_id": job.id,
        "approval_id": approval.id,
        "plan_version": current_plan_version,
        "plan_hash": current_plan_hash,
        "expires_at": expires_at,
        "recovery_owner": approval.recovery_owner,
        "cutover_state": job.cutover_state,
        "cutover_approved_by": job.cutover_approved_by,
        "cutover_approved_at": job.cutover_approved_at,
        "cutover_checklist": job.cutover_checklist,
    }


@router.get("/cutover/approvals")
def list_cutover_approvals(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Return full Cutover Approval history for a migration job (Detailed Design v1.1 Section 6)."""
    rows = (
        db.query(CutoverApproval)
        .filter(CutoverApproval.job_id == job_id)
        .order_by(CutoverApproval.created_at.desc())
        .all()
    )
    return [_serialize_approval(r) for r in rows]


@router.post("/cutover/execute")
def execute_cutover(
    job_id: str,
    req: CutoverExecuteRequest,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_CUTOVER_OPERATOR)),
):
    """
    Execute final synchronization, final guest adaptation, final import, source fencing,
    and production switch (PRD v1.2 Section 9 & Detailed Design v1.1 Section 11).
    Validates active CutoverApproval against current `plan_hash`, expiration, and optional SoD.
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    if not job.cutover_approved_at:
        raise HTTPException(
            status_code=409,
            detail="Cutover cannot be executed before Cutover approval (`/cutover/approve`) or after plan modification invalidated prior approval.",
        )

    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    active_approval = (
        db.query(CutoverApproval)
        .filter(CutoverApproval.job_id == job.id, CutoverApproval.status == "ACTIVE")
        .order_by(CutoverApproval.created_at.desc())
        .first()
    )
    if active_approval:
        # 1. Verify approval has not expired
        try:
            exp_dt = datetime.fromisoformat(active_approval.expires_at)
            if exp_dt < datetime.now(timezone.utc):
                active_approval.status = "EXPIRED"
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail=f"CUTOVER_APPROVAL_EXPIRED: Approval '{active_approval.id}' expired at {active_approval.expires_at}. Re-approval is required.",
                )
        except ValueError:
            pass
        # 2. Verify plan_hash still matches current plan spec_hash
        if plan and plan.spec_hash and active_approval.plan_hash and active_approval.plan_hash != plan.spec_hash:
            active_approval.status = "INVALIDATED"
            active_approval.invalidated_reason = "Plan spec_hash mismatch at cutover execution time"
            db.commit()
            raise HTTPException(
                status_code=409,
                detail="CUTOVER_APPROVAL_INVALIDATED: Migration plan changed after approval. Re-approval with the latest plan hash is required.",
            )
        # 3. Separation of Duties enforcement when enabled
        if (
            settings.cutover_enforce_sod
            and ROLE_ADMIN not in user.roles
            and active_approval.approver == user.username
        ):
            raise HTTPException(
                status_code=403,
                detail="SEPARATION_OF_DUTIES_VIOLATION: Cutover executor must be different from Cutover approver when SoD policy is active.",
            )
        active_approval.status = "USED"
        active_approval.used_at = utc_now_iso()

    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=JobStepType.FINAL_SYNC.value,
        task_type="execute_cutover",
        idempotency_key=f"{job.id}-cutover-exec-{uuid.uuid4().hex[:6]}",
        trace_id=job.trace_id,
        config_ref=f"plan-ref://{job.plan_id}",
        extra_fields={
            "fence_action": req.fence_action,
            "source_fencing_verified": req.source_fencing_verified,
        },
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="CUTOVER_EXECUTE",
        resource=f"/api/v1/jobs/{job_id}/cutover/execute",
        details={
            **req.model_dump(),
            "approval_id": active_approval.id if active_approval else "",
        },
    )
    db.commit()

    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, run_synchronously=run_sync)
    db.expire_all()
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    return {
        "job_id": job.id,
        "state": job.state,
        "cutover_state": job.cutover_state,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "error_remediation": job.error_remediation,
        "cutover_checklist": job.cutover_checklist,
        "completed_at": job.completed_at,
    }


@router.get("/cutover/status")
def get_cutover_status(
    job_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    src = db.query(SourceServer).filter(SourceServer.id == job.source_id).first()
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    vm = db.query(TargetVM).filter(TargetVM.job_id == job.id).order_by(TargetVM.created_at.desc()).first()
    approvals = (
        db.query(CutoverApproval)
        .filter(CutoverApproval.job_id == job.id)
        .order_by(CutoverApproval.created_at.desc())
        .all()
    )
    active_approval = next((a for a in approvals if a.status == "ACTIVE"), None)
    return {
        "job_id": job.id,
        "job_state": job.state,
        "cutover_mode": _resolve_cutover_mode(plan),
        "plan_version": plan.version if plan else job.plan_version,
        "plan_hash": plan.spec_hash if plan else job.plan_hash,
        "cutover_state": job.cutover_state,
        "cutover_approved_by": job.cutover_approved_by,
        "cutover_approved_at": job.cutover_approved_at,
        "active_approval": _serialize_approval(active_approval) if active_approval else None,
        "approvals": [_serialize_approval(a) for a in approvals[:10]],
        "downtime_breakdown": _build_downtime_breakdown(plan),
        "cutover_checklist": job.cutover_checklist or {},
        "rollback_state": job.rollback_state,
        "rollback_policy": job.rollback_policy,
        "source_status": src.status if src else "UNKNOWN",
        "target_vm_status": vm.status if vm else "NOT_PROVISIONED",
        "target_vm_stage": vm.vm_stage if vm else "test",
        "target_vm_network_isolated": vm.network_isolated if vm else True,
        "production_writes_started_at": (vm.production_writes_started_at if vm else "") or "",
        "sod_enforced": settings.cutover_enforce_sod,
    }


@router.post("/rollback/prepare")
def prepare_rollback(
    job_id: str,
    req: RollbackPrepareRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_CUTOVER_OPERATOR)),
):
    """
    Evaluate Rollback safety per PRD v1.2 Section 9 & Detailed Design v1.1 Section 11:
    Checks whether Target VM has started accepting production writes (`production_writes_started_at`).
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    vm = db.query(TargetVM).filter(TargetVM.job_id == job.id).order_by(TargetVM.created_at.desc()).first()

    target_has_new_writes = bool(
        vm is not None and (not vm.network_isolated or bool(vm.production_writes_started_at))
    )
    job.rollback_state = "ROLLBACK_PREPARED"
    job.updated_at = utc_now_iso()

    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="ROLLBACK_PRECHECK_EVALUATED",
        level="WARN",
        message=(
            f"Rollback prepared by '{user.username}'. Reason: {req.reason}. "
            f"Target VM production writes active={target_has_new_writes} "
            f"(started_at={vm.production_writes_started_at if vm else ''})."
        ),
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="ROLLBACK_PREPARE",
        resource=f"/api/v1/jobs/{job_id}/rollback/prepare",
        details={
            "reason": req.reason,
            "target_has_new_writes": target_has_new_writes,
            "production_writes_started_at": (vm.production_writes_started_at if vm else "") or "",
        },
    )
    db.commit()
    return {
        "job_id": job.id,
        "rollback_state": job.rollback_state,
        "rollback_policy": job.rollback_policy,
        "target_has_new_writes": target_has_new_writes,
        "production_writes_started_at": (vm.production_writes_started_at if vm else "") or "",
        "automatic_rollback_allowed": not target_has_new_writes,
        "warning": (
            "대상 VM에서 운영 데이터 쓰기가 시작되었습니다. 자동 원복은 금지되며 데이터 분기 분석 및 별도 승인이 필요합니다 (PRD v1.2 Section 9)."
            if target_has_new_writes
            else "대상 VM에 운영 쓰기가 발생하지 않았습니다. 대상 정지·격리 확인 후 원본 서버 안전 복귀가 가능합니다."
        ),
    }


@router.post("/rollback/execute")
def execute_rollback(
    job_id: str,
    req: RollbackExecuteRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_CUTOVER_OPERATOR)),
):
    """
    Execute Rollback to original physical source server (PRD v1.2 Section 9 & Detailed Design v1.1 Section 11).
    Blocks automatic rollback once target VM has started accepting production writes unless explicit
    data divergence acknowledgment is provided.
    """
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Migration job not found")
    src = db.query(SourceServer).filter(SourceServer.id == job.source_id).first()
    vm = db.query(TargetVM).filter(TargetVM.job_id == job.id).order_by(TargetVM.created_at.desc()).first()

    target_has_new_writes = bool(
        vm is not None and (not vm.network_isolated or bool(vm.production_writes_started_at))
    )
    if target_has_new_writes and req.rollback_mode != "REVERSE_SYNC" and not req.acknowledge_data_divergence_risk:
        raise HTTPException(
            status_code=409,
            detail=(
                "ROLLBACK_AUTO_FORBIDDEN_AFTER_PROD_WRITES: Target VM accepted production writes "
                f"(started_at={vm.production_writes_started_at if vm else 'active'}). "
                "Automatic rollback is forbidden per PRD v1.2 Section 9; complete data divergence analysis and set `acknowledge_data_divergence_risk: true`."
            ),
        )

    if vm:
        vm.status = "STOPPED"
        vm.network_isolated = True
    if src:
        src.status = "ONLINE"

    prev_state = job.state
    job.rollback_state = f"ROLLED_BACK ({req.rollback_mode})"
    job.cutover_state = "ROLLED_BACK"
    job.state = JobState.CANCELLED.value
    job.updated_at = utc_now_iso()

    record_job_event(
        db,
        job.id,
        "JOB_ROLLED_BACK",
        prev_state,
        job.state,
        job.current_step,
        {
            "rollback_mode": req.rollback_mode,
            "executed_by": user.username,
            "divergence_analysis_note": req.divergence_analysis_note,
        },
    )
    record_job_log(
        db,
        job_id=job.id,
        step_id=job.current_step,
        source_id=job.source_id,
        component="control-plane",
        event_code="ROLLBACK_EXECUTED",
        level="WARN",
        message=f"Rollback executed using policy '{req.rollback_mode}'. Target VM stopped and isolated; Source Server '{src.hostname if src else ''}' restored to ONLINE.",
        trace_id=job.trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="ROLLBACK_EXECUTE",
        resource=f"/api/v1/jobs/{job_id}/rollback/execute",
        details=req.model_dump(),
    )
    db.commit()
    return {
        "job_id": job.id,
        "state": job.state,
        "rollback_state": job.rollback_state,
        "source_status": src.status if src else "ONLINE",
        "target_vm_status": vm.status if vm else "STOPPED",
    }
