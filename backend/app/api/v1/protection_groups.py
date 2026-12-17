import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v1.migration_plans import precheck_plan
from app.core.database import get_db
from app.core.security import (
    ROLE_ADMIN,
    ROLE_CUTOVER_OPERATOR,
    ROLE_MIGRATION_OPERATOR,
    CurrentUserContext,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    DiskImage,
    JobState,
    MigrationJob,
    MigrationPlan,
    ProtectionGroup,
    ProtectionGroupMember,
    SourceServer,
    TargetVM,
    utc_now_iso,
)
from app.services.audit import record_audit_log
from app.services.protection_group_runner import (
    advance_protection_group,
    sync_protection_group_state,
)
from app.services.worker_lease import cleanup_job_staging_directory
from app.worker.harvester.client import HarvesterAdapter

router = APIRouter(prefix="/protection-groups", tags=["Protection Groups (Wave)"])


class GroupMemberInput(BaseModel):
    plan_id: str
    boot_order: int = Field(default=1, ge=1, le=99)


class ProtectionGroupCreateRequest(BaseModel):
    name: str
    description: str = ""
    max_concurrency: int = Field(default=2, ge=1, le=5)
    on_failure_policy: str = "PAUSE_ON_FAILURE"  # PAUSE_ON_FAILURE | CONTINUE_OTHERS
    members: List[GroupMemberInput] = Field(default_factory=list)


class ProtectionGroupUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=5)
    on_failure_policy: Optional[str] = None
    members: Optional[List[GroupMemberInput]] = None


def _serialize_group(db: Session, group: ProtectionGroup) -> Dict[str, Any]:
    members = sync_protection_group_state(db, group)
    plan_ids = [m.plan_id for m in members]
    plans_by_id = {
        p.id: p
        for p in (db.query(MigrationPlan).filter(MigrationPlan.id.in_(plan_ids)).all() if plan_ids else [])
    }
    src_ids = list({m.source_id for m in members})
    srcs_by_id = {
        s.id: s
        for s in (db.query(SourceServer).filter(SourceServer.id.in_(src_ids)).all() if src_ids else [])
    }
    job_ids = [m.latest_job_id for m in members if m.latest_job_id]
    jobs_by_id = {
        j.id: j
        for j in (db.query(MigrationJob).filter(MigrationJob.id.in_(job_ids)).all() if job_ids else [])
    }

    member_items: List[Dict[str, Any]] = []
    progress_sum = 0.0
    for m in members:
        p = plans_by_id.get(m.plan_id)
        s = srcs_by_id.get(m.source_id)
        j = jobs_by_id.get(m.latest_job_id) if m.latest_job_id else None
        pct = float(j.progress or 0.0) if j else (100.0 if m.member_state == "COMPLETED" else 0.0)
        progress_sum += pct
        member_items.append(
            {
                "id": m.id,
                "plan_id": m.plan_id,
                "plan_name": p.name if p else m.plan_id,
                "plan_status": p.status if p else "UNKNOWN",
                "precheck_status": p.precheck_status if p else "PENDING",
                "vm_name": (p.target_config or {}).get("vm_name", "") if p else "",
                "source_id": m.source_id,
                "hostname": s.hostname if s else m.source_id,
                "os_type": s.os_type if s else "",
                "address": s.address if s else "",
                "boot_order": int(m.boot_order or 1),
                "member_state": m.member_state,
                "latest_job_id": m.latest_job_id or "",
                "job_state": j.state if j else "",
                "job_step": j.current_step if j else "",
                "job_progress": round(pct, 1),
                "error_summary": m.error_summary or "",
            }
        )

    avg_progress = round(progress_sum / max(1, len(member_items)), 1) if member_items else 0.0
    return {
        "id": group.id,
        "name": group.name,
        "description": group.description or "",
        "max_concurrency": int(group.max_concurrency or 2),
        "on_failure_policy": group.on_failure_policy or "PAUSE_ON_FAILURE",
        "state": group.state,
        "progress": avg_progress,
        "member_count": len(member_items),
        "members": member_items,
        "created_by": group.created_by,
        "created_at": group.created_at,
        "updated_at": group.updated_at,
    }


@router.get("")
def list_protection_groups(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    groups = db.query(ProtectionGroup).order_by(ProtectionGroup.created_at.desc()).all()
    out = [_serialize_group(db, g) for g in groups]
    db.commit()
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_protection_group(
    req: ProtectionGroupCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    name_clean = req.name.strip()
    if not name_clean:
        raise HTTPException(status_code=400, detail="보호그룹 이름을 입력하세요.")
    if db.query(ProtectionGroup).filter(ProtectionGroup.name == name_clean).first():
        raise HTTPException(status_code=409, detail=f"보호그룹 '{name_clean}'이(가) 이미 존재합니다.")

    policy = req.on_failure_policy if req.on_failure_policy in ("PAUSE_ON_FAILURE", "CONTINUE_OTHERS") else "PAUSE_ON_FAILURE"
    now = utc_now_iso()
    group = ProtectionGroup(
        id=f"pg-{uuid.uuid4().hex[:8]}",
        name=name_clean,
        description=req.description.strip(),
        max_concurrency=req.max_concurrency,
        on_failure_policy=policy,
        state="DRAFT",
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(group)
    db.flush()

    seen_plans = set()
    for mi in req.members:
        if mi.plan_id in seen_plans:
            continue
        plan = db.query(MigrationPlan).filter(MigrationPlan.id == mi.plan_id).first()
        if not plan:
            raise HTTPException(status_code=404, detail=f"Plan '{mi.plan_id}'을(를) 찾을 수 없습니다.")
        seen_plans.add(mi.plan_id)
        db.add(
            ProtectionGroupMember(
                id=f"pgm-{uuid.uuid4().hex[:8]}",
                group_id=group.id,
                plan_id=plan.id,
                source_id=plan.source_id,
                boot_order=mi.boot_order,
                member_state="PENDING",
                created_at=now,
                updated_at=now,
            )
        )

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="PROTECTION_GROUP_CREATE",
        resource=f"/api/v1/protection-groups/{group.id}",
        details={"name": group.name, "max_concurrency": group.max_concurrency, "member_count": len(seen_plans)},
    )
    db.commit()
    return _serialize_group(db, group)


@router.patch("/{group_id}")
def update_protection_group(
    group_id: str,
    req: ProtectionGroupUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    if req.name is not None and req.name.strip():
        new_name = req.name.strip()
        dup = db.query(ProtectionGroup).filter(ProtectionGroup.name == new_name, ProtectionGroup.id != group_id).first()
        if dup:
            raise HTTPException(status_code=409, detail=f"보호그룹 '{new_name}'이(가) 이미 존재합니다.")
        group.name = new_name
    if req.description is not None:
        group.description = req.description.strip()
    if req.max_concurrency is not None:
        group.max_concurrency = req.max_concurrency
    if req.on_failure_policy in ("PAUSE_ON_FAILURE", "CONTINUE_OTHERS"):
        group.on_failure_policy = req.on_failure_policy

    if req.members is not None:
        if group.state == "RUNNING":
            raise HTTPException(status_code=409, detail="실행 중인 보호그룹의 멤버 목록은 수정할 수 없습니다. 먼저 일시 중지하세요.")
        existing_by_plan = {
            m.plan_id: m
            for m in db.query(ProtectionGroupMember).filter(ProtectionGroupMember.group_id == group_id).all()
        }
        new_plan_ids = set()
        now = utc_now_iso()
        for mi in req.members:
            if mi.plan_id in new_plan_ids:
                continue
            plan = db.query(MigrationPlan).filter(MigrationPlan.id == mi.plan_id).first()
            if not plan:
                raise HTTPException(status_code=404, detail=f"Plan '{mi.plan_id}'을(를) 찾을 수 없습니다.")
            new_plan_ids.add(mi.plan_id)
            if mi.plan_id in existing_by_plan:
                existing_by_plan[mi.plan_id].boot_order = mi.boot_order
                existing_by_plan[mi.plan_id].updated_at = now
            else:
                db.add(
                    ProtectionGroupMember(
                        id=f"pgm-{uuid.uuid4().hex[:8]}",
                        group_id=group.id,
                        plan_id=plan.id,
                        source_id=plan.source_id,
                        boot_order=mi.boot_order,
                        member_state="PENDING",
                        created_at=now,
                        updated_at=now,
                    )
                )
        for pid, old_m in existing_by_plan.items():
            if pid not in new_plan_ids:
                db.delete(old_m)

    group.updated_at = utc_now_iso()
    db.commit()
    return _serialize_group(db, group)


@router.delete("/{group_id}")
def delete_protection_group(
    group_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    sync_protection_group_state(db, group)
    if group.state == "RUNNING":
        raise HTTPException(status_code=409, detail="실행 중인 보호그룹은 삭제할 수 없습니다.")
    db.delete(group)
    db.commit()
    return {"deleted": True, "group_id": group_id}


@router.post("/{group_id}/precheck")
def precheck_protection_group(
    group_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    members = (
        db.query(ProtectionGroupMember)
        .filter(ProtectionGroupMember.group_id == group_id)
        .order_by(ProtectionGroupMember.boot_order.asc())
        .all()
    )
    if not members:
        raise HTTPException(status_code=400, detail="보호그룹에 등록된 Plan 멤버가 없습니다.")

    passed = 0
    warnings = 0
    blocked = 0
    for m in members:
        res = precheck_plan(m.plan_id, db=db, user=user)
        if res["status"] == "BLOCKED":
            blocked += 1
        elif res["precheck_status"] == "WARNING":
            warnings += 1
            passed += 1
        else:
            passed += 1

    if blocked == 0 and group.state == "DRAFT":
        group.state = "READY"
        group.updated_at = utc_now_iso()
    db.commit()
    return {
        "group": _serialize_group(db, group),
        "summary": {"total": len(members), "validated": passed, "warnings": warnings, "blocked": blocked},
    }


@router.post("/{group_id}/execute")
def execute_protection_group(
    group_id: str,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    members = db.query(ProtectionGroupMember).filter(ProtectionGroupMember.group_id == group_id).all()
    if not members:
        raise HTTPException(status_code=400, detail="실행할 멤버 Plan이 없습니다.")

    # Reset previously FAILED members to PENDING on explicit re-execution so operator can continue
    for m in members:
        if m.member_state == "FAILED":
            m.member_state = "PENDING"
            m.latest_job_id = ""
            m.error_summary = ""
            m.updated_at = utc_now_iso()

    group.state = "RUNNING"
    group.updated_at = utc_now_iso()
    db.commit()

    adv = advance_protection_group(db, group.id, triggered_by=f"user:{user.username}", sync=sync)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="PROTECTION_GROUP_EXECUTE",
        resource=f"/api/v1/protection-groups/{group_id}/execute",
        details={"dispatched_count": len(adv.get("dispatched") or []), "state": adv.get("state")},
    )
    db.commit()
    return {"dispatch": adv, "group": _serialize_group(db, group)}


@router.post("/{group_id}/pause")
def pause_protection_group(
    group_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    group.state = "PAUSED"
    group.updated_at = utc_now_iso()
    db.commit()
    return _serialize_group(db, group)


@router.post("/{group_id}/resume")
def resume_protection_group(
    group_id: str,
    sync: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")
    group.state = "RUNNING"
    group.updated_at = utc_now_iso()
    db.commit()
    adv = advance_protection_group(db, group.id, triggered_by=f"resume:{user.username}", sync=sync)
    return {"dispatch": adv, "group": _serialize_group(db, group)}


@router.post("/{group_id}/test-cleanup")
def cleanup_protection_group_test_resources(
    group_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR, ROLE_CUTOVER_OPERATOR)),
):
    """
    One-click Drill / Test Migration cleanup for a Protection Group:
    Removes isolated test-stage Harvester VMs, test images, and staging files for non-production members.
    Never touches PRODUCTION_ACTIVE VMs.
    """
    group = db.query(ProtectionGroup).filter(ProtectionGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="보호그룹을 찾을 수 없습니다.")

    members = sync_protection_group_state(db, group)
    cleaned_vms: List[str] = []
    cleaned_images: List[str] = []
    freed_staging_bytes = 0

    for m in members:
        if not m.latest_job_id or m.member_state == "COMPLETED":
            continue
        job = db.query(MigrationJob).filter(MigrationJob.id == m.latest_job_id).first()
        if not job or job.state in (JobState.RUNNING.value, JobState.CUTOVER_RUNNING.value):
            continue
        plan = db.query(MigrationPlan).filter(MigrationPlan.id == m.plan_id).first()
        cluster_id = (plan.target_config or {}).get("cluster_id") if plan else None
        harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)

        vms = db.query(TargetVM).filter(TargetVM.job_id == job.id).all()
        for vm in vms:
            if vm.status == "PRODUCTION_ACTIVE" or vm.vm_stage == "final":
                continue
            try:
                harvester.delete_virtual_machine(vm.vm_name, vm.namespace or "default", job_id=job.id)
                cleaned_vms.append(vm.vm_name)
                db.delete(vm)
            except Exception:
                pass

        imgs = db.query(DiskImage).filter(DiskImage.job_id == job.id, DiskImage.image_stage == "test").all()
        for img in imgs:
            if img.harvester_image_name:
                try:
                    harvester.delete_virtual_machine_image(
                        img.harvester_image_name,
                        img.harvester_namespace or "default",
                        job_id=job.id,
                    )
                    cleaned_images.append(img.harvester_image_name)
                except Exception:
                    pass
            db.delete(img)

        freed_staging_bytes += cleanup_job_staging_directory(job.id)
        m.member_state = "PENDING"
        m.latest_job_id = ""
        m.error_summary = ""
        m.updated_at = utc_now_iso()

    group.state = "READY"
    group.updated_at = utc_now_iso()
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="PROTECTION_GROUP_TEST_CLEANUP",
        resource=f"/api/v1/protection-groups/{group_id}/test-cleanup",
        details={
            "cleaned_vms": cleaned_vms,
            "cleaned_images": cleaned_images,
            "freed_staging_bytes": freed_staging_bytes,
        },
    )
    db.commit()
    return {
        "group_id": group_id,
        "cleaned_vms": cleaned_vms,
        "cleaned_images": cleaned_images,
        "freed_staging_bytes": freed_staging_bytes,
        "group": _serialize_group(db, group),
    }
