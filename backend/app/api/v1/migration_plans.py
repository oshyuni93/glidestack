import hashlib
import json
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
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
    CutoverApproval,
    JobState,
    JobStep,
    MigrationJob,
    MigrationPlan,
    ORDERED_JOB_STEPS,
    SourceDisk,
    SourceServer,
    utc_now_iso,
)
from app.schemas.api_schemas import MigrationPlanCreateRequest, MigrationPlanUpdateRequest
from app.services.audit import record_audit_log, record_job_event, record_job_log
from app.services.idempotency import check_idempotency_key, save_idempotency_key
from app.services.outbox import create_outbox_task_event, dispatch_pending_outbox_events
from app.services.runtime_settings import ensure_default_infinitystack_endpoint
from app.worker.conversion.disk_shrink import (
    compute_disk_shrink_plan,
    get_shrink_runtime_diagnostics,
)
from app.worker.harvester.client import is_valid_k8s_name, sanitize_k8s_name
from app.worker.orchestrator import perform_source_discovery

router = APIRouter(prefix="/migration-plans", tags=["Migration Plans"])


def compute_plan_spec_hash(
    source_id: str,
    target_config: dict,
    disk_policy: dict,
    consistency_policy: dict,
    replication_policy: dict,
) -> str:
    """Compute deterministic SHA-256 hash of immutable Migration Plan spec (Detailed Design v1.1 Section 5 & 6)."""
    canonical = json.dumps(
        {
            "source_id": source_id,
            "target": target_config or {},
            "disk_policy": disk_policy or {},
            "consistency_policy": consistency_policy or {},
            "replication_policy": replication_policy or {},
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _serialize_plan(plan: MigrationPlan) -> dict:
    return {
        "id": plan.id,
        "name": plan.name,
        "source_id": plan.source_id,
        "version": plan.version or 1,
        "spec_hash": plan.spec_hash or "",
        "target": plan.target_config,
        "disk_policy": plan.disk_policy,
        "consistency_policy": plan.consistency_policy,
        "replication_policy": plan.replication_policy,
        "status": plan.status,
        "precheck_status": plan.precheck_status,
        "precheck_details": plan.precheck_details or {},
        "created_by": plan.created_by,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


@router.get("")
def list_plans(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    plans = db.query(MigrationPlan).order_by(MigrationPlan.created_at.desc()).all()
    return [_serialize_plan(p) for p in plans]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_plan(
    req: MigrationPlanCreateRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Create Migration Plan (PRD v1.2 Section 10 & Detailed Design v1.1 Section 5).
    Enforces `Idempotency-Key` + request hash conflict check (HTTP 409 on payload mismatch).
    """
    req_dump = req.model_dump()
    cached = check_idempotency_key(db, idempotency_key, "POST /api/v1/migration-plans", request_payload=req_dump)
    if cached:
        return cached

    src = db.query(SourceServer).filter(SourceServer.id == req.source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail=f"Source server '{req.source_id}' not found")

    if src.discovery_status == "NEVER_RUN":
        perform_source_discovery(db, src)

    target_dict = req.target.model_dump()
    if not (target_dict.get("cluster_id") or "").strip():
        target_dict["cluster_id"] = ensure_default_infinitystack_endpoint(db).id
    if not target_dict.get("firmware") or str(target_dict.get("firmware")).lower() == "preserve":
        target_dict["firmware"] = src.firmware_type or "UEFI"
    if not target_dict.get("storage_class"):
        target_dict["storage_class"] = settings.default_storage_class

    disk_dict = req.disk_policy.model_dump()
    cons_dict = req.consistency_policy.model_dump()
    rep_dict = req.replication_policy.model_dump()
    if rep_dict.get("max_downtime_seconds") is None:
        rep_dict["max_downtime_seconds"] = int(rep_dict.get("max_downtime_minutes", 15)) * 60

    spec_hash = compute_plan_spec_hash(req.source_id, target_dict, disk_dict, cons_dict, rep_dict)
    plan_id = f"plan-{uuid.uuid4().hex[:8]}"
    now = utc_now_iso()
    plan = MigrationPlan(
        id=plan_id,
        name=req.name,
        source_id=req.source_id,
        version=1,
        spec_hash=spec_hash,
        target_config=target_dict,
        disk_policy=disk_dict,
        consistency_policy=cons_dict,
        replication_policy=rep_dict,
        status="CREATED",
        precheck_status="PENDING",
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(plan)

    response_payload = _serialize_plan(plan)
    save_idempotency_key(db, idempotency_key, "POST /api/v1/migration-plans", plan_id, response_payload, request_payload=req_dump)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="MIGRATION_PLAN_CREATE",
        resource=f"/api/v1/migration-plans/{plan_id}",
        details={"name": req.name, "source_id": req.source_id, "spec_hash": spec_hash, "idempotency_key": idempotency_key or ""},
    )
    db.commit()
    return response_payload


@router.get("/{plan_id}")
def get_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Migration plan not found")
    return _serialize_plan(plan)


@router.patch("/{plan_id}")
def update_plan(
    plan_id: str,
    req: MigrationPlanUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Update Migration Plan: increments plan version, recomputes spec_hash, and automatically
    invalidates any ACTIVE Cutover Approvals for jobs using this plan (PRD v1.2 Section 3 & Detailed Design v1.1 Section 5).
    """
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Migration plan not found")
    old_hash = plan.spec_hash
    src = db.query(SourceServer).filter(SourceServer.id == plan.source_id).first()
    if req.name is not None:
        plan.name = req.name
    if req.target is not None:
        target_dict = req.target.model_dump()
        if not (target_dict.get("cluster_id") or "").strip():
            target_dict["cluster_id"] = ensure_default_infinitystack_endpoint(db).id
        if not target_dict.get("firmware") or str(target_dict.get("firmware")).lower() == "preserve":
            target_dict["firmware"] = (src.firmware_type if src else None) or "UEFI"
        if not target_dict.get("storage_class"):
            target_dict["storage_class"] = settings.default_storage_class
        plan.target_config = target_dict
    if req.disk_policy is not None:
        plan.disk_policy = req.disk_policy.model_dump()
    if req.consistency_policy is not None:
        plan.consistency_policy = req.consistency_policy.model_dump()
    if req.replication_policy is not None:
        plan.replication_policy = req.replication_policy.model_dump()

    new_hash = compute_plan_spec_hash(
        plan.source_id,
        plan.target_config,
        plan.disk_policy,
        plan.consistency_policy,
        plan.replication_policy,
    )
    plan.version = int(plan.version or 1) + 1
    plan.spec_hash = new_hash
    if new_hash != old_hash:
        plan.precheck_status = "PENDING"
        if plan.status in ("BLOCKED", "VALIDATED"):
            plan.status = "DRAFT"
    plan.updated_at = utc_now_iso()

    invalidated_count = 0
    if new_hash != old_hash:
        active_approvals = (
            db.query(CutoverApproval)
            .filter(CutoverApproval.plan_id == plan.id, CutoverApproval.status == "ACTIVE")
            .all()
        )
        for appr in active_approvals:
            appr.status = "INVALIDATED"
            appr.invalidated_reason = f"Plan updated to v{plan.version} (spec_hash changed from {old_hash[:12]} to {new_hash[:12]})"
            invalidated_count += 1
        for job in db.query(MigrationJob).filter(MigrationJob.plan_id == plan.id).all():
            if job.cutover_approved_at and job.state not in (JobState.COMPLETED.value, JobState.CANCELLED.value):
                job.cutover_approved_by = ""
                job.cutover_approved_at = ""
                job.cutover_state = "APPROVAL_INVALIDATED_PLAN_CHANGED"
                record_job_log(
                    db,
                    job_id=job.id,
                    step_id=job.current_step,
                    source_id=job.source_id,
                    component="control-plane",
                    event_code="CUTOVER_APPROVAL_INVALIDATED",
                    level="WARN",
                    message=f"Cutover approval invalidated because plan '{plan.id}' changed to v{plan.version} (new hash {new_hash[:12]}...). Re-approval required.",
                    trace_id=job.trace_id,
                )

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="MIGRATION_PLAN_UPDATE",
        resource=f"/api/v1/migration-plans/{plan.id}",
        details={"version": plan.version, "spec_hash": new_hash, "invalidated_approvals": invalidated_count},
    )
    db.commit()
    res = _serialize_plan(plan)
    res["invalidated_approvals"] = invalidated_count
    return res


@router.delete("/{plan_id}")
def delete_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """Delete a Migration Plan when no active migration job is currently executing for it."""
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Migration plan not found")

    active_states = {
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_PENDING.value,
        JobState.CUTOVER_RUNNING.value,
    }
    active_job = (
        db.query(MigrationJob)
        .filter(MigrationJob.plan_id == plan.id, MigrationJob.state.in_(active_states))
        .first()
    )
    if active_job:
        raise HTTPException(
            status_code=409,
            detail=f"진행 중인 마이그레이션 작업({active_job.id}, 상태: {active_job.state})이 있어 계획을 삭제할 수 없습니다.",
        )

    plan_name = plan.name
    db.query(CutoverApproval).filter(CutoverApproval.plan_id == plan.id).delete()
    db.query(MigrationJob).filter(MigrationJob.plan_id == plan.id).delete()
    db.delete(plan)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="MIGRATION_PLAN_DELETE",
        resource=f"/api/v1/migration-plans/{plan_id}",
        details={"name": plan_name},
    )
    db.commit()
    return {"deleted": True, "id": plan_id, "name": plan_name}


@router.post("/{plan_id}/precheck")
def precheck_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Validate Migration Plan against Source Discovery results (PRD Section 8.3 & 14.6):
    - Blocks plan if `incremental_copy == 'required'` and source lacks verified CBT.
    - Blocks plan if BitLocker is enabled on Windows source.
    """
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Migration plan not found")
    src = db.query(SourceServer).filter(SourceServer.id == plan.source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")

    if src.discovery_status == "NEVER_RUN":
        perform_source_discovery(db, src)

    issues = []
    warnings = []
    rep_pol = plan.replication_policy or {}
    cons_pol = plan.consistency_policy or {}
    disk_pol = plan.disk_policy or {}
    t_cfg = plan.target_config or {}
    inc_req = rep_pol.get("incremental_copy", "optional")

    # 1. Kubernetes / Harvester RFC 1123 VM Name validation
    vm_name = t_cfg.get("vm_name", "")
    if not is_valid_k8s_name(vm_name):
        suggested = sanitize_k8s_name(vm_name)
        issues.append(
            f"Target VM name '{vm_name}' is not a valid Kubernetes/Harvester RFC 1123 DNS label "
            f"(lowercase alphanumeric and '-' only, max 63 chars). Suggested: '{suggested}'."
        )

    # 2. BitLocker restriction
    if src.encryption_type == "BitLocker":
        issues.append("BitLocker is active on source volume. Disk2vhd and online capture are blocked per PRD v1.1.")

    # 3. Incremental CBT / Hash-Delta policy check (PRD v1.2 Section 7.2)
    rep_mode = (rep_pol.get("replication_mode") or "auto").lower()
    if inc_req == "required" and rep_mode != "hash_delta" and not src.cbt_capable:
        issues.append(
            "Plan requires incremental block replication (`incremental_copy: required`), but source lacks a verified CBT or Snapshot Difference mechanism (PRD v1.2 Section 7.2). Use `replication_mode: hash_delta` or deploy Go Native Agent."
        )
    elif rep_mode == "hash_delta":
        warnings.append(
            "4 MiB 고정 블록 해시 비교(hash_delta) 모드: 네트워크 전송량은 절감되나 원본 전체 읽기 I/O 비용이 발생합니다(Native CBT 아님)."
        )
    elif inc_req == "optional" and not src.cbt_capable:
        warnings.append(
            "Incremental CBT is unavailable on source; cutover will require full disk re-copy or hash-delta scan during maintenance window."
        )

    # 3b. Firmware compatibility check (PRD v1.2 FR-104: P0 forbids automatic BIOS <-> UEFI conversion)
    src_fw = (src.firmware_type or "UEFI").upper()
    tgt_fw = (t_cfg.get("firmware") or src_fw).upper()
    if tgt_fw != "PRESERVE" and src_fw in ("BIOS", "UEFI") and tgt_fw in ("BIOS", "UEFI") and src_fw != tgt_fw:
        issues.append(
            f"FIRMWARE_MISMATCH_BLOCKED: Target firmware '{tgt_fw}' does not match source '{src_fw}'. Automatic BIOS<->UEFI conversion is outside P0 scope (FR-104)."
        )

    # 4. Snapshot capability & Non-LVM FS_FREEZE warning
    if not src.snapshot_capable:
        issues.append("Source does not support online point-in-time snapshots.")
    elif src.snapshot_mechanism == "FS_FREEZE":
        warnings.append(
            "Source uses non-LVM direct block capture (`FS_FREEZE`), which does not provide a COW block snapshot; schedule capture during maintenance window or enable crash-consistent fallback."
        )
        req_lvl_check = (cons_pol.get("required_level") or "filesystem-consistent").lower()
        if req_lvl_check == "filesystem-consistent" and not cons_pol.get("allow_crash_consistent", False):
            warnings.append(
                "Non-LVM direct block capture achieves Crash-consistent unless LVM/Quiesce is configured; set required_level='crash-consistent' or allow_crash_consistent=true before execution."
            )

    # 5. Consistency policy enforcement (PRD v1.1 Section 7.1 / Detailed Design 5.4)
    req_level = (cons_pol.get("required_level") or "filesystem-consistent").lower()
    app_quiesce_cmd = cons_pol.get("app_quiesce_command")
    if src.os_type.lower() == "linux" and req_level == "application-consistent" and not app_quiesce_cmd:
        issues.append(
            "Plan requires `application-consistent` on Linux, but no `app_quiesce_command` (e.g., PostgreSQL/MySQL quiesce hook) is configured. "
            "LVM snapshot alone cannot guarantee application consistency (PRD v1.1 Section 6.1 & 7.1)."
        )

    wp = (src.discovery_metadata or {}).get("workload_profile") or {}
    services = [str(s) for s in (wp.get("services") or [])]
    db_svcs = [s for s in services if any(k in s.lower() for k in ("postgres", "mysql", "mariadb", "oracle", "mssql"))]
    if db_svcs and req_level != "application-consistent":
        warnings.append(
            f"Database workload ({', '.join(db_svcs)}) detected with '{req_level}' policy; verify DB crash recovery or stop DB service during Cutover."
        )

    # 6. Selected disks & Boot/EFI disk inclusion check (Detailed Design v1.1 Section 6.4)
    internal_disks = (
        db.query(SourceDisk)
        .filter(SourceDisk.source_id == src.id, SourceDisk.is_internal == True)  # noqa: E712
        .all()
    )
    selected_ids = disk_pol.get("selected_disk_ids")
    if selected_ids:
        internal_by_id = {d.id: d for d in internal_disks}
        invalid_ids = [did for did in selected_ids if did not in internal_by_id]
        if invalid_ids:
            issues.append(f"Selected disk ID(s) not found or excluded as external SAN/LUN: {invalid_ids}")
        else:
            chosen = [internal_by_id[did] for did in selected_ids]
            if not any(d.is_boot_disk for d in chosen):
                issues.append(
                    "Selected disks exclude the OS Boot/EFI disk. Target VM will not be bootable unless the boot disk is included (Detailed Design v1.1 Section 6.4)."
                )

    # 7. Legacy/EOL OS & VirtIO Disk Bus compatibility warning
    if src.support_grade in ("Experimental", "Unsupported"):
        if (t_cfg.get("disk_bus") or "virtio").lower() == "virtio":
            warnings.append(
                f"Legacy/EOL OS '{src.os_version}' ({src.support_grade}) configured with `disk_bus=virtio`; "
                "recommend testing `disk_bus=sata` first before switching to VirtIO (PRD v1.1 Section 12.3 & 19)."
            )
        else:
            warnings.append(
                f"Legacy/EOL OS '{src.os_version}' ({src.support_grade}) requires manual boot and driver verification in isolated VLAN."
            )

    # 8. Target Memory vs Source Memory sizing check
    source_mem_gib = round((src.memory_bytes or 0) / (1024 ** 3), 1)
    target_mem_gib = float(t_cfg.get("memory_gib") or 0)
    if source_mem_gib > 0 and target_mem_gib > 0 and target_mem_gib < source_mem_gib:
        warnings.append(
            f"Target VM memory ({target_mem_gib} GiB) is smaller than source physical memory ({source_mem_gib} GiB)."
        )

    # 9. External NFS file storage check (PRD v1.1 Section 1.3)
    if wp.get("nfs_storage_gib"):
        warnings.append(
            f"Workload includes shared NFS storage ({wp['nfs_storage_gib']} GB), which is excluded from block P2V and requires separate file-level migration."
        )

    # 9b. Backup image (<=300 GiB), target VM volume (<=500 GiB), & >=300 GiB auto-shrink (used * 1.30) guardrails
    max_backup_gib = max(20, int(settings.max_backup_image_gib or 300))
    max_vm_vol_gib = max(20, int(settings.max_vm_volume_gib or 500))
    vol_overrides = disk_pol.get("target_volume_sizes_gib") or {}
    disk_shrink_plans = []
    for d in internal_disks:
        used_gib = round((int(d.used_bytes or 0)) / (1024 ** 3), 1)
        phys_gib = round((int(d.size_bytes or 0)) / (1024 ** 3), 1)
        sp = compute_disk_shrink_plan(
            disk_id=d.id,
            device=d.device or d.id,
            size_bytes=int(d.size_bytes or 0),
            used_bytes=int(d.used_bytes or 0),
            disk_policy=disk_pol,
            default_enabled=settings.disk_auto_shrink_enabled,
            default_threshold_gib=settings.disk_auto_shrink_threshold_gib,
            default_headroom_pct=settings.disk_auto_shrink_headroom_pct,
            max_vm_volume_gib=max_vm_vol_gib,
        )
        disk_shrink_plans.append(sp.to_dict())
        if used_gib > max_backup_gib:
            issues.append(
                f"디스크 '{d.device}' 실제 사용량({used_gib} GiB)이 백업 이미지 상한({max_backup_gib} GiB)을 초과합니다. "
                f"데이터 정리·분리 후 재수집하거나, Plan에서 대상 디스크를 개별 선택(selected_disk_ids)하세요."
            )
        override_val = vol_overrides.get(d.id)
        if override_val is not None:
            try:
                ov_gib = int(override_val)
                if ov_gib > max_vm_vol_gib:
                    issues.append(
                        f"디스크 '{d.device}' 목표 VM 볼륨 크기({ov_gib} GiB)가 VM 볼륨 상한({max_vm_vol_gib} GiB)을 초과합니다."
                    )
            except (TypeError, ValueError):
                pass
        elif sp.should_shrink:
            warnings.append(
                f"디스크 '{d.device}' 자동 볼륨 최적화 적용 예정: 원본 {sp.physical_gib} GiB → 예상 {sp.target_gib} GiB "
                f"(실제 사용량 {sp.used_gib} GiB + {sp.headroom_pct}% 여유, 약 {sp.saved_gib} GiB 절감 / 스테이징 오프라인 축소, 원본 서버 무영향)."
            )
        elif phys_gib > max_vm_vol_gib:
            warnings.append(
                f"디스크 '{d.device}' 물리 용량({phys_gib} GiB, 사용량 {used_gib} GiB)이 VM 볼륨 상한({max_vm_vol_gib} GiB)을 초과합니다. "
                f"자동 볼륨 축소(사용량 +30%)를 활성화하거나 목표 볼륨 크기를 재구성하세요."
            )

    if issues:
        plan.precheck_status = "FAILED"
        plan.status = "BLOCKED"
    elif warnings:
        plan.precheck_status = "WARNING"
        plan.status = "VALIDATED"
    else:
        plan.precheck_status = "PASSED"
        plan.status = "VALIDATED"

    # 10. Staging capacity advisory (reduced when per_disk_streaming or incremental disabled)
    total_disk_bytes = sum(int(d.size_bytes or 0) for d in internal_disks)
    used_disk_bytes = sum(int(d.used_bytes or d.size_bytes or 0) for d in internal_disks)
    max_single_used = max((int(d.used_bytes or d.size_bytes or 0) for d in internal_disks), default=0)
    if disk_pol.get("per_disk_streaming") or inc_req == "disabled":
        recommended_staging_bytes = max_single_used * 2
    else:
        recommended_staging_bytes = min(total_disk_bytes * 4, used_disk_bytes * 3) if used_disk_bytes > 0 else total_disk_bytes * 4

    plan.precheck_details = {
        "cbt_verified": src.cbt_capable,
        "cbt_mechanism": src.cbt_mechanism,
        "replication_mode": rep_mode,
        "snapshot_mechanism": src.snapshot_mechanism,
        "firmware_match": tgt_fw == "PRESERVE" or tgt_fw == src_fw,
        "storage_class": t_cfg.get("storage_class") or settings.default_storage_class,
        "recommended_staging_bytes_4d": recommended_staging_bytes,
        "disk_shrink_plans": disk_shrink_plans,
        "shrink_runtime": get_shrink_runtime_diagnostics(),
        "issues": issues,
        "warnings": warnings,
    }
    plan.updated_at = utc_now_iso()
    db.commit()
    return _serialize_plan(plan)


@router.post("/{plan_id}/execute", status_code=status.HTTP_201_CREATED)
def execute_plan(
    plan_id: str,
    sync: Optional[bool] = Query(
        default=None,
        description="Run pipeline synchronously when true, or asynchronously via Celery when USE_CELERY_BROKER=true and omitted",
    ),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Execute Migration Plan (PRD Section 5.1 & 12.4):
    1. Check Idempotency-Key
    2. Block duplicate execution if an active job already exists for this plan or actively running on the same source
    3. Create MigrationJob + 16 JobSteps + OutboxEvent in a single PostgreSQL transaction
    4. Dispatch OutboxEvent to Worker (async Celery in Docker/Prod, sync in local tests)
    """
    endpoint_sig = f"POST /api/v1/migration-plans/{plan_id}/execute"
    cached = check_idempotency_key(db, idempotency_key, endpoint_sig)
    if cached:
        return cached

    plan = db.query(MigrationPlan).filter(MigrationPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Migration plan not found")
    if plan.status == "BLOCKED":
        issues = (plan.precheck_details or {}).get("issues") or ["Plan precheck failed"]
        raise HTTPException(
            status_code=409,
            detail=f"Migration plan '{plan.id}' is BLOCKED by precheck: {'; '.join(issues)}",
        )
    src = db.query(SourceServer).filter(SourceServer.id == plan.source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")

    # Prevent duplicate job creation when this plan already has an active unfinished job
    active_plan_states = {
        JobState.CREATED.value,
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.PAUSED.value,
        JobState.RETRY_WAIT.value,
        JobState.CUTOVER_PENDING.value,
        JobState.CUTOVER_RUNNING.value,
    }
    existing_plan_job = (
        db.query(MigrationJob)
        .filter(
            MigrationJob.plan_id == plan.id,
            MigrationJob.state.in_(active_plan_states),
        )
        .order_by(MigrationJob.created_at.desc())
        .first()
    )
    if existing_plan_job:
        raise HTTPException(
            status_code=409,
            detail=(
                f"이미 진행 중인 마이그레이션 작업이 있습니다 "
                f"(Job={existing_plan_job.id}, 상태={existing_plan_job.state}, 단계={existing_plan_job.current_step}). "
                "기존 작업이 완료되거나 취소된 후 다시 실행해 주세요."
            ),
        )

    # Also prevent concurrent active streaming jobs on the same physical source server
    actively_running_states = {
        JobState.QUEUED.value,
        JobState.PREFLIGHT.value,
        JobState.RUNNING.value,
        JobState.CUTOVER_RUNNING.value,
    }
    existing_source_job = (
        db.query(MigrationJob)
        .filter(
            MigrationJob.source_id == src.id,
            MigrationJob.state.in_(actively_running_states),
        )
        .order_by(MigrationJob.created_at.desc())
        .first()
    )
    if existing_source_job:
        raise HTTPException(
            status_code=409,
            detail=(
                f"원본 서버({src.hostname})에서 이미 다른 작업({existing_source_job.id}, 상태={existing_source_job.state})이 "
                "실행 중입니다. 완료 또는 취소 후 실행해 주세요."
            ),
        )

    job_id = f"job-{uuid.uuid4().hex[:8]}"
    trace_id = f"trc-{uuid.uuid4().hex[:10]}"
    now = utc_now_iso()

    job = MigrationJob(
        id=job_id,
        plan_id=plan.id,
        plan_version=plan.version or 1,
        plan_hash=plan.spec_hash or "",
        source_id=src.id,
        state=JobState.QUEUED.value,
        current_step=ORDERED_JOB_STEPS[0],
        progress=0.0,
        rollback_policy=(plan.replication_policy or {}).get("rollback_policy", "READ_ONLY_UNTIL_VALIDATED"),
        trace_id=trace_id,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    first_step_id = ""
    for idx, st_type in enumerate(ORDERED_JOB_STEPS):
        st_id = f"stp-{job_id[-6:]}-{idx+1:02d}"
        if idx == 0:
            first_step_id = st_id
        db.add(
            JobStep(
                id=st_id,
                job_id=job.id,
                step_order=idx + 1,
                step_type=st_type,
                status="PENDING",
                progress=0.0,
            )
        )

    # Create OutboxEvent in the SAME transaction (PRD Section 5.1 Transactional Outbox)
    outbox = create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id=first_step_id,
        task_type="initial_copy_pipeline",
        idempotency_key=idempotency_key or f"{job.id}-pipeline-01",
        trace_id=trace_id,
        config_ref=f"plan-ref://{plan.id}",
    )

    record_job_event(db, job.id, "JOB_CREATED_AND_QUEUED", JobState.CREATED.value, JobState.QUEUED.value, ORDERED_JOB_STEPS[0])
    record_job_log(
        db,
        job_id=job.id,
        step_id=ORDERED_JOB_STEPS[0],
        source_id=src.id,
        component="control-plane",
        event_code="OUTBOX_EVENT_ENQUEUED",
        message=f"Job {job.id} created with Transactional Outbox event {outbox.id} (trace_id={trace_id}).",
        trace_id=trace_id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="MIGRATION_JOB_EXECUTE",
        resource=f"/api/v1/jobs/{job.id}",
        details={"plan_id": plan.id, "source_id": src.id, "outbox_id": outbox.id},
    )
    plan.status = "EXECUTING"
    db.commit()

    # Dispatch Outbox Event to Worker (async via Celery when USE_CELERY_BROKER=true unless sync=true explicitly)
    run_sync = sync if sync is not None else (not settings.use_celery_broker)
    dispatch_pending_outbox_events(db, run_synchronously=run_sync)

    db.expire_all()
    refreshed_job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    response_payload = {
        "job_id": refreshed_job.id,
        "plan_id": refreshed_job.plan_id,
        "source_id": refreshed_job.source_id,
        "state": refreshed_job.state,
        "current_step": refreshed_job.current_step,
        "progress": refreshed_job.progress,
        "outbox_event_id": outbox.id,
        "trace_id": refreshed_job.trace_id,
        "created_at": refreshed_job.created_at,
    }
    save_idempotency_key(db, idempotency_key, endpoint_sig, job_id, response_payload)
    db.commit()
    return response_payload

