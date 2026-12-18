import ipaddress
import math
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v1.migration_plans import compute_plan_spec_hash, precheck_plan
from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    CurrentUserContext,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    MappingProfile,
    MigrationPlan,
    ProtectionGroup,
    ProtectionGroupMember,
    SourceDisk,
    SourceServer,
    utc_now_iso,
)
from app.services.audit import record_audit_log
from app.worker.conversion.disk_shrink import compute_disk_shrink_plan
from app.worker.harvester.client import sanitize_k8s_name

router = APIRouter(prefix="/mapping-profiles", tags=["Mapping Profiles & Bulk Plan"])


def _serialize_profile(p: MappingProfile) -> Dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description or "",
        "cluster_id": p.cluster_id,
        "namespace": p.namespace,
        "storage_class": p.storage_class,
        "network_name": p.network_name,
        "subnet_network_map": p.subnet_network_map or {},
        "nic_model": p.nic_model,
        "disk_bus": p.disk_bus,
        "virtio_container_disk_image": p.virtio_container_disk_image or "",
        "ssh_key_names": list(p.ssh_key_names or []),
        "cutover_mode": p.cutover_mode,
        "incremental_copy": p.incremental_copy,
        "replication_mode": p.replication_mode,
        "per_disk_streaming": bool(p.per_disk_streaming),
        "max_vm_volume_gib": int(p.max_vm_volume_gib or 500),
        "vm_name_prefix": p.vm_name_prefix or "",
        "vm_name_suffix": p.vm_name_suffix or "",
        "created_by": p.created_by,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
    }


def resolve_network_for_source(profile: MappingProfile, source: SourceServer) -> str:
    """Resolve target Harvester network using optional CIDR/prefix subnet_network_map, falling back to profile.network_name."""
    subnet_map = profile.subnet_network_map or {}
    src_addr = (source.address or "").strip()
    if src_addr and subnet_map:
        try:
            ip_obj = ipaddress.ip_address(src_addr)
            for pattern, net_name in subnet_map.items():
                pat = str(pattern or "").strip()
                if not pat or not net_name:
                    continue
                if "/" in pat:
                    try:
                        if ip_obj in ipaddress.ip_network(pat, strict=False):
                            return str(net_name).strip()
                    except ValueError:
                        continue
                elif src_addr.startswith(pat):
                    return str(net_name).strip()
        except ValueError:
            for pattern, net_name in subnet_map.items():
                if pattern and net_name and src_addr.startswith(str(pattern).strip()):
                    return str(net_name).strip()
    return profile.network_name or "management"


class MappingProfileCreateRequest(BaseModel):
    name: str
    description: str = ""
    cluster_id: str = "infinitystack-local"
    namespace: str = "default"
    storage_class: str = "harvester-longhorn"
    network_name: str = "management"
    subnet_network_map: Dict[str, str] = Field(default_factory=dict)
    nic_model: str = "virtio"
    disk_bus: str = "virtio"
    virtio_container_disk_image: str = "registry.suse.com/suse/vmdp/vmdp:2.5.5"
    ssh_key_names: List[str] = Field(default_factory=list)
    cutover_mode: str = "direct"
    incremental_copy: str = "disabled"
    replication_mode: str = "auto"
    per_disk_streaming: bool = True
    max_vm_volume_gib: int = Field(default=500, ge=20, le=4096)
    vm_name_prefix: str = ""
    vm_name_suffix: str = "-vm"


class MappingProfileUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    cluster_id: Optional[str] = None
    namespace: Optional[str] = None
    storage_class: Optional[str] = None
    network_name: Optional[str] = None
    subnet_network_map: Optional[Dict[str, str]] = None
    nic_model: Optional[str] = None
    disk_bus: Optional[str] = None
    virtio_container_disk_image: Optional[str] = None
    ssh_key_names: Optional[List[str]] = None
    cutover_mode: Optional[str] = None
    incremental_copy: Optional[str] = None
    replication_mode: Optional[str] = None
    per_disk_streaming: Optional[bool] = None
    max_vm_volume_gib: Optional[int] = Field(default=None, ge=20, le=4096)
    vm_name_prefix: Optional[str] = None
    vm_name_suffix: Optional[str] = None


class BulkPlanCreateRequest(BaseModel):
    profile_id: str
    source_ids: List[str] = Field(min_length=1, max_length=250)
    auto_precheck: bool = True
    skip_existing_source: bool = True
    protection_group_id: Optional[str] = None
    new_protection_group_name: Optional[str] = None
    boot_order: int = Field(default=1, ge=1, le=99)


@router.get("")
def list_mapping_profiles(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    rows = db.query(MappingProfile).order_by(MappingProfile.created_at.desc()).all()
    return [_serialize_profile(r) for r in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_mapping_profile(
    req: MappingProfileCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    name_clean = req.name.strip()
    if not name_clean:
        raise HTTPException(status_code=400, detail="매핑 프로파일 이름을 입력하세요.")
    dup = db.query(MappingProfile).filter(MappingProfile.name == name_clean).first()
    if dup:
        raise HTTPException(status_code=409, detail=f"매핑 프로파일 '{name_clean}'이(가) 이미 존재합니다.")

    now = utc_now_iso()
    prof = MappingProfile(
        id=f"mprof-{uuid.uuid4().hex[:8]}",
        name=name_clean,
        description=req.description.strip(),
        cluster_id=req.cluster_id or "infinitystack-local",
        namespace=req.namespace or "default",
        storage_class=req.storage_class or settings.default_storage_class,
        network_name=req.network_name or "management",
        subnet_network_map=dict(req.subnet_network_map or {}),
        nic_model=req.nic_model or "virtio",
        disk_bus=req.disk_bus or "virtio",
        virtio_container_disk_image=(req.virtio_container_disk_image or "").strip(),
        ssh_key_names=list(req.ssh_key_names or []),
        cutover_mode="two_stage" if req.cutover_mode == "two_stage" else "direct",
        incremental_copy=req.incremental_copy if req.incremental_copy in ("disabled", "optional", "required") else "disabled",
        replication_mode=req.replication_mode if req.replication_mode in ("auto", "cbt", "hash_delta", "full_recopy") else "auto",
        per_disk_streaming=bool(req.per_disk_streaming),
        max_vm_volume_gib=int(req.max_vm_volume_gib or 500),
        vm_name_prefix=(req.vm_name_prefix or "").strip(),
        vm_name_suffix=(req.vm_name_suffix or "").strip(),
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(prof)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="MAPPING_PROFILE_CREATE",
        resource=f"/api/v1/mapping-profiles/{prof.id}",
        details={"name": prof.name, "cluster_id": prof.cluster_id, "network_name": prof.network_name},
    )
    db.commit()
    return _serialize_profile(prof)


@router.patch("/{profile_id}")
def update_mapping_profile(
    profile_id: str,
    req: MappingProfileUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    prof = db.query(MappingProfile).filter(MappingProfile.id == profile_id).first()
    if not prof:
        raise HTTPException(status_code=404, detail="매핑 프로파일을 찾을 수 없습니다.")
    data = req.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        new_name = data["name"].strip()
        dup = db.query(MappingProfile).filter(MappingProfile.name == new_name, MappingProfile.id != profile_id).first()
        if dup:
            raise HTTPException(status_code=409, detail=f"매핑 프로파일 '{new_name}'이(가) 이미 존재합니다.")
        prof.name = new_name
    for field in (
        "description",
        "cluster_id",
        "namespace",
        "storage_class",
        "network_name",
        "subnet_network_map",
        "nic_model",
        "disk_bus",
        "virtio_container_disk_image",
        "ssh_key_names",
        "cutover_mode",
        "incremental_copy",
        "replication_mode",
        "per_disk_streaming",
        "max_vm_volume_gib",
        "vm_name_prefix",
        "vm_name_suffix",
    ):
        if field in data and data[field] is not None:
            setattr(prof, field, data[field])
    prof.updated_at = utc_now_iso()
    db.commit()
    return _serialize_profile(prof)


@router.delete("/{profile_id}")
def delete_mapping_profile(
    profile_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    prof = db.query(MappingProfile).filter(MappingProfile.id == profile_id).first()
    if not prof:
        raise HTTPException(status_code=404, detail="매핑 프로파일을 찾을 수 없습니다.")
    db.delete(prof)
    db.commit()
    return {"deleted": True, "profile_id": profile_id}


@router.post("/bulk-plans", status_code=status.HTTP_201_CREATED)
def bulk_create_migration_plans(
    req: BulkPlanCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Bulk-generate Migration Plans for up to 250 source servers from a MappingProfile,
    auto-applying BIOS/UEFI preservation, Subnet->Network mapping, <=500 GiB volume capping,
    RFC 1123 VM naming, optional Precheck, and optional Protection Group enrollment.
    """
    prof = db.query(MappingProfile).filter(MappingProfile.id == req.profile_id).first()
    if not prof:
        raise HTTPException(status_code=404, detail="선택한 매핑 프로파일을 찾을 수 없습니다.")

    # Resolve or create optional Protection Group
    target_group: Optional[ProtectionGroup] = None
    if req.protection_group_id:
        target_group = db.query(ProtectionGroup).filter(ProtectionGroup.id == req.protection_group_id).first()
        if not target_group:
            raise HTTPException(status_code=404, detail="지정한 보호그룹을 찾을 수 없습니다.")
    elif (req.new_protection_group_name or "").strip():
        gname = req.new_protection_group_name.strip()
        existing_g = db.query(ProtectionGroup).filter(ProtectionGroup.name == gname).first()
        if existing_g:
            target_group = existing_g
        else:
            now = utc_now_iso()
            target_group = ProtectionGroup(
                id=f"pg-{uuid.uuid4().hex[:8]}",
                name=gname,
                description=f"매핑 프로파일 '{prof.name}'에서 일괄 생성된 보호그룹",
                max_concurrency=2,
                on_failure_policy="PAUSE_ON_FAILURE",
                state="DRAFT",
                created_by=user.username,
                created_at=now,
                updated_at=now,
            )
            db.add(target_group)
            db.flush()

    max_vol_gib = min(int(prof.max_vm_volume_gib or 500), int(settings.max_vm_volume_gib or 500))
    results: List[Dict[str, Any]] = []
    created_count = 0
    validated_count = 0
    warning_count = 0
    blocked_count = 0
    skipped_count = 0

    for sid in dict.fromkeys(req.source_ids):
        src = db.query(SourceServer).filter(SourceServer.id == sid).first()
        if not src:
            skipped_count += 1
            results.append({"source_id": sid, "status": "SKIPPED", "reason": "원본 서버를 찾을 수 없습니다."})
            continue

        if req.skip_existing_source:
            existing_plan = db.query(MigrationPlan).filter(MigrationPlan.source_id == sid).first()
            if existing_plan:
                skipped_count += 1
                if target_group:
                    already_m = (
                        db.query(ProtectionGroupMember)
                        .filter(
                            ProtectionGroupMember.group_id == target_group.id,
                            ProtectionGroupMember.plan_id == existing_plan.id,
                        )
                        .first()
                    )
                    if not already_m:
                        db.add(
                            ProtectionGroupMember(
                                id=f"pgm-{uuid.uuid4().hex[:8]}",
                                group_id=target_group.id,
                                plan_id=existing_plan.id,
                                source_id=src.id,
                                boot_order=req.boot_order,
                                member_state="PENDING",
                                created_at=utc_now_iso(),
                                updated_at=utc_now_iso(),
                            )
                        )
                results.append(
                    {
                        "source_id": sid,
                        "hostname": src.hostname,
                        "plan_id": existing_plan.id,
                        "status": "SKIPPED_EXISTING",
                        "reason": f"기존 Plan('{existing_plan.name}') 존재",
                    }
                )
                continue

        disks = (
            db.query(SourceDisk)
            .filter(SourceDisk.source_id == src.id, SourceDisk.is_internal == True)  # noqa: E712
            .all()
        )
        vol_overrides: Dict[str, int] = {}
        for d in disks:
            sp = compute_disk_shrink_plan(
                disk_id=d.id,
                device=d.device or d.id,
                size_bytes=int(d.size_bytes or 0),
                used_bytes=int(d.used_bytes or 0),
                default_enabled=settings.disk_auto_shrink_enabled,
                default_threshold_gib=settings.disk_auto_shrink_threshold_gib,
                default_headroom_pct=settings.disk_auto_shrink_headroom_pct,
                max_vm_volume_gib=max_vol_gib,
            )
            if sp.should_shrink:
                vol_overrides[d.id] = sp.target_gib

        raw_vm = f"{prof.vm_name_prefix or ''}{src.hostname}{prof.vm_name_suffix or ''}"
        vm_name = sanitize_k8s_name(raw_vm)
        resolved_net = resolve_network_for_source(prof, src)
        cpu = max(1, min(128, int(src.cpu_cores or 4)))
        mem_gib = max(2, min(1024, int(math.ceil((src.memory_bytes or 8 * 1024 ** 3) / (1024 ** 3)))))
        is_win = (src.os_type or "").lower() == "windows"
        is_non_lvm = (src.snapshot_mechanism or "").upper() == "FS_FREEZE"

        target_cfg = {
            "platform": "harvester",
            "cluster_id": prof.cluster_id,
            "namespace": prof.namespace,
            "storage_class": prof.storage_class,
            "vm_name": vm_name,
            "cpu": cpu,
            "memory_gib": mem_gib,
            "firmware": src.firmware_type or "UEFI",
            "disk_bus": prof.disk_bus or "virtio",
            "nic_model": prof.nic_model or "virtio",
            "network_name": resolved_net,
            "ssh_key_names": list(prof.ssh_key_names or []),
        }
        if is_win:
            target_cfg["virtio_container_disk_image"] = prof.virtio_container_disk_image or ""

        disk_pol = {
            "include_internal_disks": True,
            "selected_disk_ids": [d.id for d in disks] if disks else None,
            "target_volume_sizes_gib": vol_overrides or None,
            "per_disk_streaming": bool(prof.per_disk_streaming),
            "auto_shrink_enabled": settings.disk_auto_shrink_enabled,
            "auto_shrink_threshold_gib": settings.disk_auto_shrink_threshold_gib,
            "auto_shrink_headroom_pct": settings.disk_auto_shrink_headroom_pct,
            "auto_shrink_drop_trailing_recovery": settings.disk_auto_shrink_drop_trailing_recovery,
            "format": "qcow2",
        }
        cons_pol = {
            "required_level": "crash-consistent" if is_non_lvm else "filesystem-consistent",
            "allow_crash_consistent": is_non_lvm,
        }
        rep_pol = {
            "initial_copy": True,
            "incremental_copy": prof.incremental_copy or "disabled",
            "replication_mode": prof.replication_mode or "auto",
            "cutover_mode": prof.cutover_mode or "direct",
            "block_size_bytes": settings.hash_delta_block_size,
            "cutover_required": True,
            "rollback_policy": "READ_ONLY_UNTIL_VALIDATED",
            "max_downtime_seconds": 900,
        }

        now = utc_now_iso()
        plan_id = f"pln-{uuid.uuid4().hex[:8]}"
        spec_hash = compute_plan_spec_hash(src.id, target_cfg, disk_pol, cons_pol, rep_pol)
        plan = MigrationPlan(
            id=plan_id,
            name=f"{src.hostname}-{prof.name}"[:155],
            source_id=src.id,
            version=1,
            spec_hash=spec_hash,
            target_config=target_cfg,
            disk_policy=disk_pol,
            consistency_policy=cons_pol,
            replication_policy=rep_pol,
            precheck_status="PENDING",
            precheck_details={},
            status="DRAFT",
            created_by=user.username,
            created_at=now,
            updated_at=now,
        )
        db.add(plan)
        db.flush()
        created_count += 1

        if req.auto_precheck:
            precheck_plan(plan.id, db=db, user=user)
            db.refresh(plan)
            if plan.status == "BLOCKED":
                blocked_count += 1
            elif plan.precheck_status == "WARNING":
                warning_count += 1
                validated_count += 1
            else:
                validated_count += 1

        if target_group:
            db.add(
                ProtectionGroupMember(
                    id=f"pgm-{uuid.uuid4().hex[:8]}",
                    group_id=target_group.id,
                    plan_id=plan.id,
                    source_id=src.id,
                    boot_order=req.boot_order,
                    member_state="PENDING",
                    created_at=now,
                    updated_at=now,
                )
            )

        results.append(
            {
                "source_id": src.id,
                "hostname": src.hostname,
                "plan_id": plan.id,
                "vm_name": vm_name,
                "network_name": resolved_net,
                "firmware": target_cfg["firmware"],
                "precheck_status": plan.precheck_status,
                "status": plan.status,
                "issues": (plan.precheck_details or {}).get("issues") or [],
                "warnings": (plan.precheck_details or {}).get("warnings") or [],
            }
        )

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="BULK_MIGRATION_PLAN_CREATE",
        resource=f"/api/v1/mapping-profiles/{prof.id}/bulk-plans",
        details={
            "profile_name": prof.name,
            "requested": len(req.source_ids),
            "created": created_count,
            "validated": validated_count,
            "blocked": blocked_count,
            "skipped": skipped_count,
            "protection_group_id": target_group.id if target_group else None,
        },
    )
    db.commit()

    return {
        "profile_id": prof.id,
        "profile_name": prof.name,
        "protection_group_id": target_group.id if target_group else None,
        "protection_group_name": target_group.name if target_group else None,
        "summary": {
            "requested": len(req.source_ids),
            "created": created_count,
            "validated": validated_count,
            "warnings": warning_count,
            "blocked": blocked_count,
            "skipped": skipped_count,
        },
        "items": results,
    }
