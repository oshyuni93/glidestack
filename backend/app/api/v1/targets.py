import json
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    DiskImage,
    MigrationJob,
    MigrationPlan,
    SourceServer,
    TargetVM,
    ValidationResult,
    utc_now_iso,
)
from app.schemas.api_schemas import ImageRegisterRequest, VMCreateRequest
from app.services.audit import record_audit_log
from app.services.runtime_settings import load_runtime_settings_from_db
from app.worker.harvester.client import HarvesterAdapter

router = APIRouter(prefix="/targets", tags=["Target Images & VMs"])


def _serialize_image(img: DiskImage) -> dict:
    return {
        "id": img.id,
        "job_id": img.job_id,
        "disk_id": img.disk_id,
        "generation": img.generation or 1,
        "image_stage": img.image_stage or "test",
        "adaptation_id": img.adaptation_id or "",
        "source_format": img.source_format,
        "format": img.format,
        "staging_path": img.staging_path,
        "staging_url": img.staging_url,
        "virtual_size_bytes": img.virtual_size_bytes,
        "actual_size_bytes": img.actual_size_bytes,
        "checksum": img.checksum,
        "qemu_check_status": img.qemu_check_status,
        "harvester_image_name": img.harvester_image_name,
        "harvester_namespace": img.harvester_namespace,
        "harvester_status": img.harvester_status,
        "harvester_manifest": img.harvester_manifest or {},
        "created_at": img.created_at,
    }


def _serialize_vm(vm: TargetVM) -> dict:
    return {
        "id": vm.id,
        "job_id": vm.job_id,
        "source_id": vm.source_id,
        "vm_stage": vm.vm_stage or "test",
        "storage_class": vm.storage_class or "harvester-longhorn",
        "namespace": vm.namespace,
        "vm_name": vm.vm_name,
        "vm_uid": vm.vm_uid,
        "cpu_cores": vm.cpu_cores,
        "memory_gib": vm.memory_gib,
        "firmware": vm.firmware,
        "disk_bus": vm.disk_bus,
        "nic_model": vm.nic_model,
        "run_strategy": vm.run_strategy,
        "network_isolated": vm.network_isolated,
        "status": vm.status,
        "ip_address": vm.ip_address,
        "production_writes_started_at": vm.production_writes_started_at or "",
        "manifest_yaml": vm.manifest_yaml,
        "created_at": vm.created_at,
    }


def _resolve_job_cluster_id(db: Session, job_id: Optional[str]) -> Optional[str]:
    if not job_id:
        return None
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        return None
    plan = db.query(MigrationPlan).filter(MigrationPlan.id == job.plan_id).first()
    if not plan:
        return None
    return (plan.target_config or {}).get("cluster_id")


@router.get("/harvester/preflight")
def harvester_preflight(
    namespace: Optional[str] = Query(default=None),
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """PRD v1.2 Section 8: Verify Infinitystack v1.8.2 API connectivity and CRD access."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.preflight_check(namespace=namespace or harvester.default_namespace)


@router.get("/harvester/capabilities")
def harvester_capabilities(
    namespace: Optional[str] = Query(default=None),
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Detailed Design v1.1 Section 10.1: Infinitystack cluster CRD/StorageClass/Network capability profile."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.get_capability_profile(namespace=namespace or harvester.default_namespace)


@router.get("/harvester/namespaces")
def list_harvester_namespaces(
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """List all Infinitystack Harvester namespaces with 'default' prioritized first."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.list_namespaces()


@router.get("/harvester/storage-classes")
def list_harvester_storage_classes(
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """List selectable Infinitystack StorageClasses with default StorageClass first."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.list_storage_classes()


@router.get("/harvester/networks")
def list_harvester_networks(
    namespace: str = "",
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """List available Infinitystack Harvester networks (Multus NADs + Management Network)."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.list_networks(namespace=namespace or None)


@router.get("/harvester/ssh-keys")
def list_harvester_ssh_keys(
    namespace: str = "",
    cluster_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """List available Infinitystack Harvester SSH KeyPairs (`harvesterhci.io/v1beta1` KeyPair)."""
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=cluster_id)
    return harvester.list_ssh_keys(namespace=namespace or None)


@router.get("/images")
def list_images(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    imgs = db.query(DiskImage).order_by(DiskImage.created_at.desc()).all()
    return [_serialize_image(i) for i in imgs]


@router.get("/images/{image_id}")
def get_image(
    image_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    img = db.query(DiskImage).filter(DiskImage.id == image_id).first()
    if not img:
        raise HTTPException(status_code=404, detail="Disk image not found")
    return _serialize_image(img)


@router.post("/images", status_code=status.HTTP_201_CREATED)
def register_image_in_harvester(
    req: ImageRegisterRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    img = db.query(DiskImage).filter(DiskImage.id == req.disk_image_id).first()
    if not img:
        raise HTTPException(status_code=404, detail="Disk image not found")
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=_resolve_job_cluster_id(db, img.job_id or req.job_id))
    image_name = req.display_name or img.harvester_image_name or f"p2v-img-{img.id}"
    reg = harvester.register_virtual_machine_image(
        image_name=image_name,
        namespace=req.namespace,
        staging_url=img.staging_url,
        checksum=img.checksum,
        job_id=img.job_id or "",
        disk_id=img.disk_id or "",
        image_stage=img.image_stage or "test",
        local_file_path=img.staging_path or "",
    )
    img.harvester_image_name = image_name
    img.harvester_namespace = req.namespace
    img.harvester_status = reg["status"]
    img.harvester_manifest = reg["manifest"]

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="HARVESTER_IMAGE_REGISTER",
        resource=f"/api/v1/targets/images/{img.id}",
        details={"harvester_image_name": image_name, "namespace": req.namespace, "checksum": img.checksum},
    )
    db.commit()
    return _serialize_image(img)


@router.get("/vms")
def list_target_vms(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    vms = db.query(TargetVM).order_by(TargetVM.created_at.desc()).all()
    return [_serialize_vm(v) for v in vms]


@router.get("/vms/{vm_id}")
def get_target_vm(
    vm_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    vm = db.query(TargetVM).filter(TargetVM.id == vm_id).first()
    if not vm:
        raise HTTPException(status_code=404, detail="Target VM not found")
    validations = db.query(ValidationResult).filter(ValidationResult.job_id == vm.job_id).all()
    res = _serialize_vm(vm)
    res["validations"] = [
        {
            "id": v.id,
            "test_type": v.test_type,
            "result": v.result,
            "details": v.details,
            "checked_at": v.checked_at,
        }
        for v in validations
    ]
    return res


@router.post("/vms", status_code=status.HTTP_201_CREATED)
def create_target_vm(
    req: VMCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    existing = db.query(TargetVM).filter(TargetVM.vm_name == req.vm_name).first()
    if existing:
        return _serialize_vm(existing)

    images = db.query(DiskImage).filter(DiskImage.job_id == req.job_id).all()
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=_resolve_job_cluster_id(db, req.job_id))
    prov = harvester.provision_virtual_machine(
        vm_name=req.vm_name,
        namespace=req.namespace,
        cpu_cores=req.cpu_cores,
        memory_gib=req.memory_gib,
        firmware=req.firmware,
        disk_bus=req.disk_bus,
        nic_model=req.nic_model,
        os_type="Linux",
        image_names=[i.harvester_image_name for i in images] or [f"{req.vm_name}-rootdisk"],
        network_isolated=req.isolated_boot,
    )
    vm = TargetVM(
        id=f"tvm-{uuid.uuid4().hex[:10]}",
        job_id=req.job_id,
        source_id="",
        namespace=req.namespace,
        vm_name=req.vm_name,
        vm_uid=prov["vm_uid"],
        cpu_cores=req.cpu_cores,
        memory_gib=req.memory_gib,
        firmware=req.firmware,
        disk_bus=req.disk_bus,
        nic_model=req.nic_model,
        run_strategy="RerunOnFailure",
        network_isolated=req.isolated_boot,
        status=prov["status"],
        ip_address=prov["ip_address"],
        manifest_yaml=json.dumps(prov["manifest"], indent=2),
        created_at=utc_now_iso(),
    )
    db.add(vm)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="HARVESTER_VM_CREATE",
        resource=f"/api/v1/targets/vms/{vm.id}",
        details={"vm_name": req.vm_name, "namespace": req.namespace},
    )
    db.commit()
    return _serialize_vm(vm)


@router.post("/vms/{vm_id}/validate")
def validate_vm(
    vm_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    vm = db.query(TargetVM).filter(TargetVM.id == vm_id).first()
    if not vm:
        raise HTTPException(status_code=404, detail="Target VM not found")
    src = db.query(SourceServer).filter(SourceServer.id == vm.source_id).first()
    load_runtime_settings_from_db(db)
    harvester = HarvesterAdapter.for_cluster(db, cluster_id=_resolve_job_cluster_id(db, vm.job_id))
    val_items = harvester.validate_target_vm(
        vm_name=vm.vm_name,
        os_type=src.os_type if src else "Linux",
        firmware=vm.firmware,
        partition_style=src.partition_style if src else "GPT",
        checksum=uuid.uuid4().hex,
    )
    db.query(ValidationResult).filter(ValidationResult.job_id == vm.job_id).delete()
    db.flush()
    created_vals = []
    for v in val_items:
        vr = ValidationResult(
            id=f"val-{uuid.uuid4().hex[:10]}",
            job_id=vm.job_id,
            vm_id=vm.id,
            test_type=v["test_type"],
            result=v["result"],
            details=v["details"],
            metrics={"verified_in_isolated_network": vm.network_isolated},
            checked_at=utc_now_iso(),
        )
        db.add(vr)
        created_vals.append(
            {
                "id": vr.id,
                "test_type": vr.test_type,
                "result": vr.result,
                "details": vr.details,
                "checked_at": vr.checked_at,
            }
        )
    if vm.status == "RUNNING_ISOLATED":
        vm.status = "VALIDATED"
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="TARGET_VM_VALIDATE",
        resource=f"/api/v1/targets/vms/{vm.id}/validate",
        details={"vm_name": vm.vm_name, "checks_passed": len(created_vals)},
    )
    db.commit()
    return {"vm": _serialize_vm(vm), "validations": created_vals}

