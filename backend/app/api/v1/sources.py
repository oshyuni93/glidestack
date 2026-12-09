import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    encrypt_secret_payload,
    get_current_user,
    require_roles,
)
from app.models.entities import (
    SourceAgent,
    SourceCredential,
    SourceDisk,
    SourcePartition,
    SourceServer,
    utc_now_iso,
)
from app.schemas.api_schemas import SourceCreateRequest, SourceUpdateRequest
from app.services.audit import record_audit_log
from app.worker.orchestrator import perform_source_discovery

router = APIRouter(prefix="/sources", tags=["Source Servers"])


def _serialize_source(db: Session, src: SourceServer) -> dict:
    disks = db.query(SourceDisk).filter(SourceDisk.source_id == src.id).all()
    internal_disks = [d for d in disks if d.is_internal]
    total_size = sum(d.size_bytes for d in internal_disks)
    agent = (
        db.query(SourceAgent)
        .filter(SourceAgent.source_id == src.id, SourceAgent.status != "REVOKED")
        .first()
    )
    latest_cred = (
        db.query(SourceCredential)
        .filter(SourceCredential.source_id == src.id)
        .order_by(SourceCredential.created_at.desc())
        .first()
    )
    return {
        "id": src.id,
        "hostname": src.hostname,
        "os_type": src.os_type,
        "os_version": src.os_version,
        "address": src.address,
        "port": src.port,
        "connection_method": src.connection_method,
        "auth_type": latest_cred.auth_type if latest_cred else None,
        "username": latest_cred.username if latest_cred else None,
        "has_credential": latest_cred is not None,
        "architecture": src.architecture,
        "cpu_cores": src.cpu_cores,
        "cpu_threads": src.cpu_threads,
        "memory_bytes": src.memory_bytes,
        "firmware_type": src.firmware_type,
        "partition_style": src.partition_style,
        "bootloader": src.bootloader,
        "support_grade": src.support_grade,
        "cbt_capable": src.cbt_capable,
        "cbt_mechanism": src.cbt_mechanism,
        "snapshot_capable": src.snapshot_capable,
        "snapshot_mechanism": src.snapshot_mechanism,
        "encryption_detected": src.encryption_detected,
        "encryption_type": src.encryption_type,
        "discovery_status": src.discovery_status,
        "precheck_status": src.precheck_status,
        "precheck_report": src.precheck_report or {},
        "discovery_metadata": src.discovery_metadata or {},
        "status": src.status,
        "internal_disk_count": len(internal_disks),
        "total_disk_count": len(disks),
        "total_internal_bytes": total_size,
        "agent_id": agent.id if agent else None,
        "agent_status": agent.status if agent else None,
        "agent_version": agent.agent_version if agent else None,
        "agent_cbt_backend": agent.cbt_backend if agent else None,
        "agent_grpc_endpoint": agent.grpc_endpoint if agent else None,
        "created_at": src.created_at,
        "updated_at": src.updated_at,
    }


@router.get("")
def list_sources(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    sources = db.query(SourceServer).order_by(SourceServer.created_at.desc()).all()
    return [_serialize_source(db, s) for s in sources]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_source(
    req: SourceCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    hostname_clean = (req.hostname or "").strip()
    address_clean = (req.address or "").strip()
    if not hostname_clean or not address_clean:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Hostname과 IP/Address를 모두 입력해 주세요.",
        )

    existing = (
        db.query(SourceServer)
        .filter(
            (func.lower(SourceServer.hostname) == hostname_clean.lower())
            | ((SourceServer.address == address_clean) & (SourceServer.port == req.port))
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"이미 동일한 원본 서버가 등록되어 있습니다 "
                f"(hostname={existing.hostname}, {existing.address}:{existing.port}, ID={existing.id})."
            ),
        )

    src_id = f"src-{uuid.uuid4().hex[:8]}"
    now = utc_now_iso()
    src = SourceServer(
        id=src_id,
        hostname=hostname_clean,
        os_type=req.os_type,
        os_version=req.os_version_hint or "Unidentified (Pending Discovery)",
        address=address_clean,
        port=req.port,
        connection_method=req.connection_method,
        discovery_metadata={
            "simulation_profile": req.simulation_profile or "standard",
            **({"workload_profile": req.workload_profile} if req.workload_profile else {}),
        },
        created_at=now,
        updated_at=now,
    )
    db.add(src)
    db.flush()

    # PRD Section 13.2: Never store plaintext credentials; encrypt with AES-256-GCM and store secret_ref
    if not req.secret_payload or not req.secret_payload.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SSH 개인키(.pem) 또는 패스워드를 입력해 주세요.",
        )
    cred_id = f"crd-{uuid.uuid4().hex[:8]}"
    secret_ref = f"secret://p2v/sources/{src_id}/{cred_id}"
    default_auth = "ssh_key" if req.os_type.lower() == "linux" else "winrm_ntlm"
    effective_auth = req.auth_type or default_auth
    secret_to_store = req.secret_payload
    if effective_auth == "ssh_key":
        cleaned_pem = (
            req.secret_payload.lstrip("\ufeff")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .strip()
        )
        secret_to_store = f"{cleaned_pem}\n"
    cred = SourceCredential(
        id=cred_id,
        source_id=src_id,
        auth_type=effective_auth,
        username=req.username,
        secret_ref=secret_ref,
        encrypted_payload=encrypt_secret_payload(secret_to_store),
        created_at=now,
    )
    db.add(cred)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SOURCE_CREATE",
        resource=f"/api/v1/sources/{src_id}",
        details={"hostname": req.hostname, "os_type": req.os_type, "secret_ref": secret_ref},
    )
    db.commit()
    db.refresh(src)
    return _serialize_source(db, src)


@router.get("/{source_id}")
def get_source(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")
    return _serialize_source(db, src)


@router.patch("/{source_id}")
def update_source(
    source_id: str,
    req: SourceUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")

    next_hostname = req.hostname.strip() if req.hostname is not None else src.hostname
    next_address = req.address.strip() if req.address is not None else src.address
    next_port = req.port if req.port is not None else src.port
    if not next_hostname or not next_address:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Hostname과 IP/Address를 모두 입력해 주세요.",
        )

    conflict = (
        db.query(SourceServer)
        .filter(
            SourceServer.id != source_id,
            (func.lower(SourceServer.hostname) == next_hostname.lower())
            | ((SourceServer.address == next_address) & (SourceServer.port == next_port)),
        )
        .first()
    )
    if conflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"이미 동일한 원본 서버가 등록되어 있습니다 "
                f"(hostname={conflict.hostname}, {conflict.address}:{conflict.port}, ID={conflict.id})."
            ),
        )

    src.hostname = next_hostname
    src.address = next_address
    src.port = next_port
    if req.os_type is not None and req.os_type.strip():
        src.os_type = req.os_type.strip()
        if req.connection_method is None:
            src.connection_method = "SSH" if src.os_type.lower() == "linux" else "WinRM"
    if req.connection_method is not None and req.connection_method.strip():
        src.connection_method = req.connection_method.strip()
    if req.os_version is not None:
        os_ver_clean = req.os_version.strip()
        if os_ver_clean:
            src.os_version = os_ver_clean
    if req.simulation_profile is not None and req.simulation_profile.strip():
        meta = dict(src.discovery_metadata or {})
        meta["simulation_profile"] = req.simulation_profile.strip()
        src.discovery_metadata = meta

    now = utc_now_iso()
    src.updated_at = now

    latest_cred = (
        db.query(SourceCredential)
        .filter(SourceCredential.source_id == src.id)
        .order_by(SourceCredential.created_at.desc())
        .first()
    )
    secret_updated = False
    has_new_secret = bool(req.secret_payload and req.secret_payload.strip())
    default_auth = "ssh_key" if (src.os_type or "Linux").lower() == "linux" else "winrm_ntlm"
    effective_auth = (
        (req.auth_type.strip() if req.auth_type and req.auth_type.strip() else None)
        or (latest_cred.auth_type if latest_cred else None)
        or default_auth
    )
    effective_username = (
        (req.username.strip() if req.username is not None and req.username.strip() else None)
        or (latest_cred.username if latest_cred else None)
        or ("root" if (src.os_type or "Linux").lower() == "linux" else "Administrator")
    )

    if has_new_secret:
        secret_to_store = req.secret_payload or ""
        if effective_auth == "ssh_key":
            cleaned_pem = (
                secret_to_store.lstrip("\ufeff")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
                .strip()
            )
            secret_to_store = f"{cleaned_pem}\n"
        cred_id = f"crd-{uuid.uuid4().hex[:8]}"
        secret_ref = f"secret://p2v/sources/{src.id}/{cred_id}"
        db.add(
            SourceCredential(
                id=cred_id,
                source_id=src.id,
                auth_type=effective_auth,
                username=effective_username,
                secret_ref=secret_ref,
                encrypted_payload=encrypt_secret_payload(secret_to_store),
                created_at=now,
            )
        )
        secret_updated = True
    elif latest_cred is not None and (req.username is not None or req.auth_type is not None):
        latest_cred.auth_type = effective_auth
        latest_cred.username = effective_username

    audit_details = req.model_dump(exclude_none=True, exclude={"secret_payload"})
    audit_details["credential_updated"] = secret_updated
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SOURCE_UPDATE",
        resource=f"/api/v1/sources/{source_id}",
        details=audit_details,
    )
    db.commit()
    db.refresh(src)
    return _serialize_source(db, src)


@router.delete("/{source_id}")
def delete_source(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")
    hostname = src.hostname
    db.delete(src)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SOURCE_DELETE",
        resource=f"/api/v1/sources/{source_id}",
        details={"hostname": hostname},
    )
    db.commit()
    return {"deleted": True, "id": source_id}


@router.post("/{source_id}/test-connection")
def test_source_connection(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """Agentless Phase 1 MVP: Verify SSH (Linux) or WinRM (Windows) connectivity & privileges before Discovery."""
    from app.core.config import settings
    from app.core.security import decrypt_secret_payload
    from app.worker.adapters.linux.ssh_client import test_linux_ssh_connection
    from app.worker.adapters.windows.winrm_client import test_windows_winrm_connection

    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")

    cred = (
        db.query(SourceCredential)
        .filter(SourceCredential.source_id == src.id)
        .order_by(SourceCredential.created_at.desc())
        .first()
    )
    conn_info = {
        "address": src.address,
        "port": src.port,
        "username": cred.username if cred else ("Administrator" if src.os_type.lower() == "windows" else "root"),
        "auth_type": cred.auth_type if cred else "",
        "decrypted_secret": decrypt_secret_payload(cred.encrypted_payload) if cred else "",
    }

    if settings.execution_mode != "production":
        result = {
            "source_id": src.id,
            "mode": "simulation",
            "reachable": True,
            "protocol": "WinRM" if src.os_type.lower() == "windows" else "SSH",
            "identity": conn_info["username"],
            "privileged_ready": True,
            "privilege_note": "Simulation mode: Agentless connection check simulated OK.",
        }
    else:
        try:
            if src.os_type.lower() == "windows":
                result = test_windows_winrm_connection(conn_info, settings.windows_disk2vhd_path)
            else:
                result = test_linux_ssh_connection(conn_info)
            result["source_id"] = src.id
            result["mode"] = "production"
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SOURCE_TEST_CONNECTION",
        resource=f"/api/v1/sources/{source_id}/test-connection",
        details={"reachable": result.get("reachable", False), "protocol": result.get("protocol")},
    )
    db.commit()
    return result


@router.post("/{source_id}/discovery")
def run_discovery(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")
    try:
        result = perform_source_discovery(db, src)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SOURCE_DISCOVERY",
        resource=f"/api/v1/sources/{source_id}/discovery",
        details={"os_version": src.os_version, "support_grade": src.support_grade, "precheck": src.precheck_status},
    )
    db.commit()
    return {
        "source": _serialize_source(db, src),
        "discovery": result["discovery"],
        "precheck": result["precheck"],
    }


@router.get("/{source_id}/disks")
def get_source_disks(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")
    disks = db.query(SourceDisk).filter(SourceDisk.source_id == source_id).all()
    out = []
    for d in disks:
        parts = db.query(SourcePartition).filter(SourcePartition.disk_id == d.id).all()
        out.append({
            "id": d.id,
            "source_id": d.source_id,
            "device": d.device,
            "serial": d.serial,
            "wwn": d.wwn,
            "device_uuid": d.device_uuid,
            "model": d.model,
            "size_bytes": d.size_bytes,
            "used_bytes": d.used_bytes,
            "is_internal": d.is_internal,
            "is_boot_disk": d.is_boot_disk,
            "partition_table": d.partition_table,
            "storage_layout": d.storage_layout,
            "encryption": d.encryption,
            "disk_metadata": d.disk_metadata or {},
            "partitions": [
                {
                    "id": p.id,
                    "name": p.name,
                    "start_offset": p.start_offset,
                    "size_bytes": p.size_bytes,
                    "fs_type": p.fs_type,
                    "mountpoint": p.mountpoint,
                    "fs_uuid": p.fs_uuid,
                    "is_efi": p.is_efi,
                    "is_system_reserved": p.is_system_reserved,
                }
                for p in parts
            ],
        })
    return out


@router.get("/{source_id}/precheck")
def get_source_precheck(
    source_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    src = db.query(SourceServer).filter(SourceServer.id == source_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="Source server not found")
    if src.discovery_status == "NEVER_RUN":
        try:
            perform_source_discovery(db, src)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "source_id": src.id,
        "hostname": src.hostname,
        "os_type": src.os_type,
        "os_version": src.os_version,
        "support_grade": src.support_grade,
        "firmware_type": src.firmware_type,
        "partition_style": src.partition_style,
        "snapshot_capable": src.snapshot_capable,
        "snapshot_mechanism": src.snapshot_mechanism,
        "cbt_capable": src.cbt_capable,
        "cbt_mechanism": src.cbt_mechanism,
        "encryption_detected": src.encryption_detected,
        "encryption_type": src.encryption_type,
        "precheck_status": src.precheck_status,
        "precheck_report": src.precheck_report or {},
    }

