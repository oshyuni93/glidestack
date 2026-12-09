import hashlib
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    decrypt_secret_payload,
    encrypt_secret_payload,
    get_current_user,
    mask_secrets,
    require_roles,
)
from app.models.entities import (
    AgentCommandExecution,
    AgentEnrollmentToken,
    AutomationScript,
    SourceAgent,
    SourceCredential,
    SourceServer,
    utc_now_iso,
)
from app.schemas.api_schemas import (
    AgentControlRequest,
    AgentExecuteScriptRequest,
    AgentExecutionReportRequest,
    AgentHeartbeatRequest,
    AgentPollRequest,
    AgentProbeCBTRequest,
    AgentRegisterRequest,
    AgentRemoteDeployRequest,
    AgentTokenCreateRequest,
)
from app.services.audit import record_audit_log
from app.services.script_registry import get_active_script, render_script_template
from app.worker.agent_grpc.client import AgentGrpcClient

router = APIRouter(prefix="/agents", tags=["Source Agents & CBT"])

ALLOWED_BINARY_FILES = {
    "glidestack-agent-linux-amd64",
    "glidestack-agent-windows-amd64.exe",
}


def _sha256_text(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def _load_binary_manifest() -> Dict[str, Any]:
    bin_dir = Path(settings.agent_binaries_dir)
    manifest_path = bin_dir / "manifest.json"
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            for item in data.get("binaries", []):
                fname = item.get("filename", "")
                fpath = bin_dir / fname
                item["available"] = fpath.exists()
                item["download_url"] = f"/api/v1/agents/binaries/{fname}"
            return data
        except Exception:
            pass
    return {"version": "2.0.0-go-grpc", "built_at": "", "binaries": []}


def _compute_effective_status(agent: SourceAgent) -> str:
    if agent.status == "REVOKED":
        return "REVOKED"
    if not agent.last_heartbeat:
        return "OFFLINE"
    try:
        last_dt = datetime.fromisoformat(agent.last_heartbeat.replace("Z", "+00:00"))
        age_sec = (datetime.now(timezone.utc) - last_dt).total_seconds()
        if age_sec > settings.agent_heartbeat_timeout_seconds:
            return "OFFLINE"
    except Exception:
        pass
    if agent.cbt_status == "CONTINUITY_LOST":
        return "DEGRADED"
    return agent.status or "ONLINE"


def _serialize_agent(db: Session, agent: SourceAgent) -> Dict[str, Any]:
    src = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    eff_status = _compute_effective_status(agent)
    pending_count = (
        db.query(AgentCommandExecution)
        .filter(
            AgentCommandExecution.agent_id == agent.id,
            AgentCommandExecution.status.in_(("QUEUED", "RUNNING")),
        )
        .count()
    )
    return {
        "id": agent.id,
        "source_id": agent.source_id,
        "source_hostname": src.hostname if src else agent.hostname,
        "source_address": src.address if src else "",
        "agent_name": agent.agent_name,
        "hostname": agent.hostname,
        "os_type": agent.os_type,
        "architecture": agent.architecture,
        "agent_version": agent.agent_version,
        "communication_mode": agent.communication_mode or "POLL",
        "poll_interval_seconds": agent.poll_interval_seconds or 2,
        "last_poll_at": agent.last_poll_at or "",
        "pending_commands_count": pending_count,
        "grpc_endpoint": agent.grpc_endpoint,
        "grpc_port": agent.grpc_port,
        "tls_enabled": agent.tls_enabled,
        "mtls_fingerprint": agent.mtls_fingerprint,
        "status": eff_status,
        "cbt_capable": agent.cbt_capable,
        "cbt_backend": agent.cbt_backend,
        "cbt_status": agent.cbt_status,
        "cbt_mechanism_label": agent.cbt_mechanism_label,
        "cbt_available_backends": agent.cbt_available_backends or [],
        "tracked_disks": agent.tracked_disks or [],
        "cpu_percent": agent.cpu_percent,
        "memory_used_bytes": agent.memory_used_bytes,
        "last_heartbeat": agent.last_heartbeat,
        "registered_at": agent.registered_at,
        "updated_at": agent.updated_at,
    }


def _sync_source_with_agent(source: SourceServer, agent: SourceAgent) -> None:
    """Keep SourceServer inventory synchronized with the live Go Native Agent CBT state."""
    source.connection_method = "Agent"
    source.cbt_capable = bool(agent.cbt_capable and agent.cbt_status != "CONTINUITY_LOST")
    source.cbt_mechanism = (
        agent.cbt_mechanism_label
        if source.cbt_capable
        else f"Agent Connected ({agent.cbt_status}: {agent.cbt_backend})"
    )
    meta = dict(source.discovery_metadata or {})
    meta["agent_id"] = agent.id
    meta["agent_version"] = agent.agent_version
    meta["agent_grpc_endpoint"] = agent.grpc_endpoint
    meta["agent_cbt"] = {
        "active_backend": agent.cbt_backend,
        "cbt_status": agent.cbt_status,
        "candidates": agent.cbt_available_backends or [],
        "tracked_disks": agent.tracked_disks or [],
    }
    source.discovery_metadata = meta
    source.updated_at = utc_now_iso()


def _simulated_probe_result(os_type: str, preferred_backend: str = "auto") -> Dict[str, Any]:
    pref = (preferred_backend or "auto").strip().lower()
    if os_type.lower() == "windows":
        candidates = [
            {
                "backend": "windows_cbt_filter",
                "priority": 1,
                "available": True,
                "active": False,
                "version": "win-cbt-flt-2.0.0",
                "detail": "Windows Upper-Filter Volume CBT Driver (\\Device\\GlideStackCBT)",
            },
            {
                "backend": "vss_block_hash_diff",
                "priority": 2,
                "available": True,
                "active": False,
                "version": "vss-hashdiff-2.0.0",
                "detail": "Windows VSS Shadow Copy + 4MiB Block-Hash Diff",
            },
        ]
        tracked_disks = [
            {
                "device": r"\\.\PhysicalDrive0",
                "serial": "SN-AGENT-WIN-001",
                "size_bytes": 128849018880,
                "is_internal": True,
                "is_boot_disk": True,
                "storage_layout": "Standard",
                "current_generation_id": "vss-era-101",
            },
            {
                "device": r"\\.\PhysicalDrive1",
                "serial": "SN-AGENT-WIN-002",
                "size_bytes": 268435456000,
                "is_internal": True,
                "is_boot_disk": False,
                "storage_layout": "Standard",
                "current_generation_id": "vss-era-101",
            },
        ]
    else:
        candidates = [
            {
                "backend": "dm-era",
                "priority": 1,
                "available": True,
                "active": False,
                "version": "dm-era-kernel-6.8",
                "detail": "Linux Device-Mapper dm-era kernel block tracker (era_invalidate)",
            },
            {
                "backend": "lvm_thin_delta",
                "priority": 2,
                "available": True,
                "active": False,
                "version": "thin-provisioning-tools-1.0",
                "detail": "LVM Thin Pool snapshot delta (thin_delta)",
            },
            {
                "backend": "blksnap",
                "priority": 3,
                "available": True,
                "active": False,
                "version": "blksnap-6.1",
                "detail": "Linux Kernel blksnap / dattobd block CBT module",
            },
        ]
        tracked_disks = [
            {
                "device": "/dev/sda",
                "serial": "SN-AGENT-LNX-001",
                "size_bytes": 107374182400,
                "is_internal": True,
                "is_boot_disk": True,
                "storage_layout": "LVM",
                "current_generation_id": "era-42",
            },
            {
                "device": "/dev/sdb",
                "serial": "SN-AGENT-LNX-002",
                "size_bytes": 214748364800,
                "is_internal": True,
                "is_boot_disk": False,
                "storage_layout": "ThinLVM",
                "current_generation_id": "era-42",
            },
        ]

    chosen = next((c for c in candidates if c["backend"].lower() == pref and c["available"]), None)
    if not chosen:
        chosen = next((c for c in candidates if c["available"]), None)
    active_backend = "none"
    if chosen:
        chosen["active"] = True
        active_backend = chosen["backend"]
    for d in tracked_disks:
        d["cbt_backend"] = active_backend

    return {
        "cbt_capable": active_backend != "none",
        "active_backend": active_backend,
        "cbt_status": "ACTIVE" if active_backend != "none" else "UNSUPPORTED",
        "mechanism_label": f"Go Native Agent CBT ({active_backend})" if active_backend != "none" else "None",
        "candidates": candidates,
        "tracked_disks": tracked_disks,
    }


def _build_install_commands(
    source: SourceServer,
    raw_token: str,
    preferred_cbt: str,
    control_plane_url: str,
    grpc_port: int = 50052,
    communication_mode: str = "POLL",
) -> Dict[str, str]:
    cp_url = control_plane_url.rstrip("/")
    mode_flag = (communication_mode or "POLL").strip().lower()
    manifest = _load_binary_manifest()
    lnx_meta = next((b for b in manifest.get("binaries", []) if b.get("os_type") == "Linux"), {})
    win_meta = next((b for b in manifest.get("binaries", []) if b.get("os_type") == "Windows"), {})

    listen_args = (
        f"--listen '0.0.0.0:{grpc_port}' --advertise '{source.address}:{grpc_port}' "
        if mode_flag in ("hybrid", "push")
        else ""
    )

    linux_cmd = (
        f"curl -fsSL '{cp_url}/api/v1/agents/binaries/glidestack-agent-linux-amd64' -o /usr/local/bin/glidestack-agent && "
        f"chmod +x /usr/local/bin/glidestack-agent && "
        f"echo '{lnx_meta.get('sha256', '')}  /usr/local/bin/glidestack-agent' | sha256sum -c - && "
        f"/usr/local/bin/glidestack-agent --mode {mode_flag} --poll-interval 2 "
        f"--control-plane '{cp_url}' --enroll-token '{raw_token}' "
        f"--source-id '{source.id}' {listen_args}--cbt-backend '{preferred_cbt}'"
    )
    windows_cmd = (
        f"$dest = 'C:\\Program Files\\GlideStack\\glidestack-agent.exe'; "
        f"New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null; "
        f"Invoke-WebRequest -Uri '{cp_url}/api/v1/agents/binaries/glidestack-agent-windows-amd64.exe' -OutFile $dest; "
        f"if ((Get-FileHash $dest -Algorithm SHA256).Hash.ToLower() -ne '{win_meta.get('sha256', '')}') {{ throw 'SHA256 mismatch' }}; "
        f"& $dest --mode {mode_flag} --poll-interval 2 "
        f"--control-plane '{cp_url}' --enroll-token '{raw_token}' "
        f"--source-id '{source.id}' {listen_args}--cbt-backend '{preferred_cbt}'"
    )
    return {
        "linux_command": linux_cmd,
        "windows_command": windows_cmd,
        "recommended_command": windows_cmd if source.os_type.lower() == "windows" else linux_cmd,
    }


@router.get("/binaries")
def list_agent_binaries(user: CurrentUserContext = Depends(get_current_user)):
    """List compiled air-gapped Go Native Agent binaries (Linux/Windows) with SHA-256 checksums."""
    return _load_binary_manifest()


@router.get("/binaries/{filename}")
def download_agent_binary(filename: str):
    """
    Serve compiled Go Native Agent binary for air-gapped target servers.
    Integrity is verified by target installers using the SHA-256 in /api/v1/agents/binaries.
    """
    if filename not in ALLOWED_BINARY_FILES:
        raise HTTPException(status_code=404, detail="Unknown agent binary artifact")
    fpath = Path(settings.agent_binaries_dir) / filename
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Agent binary not built yet on Control Plane")
    return FileResponse(
        path=str(fpath),
        filename=filename,
        media_type="application/octet-stream",
    )


@router.get("")
def list_agents(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    rows = db.query(SourceAgent).order_by(SourceAgent.updated_at.desc()).all()
    return [_serialize_agent(db, a) for a in rows]


@router.get("/{agent_id}")
def get_agent(
    agent_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    return _serialize_agent(db, agent)


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
def create_enrollment_token(
    req: AgentTokenCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """Issue a one-time enrollment token and air-gapped install commands for a Source Server."""
    source = db.query(SourceServer).filter(SourceServer.id == req.source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source server not found")

    raw_token = f"gsa_{secrets.token_urlsafe(24)}"
    now_dt = datetime.now(timezone.utc)
    expires_dt = now_dt + timedelta(minutes=req.ttl_minutes)
    tok_id = f"atk-{uuid.uuid4().hex[:8]}"

    tok_row = AgentEnrollmentToken(
        id=tok_id,
        source_id=source.id,
        token_prefix=raw_token[:12],
        token_hash=_sha256_text(raw_token),
        preferred_cbt_backend=req.preferred_cbt_backend or "auto",
        expires_at=expires_dt.isoformat(),
        status="ACTIVE",
        created_by=user.username,
        created_at=now_dt.isoformat(),
    )
    db.add(tok_row)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_ENROLLMENT_TOKEN_CREATE",
        resource=f"/api/v1/agents/tokens/{tok_id}",
        details={"source_id": source.id, "preferred_cbt_backend": req.preferred_cbt_backend},
    )
    db.commit()

    cp_url = req.control_plane_url or settings.control_plane_base_url
    cmds = _build_install_commands(
        source=source,
        raw_token=raw_token,
        preferred_cbt=req.preferred_cbt_backend or "auto",
        control_plane_url=cp_url,
        grpc_port=settings.agent_grpc_default_port,
        communication_mode=req.communication_mode or "POLL",
    )
    return {
        "token_id": tok_id,
        "source_id": source.id,
        "source_hostname": source.hostname,
        "os_type": source.os_type,
        "communication_mode": (req.communication_mode or "POLL").upper(),
        "enrollment_token": raw_token,
        "token_prefix": tok_row.token_prefix,
        "preferred_cbt_backend": tok_row.preferred_cbt_backend,
        "expires_at": tok_row.expires_at,
        **cmds,
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_agent(
    req: AgentRegisterRequest,
    db: Session = Depends(get_db),
):
    """
    Agent Self-Registration endpoint called by the Go Native Agent daemon using its one-time enrollment token.
    Returns an Agent gRPC Auth Token that authenticates future heartbeats and Worker->Agent gRPC streams.
    """
    tok_hash = _sha256_text(req.enrollment_token.strip())
    tok_row = (
        db.query(AgentEnrollmentToken)
        .filter(AgentEnrollmentToken.token_hash == tok_hash)
        .first()
    )
    if not tok_row:
        raise HTTPException(status_code=401, detail="Invalid agent enrollment token")
    if tok_row.status != "ACTIVE":
        raise HTTPException(status_code=409, detail=f"Enrollment token is no longer active ({tok_row.status})")
    try:
        exp_dt = datetime.fromisoformat(tok_row.expires_at.replace("Z", "+00:00"))
        if datetime.now(timezone.utc) > exp_dt:
            tok_row.status = "EXPIRED"
            db.commit()
            raise HTTPException(status_code=401, detail="Enrollment token expired")
    except HTTPException:
        raise
    except Exception:
        pass

    target_source_id = req.source_id or tok_row.source_id
    if target_source_id != tok_row.source_id:
        raise HTTPException(status_code=403, detail="Enrollment token is bound to a different source_id")

    source = db.query(SourceServer).filter(SourceServer.id == target_source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Target source server not found")

    now = utc_now_iso()
    agent_auth_token = f"agtsec_{secrets.token_urlsafe(32)}"
    existing = db.query(SourceAgent).filter(SourceAgent.source_id == source.id).first()

    if existing:
        agent = existing
        agent.agent_name = req.agent_name or f"glidestack-agent-{source.hostname}"
        agent.hostname = req.hostname or source.hostname
        agent.os_type = req.os_type or source.os_type
        agent.architecture = req.architecture or "amd64"
        agent.agent_version = req.agent_version or "2.0.0-go-grpc"
        agent.communication_mode = (req.communication_mode or "POLL").upper()
        agent.poll_interval_seconds = req.poll_interval_seconds or 2
        agent.grpc_endpoint = req.grpc_endpoint
        agent.grpc_port = req.grpc_port
        agent.tls_enabled = req.tls_enabled
        agent.mtls_fingerprint = req.mtls_fingerprint
        agent.auth_token_encrypted = encrypt_secret_payload(agent_auth_token)
        agent.auth_token_hash = _sha256_text(agent_auth_token)
        agent.status = "ONLINE"
        agent.cbt_capable = req.cbt_capable
        agent.cbt_backend = req.cbt_backend
        agent.cbt_status = req.cbt_status
        agent.cbt_mechanism_label = req.cbt_mechanism_label
        agent.cbt_available_backends = req.cbt_available_backends
        agent.tracked_disks = req.tracked_disks
        agent.last_heartbeat = now
        agent.updated_at = now
    else:
        agent = SourceAgent(
            id=f"agt-{uuid.uuid4().hex[:8]}",
            source_id=source.id,
            agent_name=req.agent_name or f"glidestack-agent-{source.hostname}",
            hostname=req.hostname or source.hostname,
            os_type=req.os_type or source.os_type,
            architecture=req.architecture or "amd64",
            agent_version=req.agent_version or "2.0.0-go-grpc",
            communication_mode=(req.communication_mode or "POLL").upper(),
            poll_interval_seconds=req.poll_interval_seconds or 2,
            grpc_endpoint=req.grpc_endpoint,
            grpc_port=req.grpc_port,
            tls_enabled=req.tls_enabled,
            mtls_fingerprint=req.mtls_fingerprint,
            auth_token_encrypted=encrypt_secret_payload(agent_auth_token),
            auth_token_hash=_sha256_text(agent_auth_token),
            status="ONLINE",
            cbt_capable=req.cbt_capable,
            cbt_backend=req.cbt_backend,
            cbt_status=req.cbt_status,
            cbt_mechanism_label=req.cbt_mechanism_label,
            cbt_available_backends=req.cbt_available_backends,
            tracked_disks=req.tracked_disks,
            last_heartbeat=now,
            registered_at=now,
            updated_at=now,
        )
        db.add(agent)
        db.flush()

    tok_row.status = "USED"
    tok_row.used_at = now
    _sync_source_with_agent(source, agent)

    record_audit_log(
        db,
        user_id=agent.id,
        username=agent.agent_name,
        user_role="SourceAgent",
        action="AGENT_REGISTERED",
        resource=f"/api/v1/agents/{agent.id}",
        details={
            "source_id": source.id,
            "grpc_endpoint": agent.grpc_endpoint,
            "cbt_backend": agent.cbt_backend,
            "cbt_status": agent.cbt_status,
            "agent_version": agent.agent_version,
        },
    )
    db.commit()

    payload = _serialize_agent(db, agent)
    payload["agent_auth_token"] = agent_auth_token
    return payload


@router.post("/{agent_id}/heartbeat")
def agent_heartbeat(
    agent_id: str,
    req: AgentHeartbeatRequest,
    x_agent_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Receive periodic heartbeat & CBT continuity telemetry from a running Go Native Agent."""
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    if agent.status == "REVOKED":
        raise HTTPException(status_code=403, detail="Agent has been revoked")
    if agent.auth_token_hash:
        if not x_agent_token or _sha256_text(x_agent_token) != agent.auth_token_hash:
            raise HTTPException(status_code=401, detail="Invalid X-Agent-Token")

    now = utc_now_iso()
    if req.agent_version:
        agent.agent_version = req.agent_version
    agent.status = "DEGRADED" if req.cbt_status == "CONTINUITY_LOST" else (req.status or "ONLINE")
    if req.cbt_capable is not None:
        agent.cbt_capable = req.cbt_capable
    if req.cbt_backend is not None:
        agent.cbt_backend = req.cbt_backend
    if req.cbt_status is not None:
        agent.cbt_status = req.cbt_status
    if req.cbt_available_backends is not None:
        agent.cbt_available_backends = req.cbt_available_backends
    if req.tracked_disks is not None:
        agent.tracked_disks = req.tracked_disks
    agent.cpu_percent = req.cpu_percent
    agent.memory_used_bytes = req.memory_used_bytes
    agent.last_heartbeat = now
    agent.updated_at = now

    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    if source:
        _sync_source_with_agent(source, agent)

    db.commit()
    return {
        "agent_id": agent.id,
        "status": agent.status,
        "cbt_backend": agent.cbt_backend,
        "cbt_status": agent.cbt_status,
        "last_heartbeat": agent.last_heartbeat,
    }


@router.post("/{agent_id}/probe-cbt")
def probe_agent_cbt(
    agent_id: str,
    req: AgentProbeCBTRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Invoke live multi-backend CBT detection (`ProbeCBT` gRPC RPC) on the target Go Agent
    (or deterministic multi-backend simulator in simulation mode when no live listener is bound).
    """
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    dispatch_mode = _resolve_dispatch_mode(agent, req.dispatch_mode)

    # Default Phase 2 POLL mode: enqueue probe_cbt for outbound Agent polling!
    if dispatch_mode == "POLL":
        now = utc_now_iso()
        exec_id = f"apb-{uuid.uuid4().hex[:10]}"
        exec_row = AgentCommandExecution(
            id=exec_id,
            agent_id=agent.id,
            source_id=agent.source_id,
            execution_type="CONTROL",
            script_key="",
            script_name=f"CBT Probe ({req.preferred_backend})",
            interpreter="agent-poll",
            script_content="",
            action="probe_cbt",
            dispatch_mode="POLL",
            parameters={"preferred_backend": req.preferred_backend},
            status="QUEUED",
            exit_code=0,
            stdout="",
            stderr="",
            duration_ms=0,
            live_grpc_used=False,
            executed_by=user.username,
            created_at=now,
        )
        db.add(exec_row)
        record_audit_log(
            db,
            user_id=user.id,
            username=user.username,
            user_role=",".join(user.roles),
            action="AGENT_PROBE_CBT_QUEUED",
            resource=f"/api/v1/agents/{agent.id}/probe-cbt",
            details={
                "execution_id": exec_id,
                "preferred_backend": req.preferred_backend,
                "dispatch_mode": "POLL",
            },
        )
        db.commit()

        final_exec = _wait_for_polled_execution(db, agent, exec_id, req.wait_seconds)
        agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
        return {
            "agent": _serialize_agent(db, agent),
            "execution": _serialize_execution(final_exec),
            "dispatch_mode": "POLL",
            "queued": final_exec.status in ("QUEUED", "RUNNING"),
            "live_grpc_used": False,
        }

    # Explicit PUSH mode (direct gRPC ProbeCBT)
    probe_data: Optional[Dict[str, Any]] = None
    live_grpc_used = False
    auth_token = ""
    if agent.auth_token_encrypted:
        try:
            auth_token = decrypt_secret_payload(agent.auth_token_encrypted)
        except Exception:
            auth_token = ""

    if agent.grpc_endpoint and (
        settings.execution_mode == "production"
        or agent.grpc_endpoint.startswith(("127.0.0.1:", "localhost:"))
    ):
        try:
            client = AgentGrpcClient(
                endpoint=agent.grpc_endpoint,
                auth_token=auth_token,
                tls_enabled=agent.tls_enabled,
                timeout=8,
            )
            probe_data = client.probe_cbt(preferred_backend=req.preferred_backend)
            live_grpc_used = True
        except Exception as exc:
            if settings.execution_mode == "production":
                raise HTTPException(status_code=502, detail=str(exc))

    if probe_data is None:
        probe_data = _simulated_probe_result(agent.os_type, req.preferred_backend)

    now = utc_now_iso()
    agent.cbt_capable = bool(probe_data.get("cbt_capable", False))
    agent.cbt_backend = probe_data.get("active_backend", "none")
    agent.cbt_status = probe_data.get("cbt_status", "UNSUPPORTED")
    agent.cbt_mechanism_label = probe_data.get("mechanism_label", "None")
    agent.cbt_available_backends = probe_data.get("candidates", [])
    agent.tracked_disks = probe_data.get("tracked_disks", [])
    agent.status = "ONLINE"
    agent.last_heartbeat = now
    agent.updated_at = now

    if source:
        _sync_source_with_agent(source, agent)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_PROBE_CBT",
        resource=f"/api/v1/agents/{agent.id}/probe-cbt",
        details={
            "preferred_backend": req.preferred_backend,
            "active_backend": agent.cbt_backend,
            "cbt_capable": agent.cbt_capable,
            "live_grpc_used": live_grpc_used,
            "dispatch_mode": "PUSH",
        },
    )
    db.commit()
    return {
        "agent": _serialize_agent(db, agent),
        "dispatch_mode": "PUSH",
        "queued": False,
        "live_grpc_used": live_grpc_used,
        "probe": probe_data,
    }


@router.post("/deploy", status_code=status.HTTP_201_CREATED)
def deploy_agent_remote(
    req: AgentRemoteDeployRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Remote one-click Go Native Agent deployment over SSH (Linux systemd) or WinRM (Windows Service).
    - Production mode: Issues enrollment token and executes editable `linux_agent_deploy` / `windows_agent_deploy` script.
    - Simulation mode: Simulates full remote deployment, SHA-256 verification, self-registration, and multi-backend CBT probe.
    """
    source = db.query(SourceServer).filter(SourceServer.id == req.source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source server not found")

    cp_url = (req.control_plane_url or settings.control_plane_base_url).rstrip("/")
    raw_token = f"gsa_{secrets.token_urlsafe(24)}"
    now_dt = datetime.now(timezone.utc)
    expires_dt = now_dt + timedelta(minutes=60)
    tok_id = f"atk-{uuid.uuid4().hex[:8]}"

    tok_row = AgentEnrollmentToken(
        id=tok_id,
        source_id=source.id,
        token_prefix=raw_token[:12],
        token_hash=_sha256_text(raw_token),
        preferred_cbt_backend=req.preferred_cbt_backend or "auto",
        expires_at=expires_dt.isoformat(),
        status="ACTIVE",
        created_by=user.username,
        created_at=now_dt.isoformat(),
    )
    db.add(tok_row)
    db.flush()

    manifest = _load_binary_manifest()
    is_win = source.os_type.lower() == "windows"
    bin_info = next(
        (b for b in manifest.get("binaries", []) if b.get("os_type", "").lower() == ("windows" if is_win else "linux")),
        {},
    )
    binary_filename = bin_info.get(
        "filename",
        "glidestack-agent-windows-amd64.exe" if is_win else "glidestack-agent-linux-amd64",
    )
    binary_url = f"{cp_url}/api/v1/agents/binaries/{binary_filename}"
    binary_sha256 = bin_info.get("sha256", "")

    if settings.execution_mode == "production":
        cred = (
            db.query(SourceCredential)
            .filter(SourceCredential.source_id == source.id)
            .order_by(SourceCredential.created_at.desc())
            .first()
        )
        conn_info = {
            "address": source.address,
            "port": source.port,
            "username": cred.username if cred else ("Administrator" if is_win else "root"),
            "auth_type": cred.auth_type if cred else "",
            "decrypted_secret": decrypt_secret_payload(cred.encrypted_payload) if cred else "",
        }
        vars_map = {
            "binary_url": binary_url,
            "binary_sha256": binary_sha256,
            "control_plane_url": cp_url,
            "enroll_token": raw_token,
            "source_id": source.id,
            "grpc_port": req.grpc_port,
            "advertise_addr": f"{source.address}:{req.grpc_port}",
            "cbt_backend": req.preferred_cbt_backend or "auto",
        }
        if is_win:
            from app.worker.adapters.windows.winrm_client import open_winrm_session, run_powershell

            deploy_ps = render_script_template(
                get_active_script("windows_agent_deploy", "Write-Output 'DEPLOY_SCRIPT_MISSING'"),
                vars_map,
            )
            session = open_winrm_session(conn_info)
            rc, out, err = run_powershell(session, deploy_ps)
            if rc != 0:
                raise HTTPException(status_code=502, detail=f"Windows Agent WinRM deploy failed: {err or out}")
            deploy_output = out
        else:
            from app.worker.adapters.linux.ssh_client import open_ssh_client, run_ssh_command

            deploy_sh = render_script_template(
                get_active_script("linux_agent_deploy", "echo DEPLOY_SCRIPT_MISSING"),
                vars_map,
            )
            ssh = open_ssh_client(conn_info, timeout=20)
            try:
                rc, out, err = run_ssh_command(ssh, deploy_sh, timeout=90, sudo=True)
                if rc != 0:
                    raise HTTPException(status_code=502, detail=f"Linux Agent SSH deploy failed: {err or out}")
                deploy_output = out
            finally:
                ssh.close()

        record_audit_log(
            db,
            user_id=user.id,
            username=user.username,
            user_role=",".join(user.roles),
            action="AGENT_REMOTE_DEPLOY",
            resource=f"/api/v1/agents/deploy/{source.id}",
            details={"mode": "production", "os_type": source.os_type, "grpc_port": req.grpc_port},
        )
        db.commit()
        agent = db.query(SourceAgent).filter(SourceAgent.source_id == source.id).first()
        return {
            "deployed": True,
            "mode": "production",
            "source_id": source.id,
            "binary_filename": binary_filename,
            "binary_sha256": binary_sha256,
            "output": deploy_output[-2000:] if deploy_output else "Deployment script completed",
            "agent": _serialize_agent(db, agent) if agent else None,
        }

    # --- Simulation mode: emulate full remote installation, binary SHA-256 verification, & enrollment ---
    probe_res = _simulated_probe_result(source.os_type, req.preferred_cbt_backend)
    now = utc_now_iso()
    agent_auth_token = f"agtsec_{secrets.token_urlsafe(32)}"
    existing = db.query(SourceAgent).filter(SourceAgent.source_id == source.id).first()
    if existing:
        agent = existing
    else:
        agent = SourceAgent(
            id=f"agt-{uuid.uuid4().hex[:8]}",
            source_id=source.id,
            agent_name=f"glidestack-agent-{source.hostname}",
            hostname=source.hostname,
            os_type=source.os_type,
            registered_at=now,
        )
        db.add(agent)

    agent.agent_name = f"glidestack-agent-{source.hostname}"
    agent.hostname = source.hostname
    agent.os_type = source.os_type
    agent.architecture = "amd64"
    agent.agent_version = manifest.get("version", "2.0.0-go-grpc")
    agent.communication_mode = (req.communication_mode or "POLL").upper()
    agent.poll_interval_seconds = 2
    agent.grpc_endpoint = "" if agent.communication_mode == "POLL" else f"{source.address}:{req.grpc_port}"
    agent.grpc_port = req.grpc_port
    agent.tls_enabled = req.tls_enabled
    agent.auth_token_encrypted = encrypt_secret_payload(agent_auth_token)
    agent.auth_token_hash = _sha256_text(agent_auth_token)
    agent.status = "ONLINE"
    agent.cbt_capable = probe_res["cbt_capable"]
    agent.cbt_backend = probe_res["active_backend"]
    agent.cbt_status = probe_res["cbt_status"]
    agent.cbt_mechanism_label = probe_res["mechanism_label"]
    agent.cbt_available_backends = probe_res["candidates"]
    agent.tracked_disks = probe_res["tracked_disks"]
    agent.cpu_percent = 1.6
    agent.memory_used_bytes = 24 * 1024 * 1024
    agent.last_heartbeat = now
    agent.updated_at = now
    db.flush()

    tok_row.status = "USED"
    tok_row.used_at = now
    _sync_source_with_agent(source, agent)

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_REMOTE_DEPLOY",
        resource=f"/api/v1/agents/{agent.id}",
        details={
            "mode": "simulation",
            "source_id": source.id,
            "cbt_backend": agent.cbt_backend,
            "binary_filename": binary_filename,
        },
    )
    db.commit()

    return {
        "deployed": True,
        "mode": "simulation",
        "source_id": source.id,
        "binary_filename": binary_filename,
        "binary_sha256": binary_sha256,
        "output": (
            f"[SIM] Downloaded {binary_filename} (SHA-256 verified), installed {'Windows Service' if is_win else 'systemd service'}, "
            f"enrolled with Control Plane, and activated CBT backend '{agent.cbt_backend}'."
        ),
        "agent": _serialize_agent(db, agent),
    }


@router.delete("/{agent_id}")
def revoke_agent(
    agent_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")

    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    agent_name = agent.agent_name
    db.delete(agent)

    if source:
        source.connection_method = "WinRM" if source.os_type.lower() == "windows" else "SSH"
        meta = dict(source.discovery_metadata or {})
        meta.pop("agent_id", None)
        meta.pop("agent_cbt", None)
        source.discovery_metadata = meta
        source.updated_at = utc_now_iso()

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_REVOKE",
        resource=f"/api/v1/agents/{agent_id}",
        details={"agent_name": agent_name, "source_id": source.id if source else ""},
    )
    db.commit()
    return {"revoked": True, "id": agent_id}


def _serialize_execution(row: AgentCommandExecution) -> Dict[str, Any]:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "source_id": row.source_id,
        "execution_type": row.execution_type,
        "script_key": row.script_key,
        "script_name": row.script_name,
        "interpreter": row.interpreter,
        "script_content": row.script_content,
        "action": row.action,
        "dispatch_mode": row.dispatch_mode or "POLL",
        "parameters": row.parameters or {},
        "status": row.status,
        "exit_code": row.exit_code,
        "stdout": row.stdout,
        "stderr": row.stderr,
        "duration_ms": row.duration_ms,
        "live_grpc_used": row.live_grpc_used,
        "executed_by": row.executed_by,
        "claimed_at": row.claimed_at or "",
        "completed_at": row.completed_at or "",
        "created_at": row.created_at,
    }


def _verify_agent_token(agent: SourceAgent, x_agent_token: Optional[str]) -> None:
    if agent.status == "REVOKED":
        raise HTTPException(status_code=403, detail="Agent has been revoked")
    if agent.auth_token_hash:
        if not x_agent_token or _sha256_text(x_agent_token) != agent.auth_token_hash:
            raise HTTPException(status_code=401, detail="Invalid X-Agent-Token")


def _is_agent_actively_polling(agent: SourceAgent, freshness_seconds: int = 20) -> bool:
    if not agent.last_poll_at:
        return False
    try:
        dt = datetime.fromisoformat(agent.last_poll_at.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() <= freshness_seconds
    except Exception:
        return False


def _resolve_dispatch_mode(agent: SourceAgent, req_dispatch_mode: Optional[str]) -> str:
    if req_dispatch_mode:
        m = req_dispatch_mode.strip().upper()
        if m in ("POLL", "PUSH"):
            return m
    agent_mode = (agent.communication_mode or "POLL").upper()
    if agent_mode == "PUSH":
        return "PUSH"
    return "POLL"


def _wait_for_polled_execution(db: Session, agent: SourceAgent, exec_id: str, wait_seconds: int) -> AgentCommandExecution:
    """
    When an Agent is actively polling, wait briefly for it to claim and report the command
    so interactive UI requests see completion immediately while preserving durable queue semantics.
    """
    if wait_seconds > 0 and _is_agent_actively_polling(agent):
        deadline = time.monotonic() + min(wait_seconds, 20)
        while time.monotonic() < deadline:
            time.sleep(0.2)
            db.expire_all()
            refreshed = db.query(AgentCommandExecution).filter(AgentCommandExecution.id == exec_id).first()
            if refreshed and refreshed.status in ("SUCCEEDED", "FAILED", "TIMEOUT"):
                return refreshed
    db.expire_all()
    return db.query(AgentCommandExecution).filter(AgentCommandExecution.id == exec_id).first()


@router.post("/{agent_id}/poll")
def agent_poll_commands(
    agent_id: str,
    req: AgentPollRequest,
    x_agent_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Outbound Agent Polling endpoint (Agent -> Control Plane):
    1. Refreshes Agent health, last_poll_at, and CBT telemetry
    2. Atomically claims up to `max_commands` QUEUED commands and marks them RUNNING
    """
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    _verify_agent_token(agent, x_agent_token)

    now = utc_now_iso()
    if req.agent_version:
        agent.agent_version = req.agent_version
    agent.status = "DEGRADED" if req.cbt_status == "CONTINUITY_LOST" else (req.status or "ONLINE")
    if req.cbt_capable is not None:
        agent.cbt_capable = req.cbt_capable
    if req.cbt_backend is not None:
        agent.cbt_backend = req.cbt_backend
    if req.cbt_status is not None:
        agent.cbt_status = req.cbt_status
    if req.cbt_available_backends is not None:
        agent.cbt_available_backends = req.cbt_available_backends
    if req.tracked_disks is not None:
        agent.tracked_disks = req.tracked_disks
    agent.cpu_percent = req.cpu_percent
    agent.memory_used_bytes = req.memory_used_bytes
    agent.last_heartbeat = now
    agent.last_poll_at = now
    agent.updated_at = now

    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    if source:
        _sync_source_with_agent(source, agent)

    queued_rows = (
        db.query(AgentCommandExecution)
        .filter(
            AgentCommandExecution.agent_id == agent.id,
            AgentCommandExecution.status == "QUEUED",
        )
        .order_by(AgentCommandExecution.created_at.asc())
        .limit(req.max_commands)
        .all()
    )

    commands_out = []
    for row in queued_rows:
        row.status = "RUNNING"
        row.claimed_at = now
        commands_out.append(
            {
                "id": row.id,
                "execution_type": row.execution_type,
                "action": row.action,
                "script_key": row.script_key,
                "interpreter": row.interpreter,
                "script_content": row.script_content,
                "parameters": row.parameters or {},
            }
        )

    db.commit()
    return {
        "agent_id": agent.id,
        "poll_interval_seconds": agent.poll_interval_seconds or 2,
        "commands": commands_out,
    }


@router.post("/{agent_id}/executions/{execution_id}/report")
def agent_report_execution(
    agent_id: str,
    execution_id: str,
    req: AgentExecutionReportRequest,
    x_agent_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Agent reports execution output & structured CBT/config results after running a polled command.
    """
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    _verify_agent_token(agent, x_agent_token)

    exec_row = (
        db.query(AgentCommandExecution)
        .filter(
            AgentCommandExecution.id == execution_id,
            AgentCommandExecution.agent_id == agent.id,
        )
        .first()
    )
    if not exec_row:
        raise HTTPException(status_code=404, detail="Execution record not found")

    now = utc_now_iso()
    exec_row.status = req.status.upper()
    exec_row.exit_code = req.exit_code
    exec_row.stdout = mask_secrets(req.stdout or "")
    exec_row.stderr = mask_secrets(req.stderr or "")
    exec_row.duration_ms = req.duration_ms
    exec_row.completed_at = now

    # Apply any reported CBT / config state updates to SourceAgent & SourceServer
    payload = req.result_payload or {}
    if payload:
        if "active_cbt_backend" in payload and payload["active_cbt_backend"]:
            agent.cbt_backend = str(payload["active_cbt_backend"])
            agent.cbt_capable = bool(payload.get("cbt_capable", agent.cbt_backend != "none"))
            agent.cbt_status = str(payload.get("cbt_status", "ACTIVE" if agent.cbt_capable else "UNSUPPORTED"))
            agent.cbt_mechanism_label = str(
                payload.get("cbt_mechanism_label")
                or (f"Go Native Agent CBT ({agent.cbt_backend})" if agent.cbt_capable else "None")
            )
        if "cbt_available_backends" in payload and isinstance(payload["cbt_available_backends"], list):
            agent.cbt_available_backends = payload["cbt_available_backends"]
        if "tracked_disks" in payload and isinstance(payload["tracked_disks"], list):
            agent.tracked_disks = payload["tracked_disks"]
        if "poll_interval_seconds" in payload and payload["poll_interval_seconds"]:
            agent.poll_interval_seconds = int(payload["poll_interval_seconds"])
        if "agent_version" in payload and payload["agent_version"]:
            agent.agent_version = str(payload["agent_version"])

    agent.last_heartbeat = now
    agent.last_poll_at = now
    agent.updated_at = now

    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()
    if source:
        _sync_source_with_agent(source, agent)

    db.commit()
    return {
        "accepted": True,
        "execution": _serialize_execution(exec_row),
        "agent": _serialize_agent(db, agent),
    }


def _build_live_agent_client(agent: SourceAgent, timeout: int = 30) -> Optional[AgentGrpcClient]:
    if not agent.grpc_endpoint:
        return None
    if settings.execution_mode != "production" and not agent.grpc_endpoint.startswith(("127.0.0.1:", "localhost:")):
        return None
    auth_token = ""
    if agent.auth_token_encrypted:
        try:
            auth_token = decrypt_secret_payload(agent.auth_token_encrypted)
        except Exception:
            auth_token = ""
    return AgentGrpcClient(
        endpoint=agent.grpc_endpoint,
        auth_token=auth_token,
        tls_enabled=agent.tls_enabled,
        timeout=timeout,
    )


@router.get("/{agent_id}/executions")
def list_agent_executions(
    agent_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """Return remote script execution and Agent control history for a specific Source Agent."""
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    rows = (
        db.query(AgentCommandExecution)
        .filter(AgentCommandExecution.agent_id == agent_id)
        .order_by(AgentCommandExecution.created_at.desc())
        .limit(100)
        .all()
    )
    return [_serialize_execution(r) for r in rows]


@router.post("/{agent_id}/execute-script")
def execute_agent_script(
    agent_id: str,
    req: AgentExecuteScriptRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Execute an AutomationScript (or operator-edited script) remotely on a Go Native Agent via gRPC.
    - Supports `save_to_registry=True` to persist script edits back to the Automation Scripts catalog.
    - Enforces `agent_strict_script_allowlist` when enabled in runtime settings.
    - Masks secrets in stdout/stderr and persists full execution & audit history.
    """
    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    if agent.status == "REVOKED":
        raise HTTPException(status_code=409, detail="Cannot execute script on a revoked agent")

    script_row: Optional[AutomationScript] = None
    if req.script_key:
        script_row = (
            db.query(AutomationScript)
            .filter(AutomationScript.script_key == req.script_key)
            .first()
        )
        if not script_row:
            raise HTTPException(status_code=404, detail=f"AutomationScript '{req.script_key}' not found")
        if not script_row.enabled:
            raise HTTPException(status_code=409, detail=f"AutomationScript '{req.script_key}' is disabled")

    if settings.agent_strict_script_allowlist:
        if not script_row or (req.content is not None and req.content.strip() != script_row.content.strip()):
            raise HTTPException(
                status_code=403,
                detail="Strict script allowlist mode is enabled: only unmodified registered Automation Scripts may be executed.",
            )

    raw_content = (req.content if req.content is not None else (script_row.content if script_row else "")).strip()
    if not raw_content:
        raise HTTPException(status_code=400, detail="Script content or valid script_key is required")

    interpreter = (
        req.interpreter
        or (script_row.interpreter if script_row else None)
        or ("powershell" if agent.os_type.lower() == "windows" else "bash")
    )
    script_name = req.script_name or (script_row.name if script_row else "Ad-hoc Remote Script")
    script_key = req.script_key or "custom_inline"

    # Optional: persist operator's inline edits directly back to AutomationScript registry
    script_saved = False
    if req.save_to_registry and script_row and req.content is not None and req.content.strip() != script_row.content.strip():
        script_row.content = raw_content
        script_row.interpreter = interpreter
        script_row.is_customized = raw_content != (script_row.default_content or "").strip()
        script_row.version = (script_row.version or 1) + 1
        script_row.updated_by = user.username
        script_row.updated_at = utc_now_iso()
        script_saved = True

    rendered_content = render_script_template(raw_content, req.variables or {})
    exec_id = f"aex-{uuid.uuid4().hex[:10]}"
    dispatch_mode = _resolve_dispatch_mode(agent, req.dispatch_mode)
    masked_script = mask_secrets(rendered_content)
    safe_params = {
        "timeout_seconds": req.timeout_seconds,
        "variables": {
            k: "***MASKED***" if any(s in k.lower() for s in ("pass", "secret", "token", "key")) else v
            for k, v in (req.variables or {}).items()
        },
        "save_to_registry": script_saved,
    }

    # Default POLL mode: persist QUEUED command in DB for durable outbound Agent pull!
    if dispatch_mode == "POLL":
        exec_row = AgentCommandExecution(
            id=exec_id,
            agent_id=agent.id,
            source_id=agent.source_id,
            execution_type="SCRIPT",
            script_key=script_key,
            script_name=script_name,
            interpreter=interpreter,
            script_content=masked_script,
            action="execute_script",
            dispatch_mode="POLL",
            parameters=safe_params,
            status="QUEUED",
            exit_code=0,
            stdout="",
            stderr="",
            duration_ms=0,
            live_grpc_used=False,
            executed_by=user.username,
            created_at=utc_now_iso(),
        )
        db.add(exec_row)
        record_audit_log(
            db,
            user_id=user.id,
            username=user.username,
            user_role=",".join(user.roles),
            action="AGENT_EXECUTE_SCRIPT_QUEUED",
            resource=f"/api/v1/agents/{agent.id}/execute-script",
            details={
                "execution_id": exec_id,
                "script_key": script_key,
                "interpreter": interpreter,
                "dispatch_mode": "POLL",
                "saved_to_registry": script_saved,
            },
        )
        db.commit()

        final_row = _wait_for_polled_execution(db, agent, exec_id, req.wait_seconds)
        return {
            "execution": _serialize_execution(final_row),
            "dispatch_mode": "POLL",
            "queued": final_row.status in ("QUEUED", "RUNNING"),
            "saved_to_registry": script_saved,
            "live_grpc_used": False,
        }

    # Explicit PUSH mode (direct gRPC ExecuteScript)
    live_grpc_used = False
    rpc_res: Optional[Dict[str, Any]] = None
    client = _build_live_agent_client(agent, timeout=max(30, req.timeout_seconds + 10))
    if client is not None:
        try:
            rpc_res = client.execute_script(
                execution_id=exec_id,
                script_key=script_key,
                interpreter=interpreter,
                content=rendered_content,
                timeout_seconds=req.timeout_seconds,
            )
            live_grpc_used = True
        except Exception as exc:
            if settings.execution_mode == "production":
                raise HTTPException(status_code=502, detail=str(exc))

    if rpc_res is None:
        non_empty_lines = [
            ln.strip() for ln in rendered_content.splitlines() if ln.strip() and not ln.strip().startswith("#")
        ]
        first_cmd = non_empty_lines[0] if non_empty_lines else "(empty)"
        rpc_res = {
            "execution_id": exec_id,
            "status": "SUCCEEDED",
            "exit_code": 0,
            "stdout": (
                f"[SIMULATED AGENT EXEC] agent={agent.agent_name} ({agent.os_type}) "
                f"script_key={script_key} interpreter={interpreter}\n"
                f"Parsed {len(non_empty_lines)} command line(s). First command: {first_cmd}\n"
                f"STATUS=OK"
            ),
            "stderr": "",
            "duration_ms": 28,
            "simulated": True,
        }

    masked_stdout = mask_secrets(str(rpc_res.get("stdout", "")))
    masked_stderr = mask_secrets(str(rpc_res.get("stderr", "")))
    now = utc_now_iso()

    exec_row = AgentCommandExecution(
        id=exec_id,
        agent_id=agent.id,
        source_id=agent.source_id,
        execution_type="SCRIPT",
        script_key=script_key,
        script_name=script_name,
        interpreter=interpreter,
        script_content=masked_script,
        action="execute_script",
        dispatch_mode="PUSH",
        parameters=safe_params,
        status=str(rpc_res.get("status", "SUCCEEDED")),
        exit_code=int(rpc_res.get("exit_code", 0)),
        stdout=masked_stdout,
        stderr=masked_stderr,
        duration_ms=int(rpc_res.get("duration_ms", 0)),
        live_grpc_used=live_grpc_used,
        executed_by=user.username,
        claimed_at=now,
        completed_at=now,
        created_at=now,
    )
    db.add(exec_row)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_EXECUTE_SCRIPT",
        resource=f"/api/v1/agents/{agent.id}/execute-script",
        details={
            "execution_id": exec_id,
            "script_key": script_key,
            "interpreter": interpreter,
            "status": exec_row.status,
            "exit_code": exec_row.exit_code,
            "dispatch_mode": "PUSH",
            "live_grpc_used": live_grpc_used,
            "saved_to_registry": script_saved,
        },
    )
    db.commit()
    return {
        "execution": _serialize_execution(exec_row),
        "dispatch_mode": "PUSH",
        "queued": False,
        "saved_to_registry": script_saved,
        "live_grpc_used": live_grpc_used,
    }


@router.post("/{agent_id}/control")
def control_agent_remote(
    agent_id: str,
    req: AgentControlRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    """
    Remotely control a Go Native Source Agent via gRPC (`ControlAgent`):
    - `update_config`: dynamically change CBT backend, heartbeat interval, or log level
    - `reload`: reload runtime state & re-probe CBT backends
    - `restart`: schedule graceful Agent supervisor restart
    - `self_upgrade`: push air-gapped Control Plane binary URL + SHA-256 to Agent
    """
    allowed_actions = {"update_config", "reload", "restart", "self_upgrade"}
    action = req.action.strip().lower()
    if action not in allowed_actions:
        raise HTTPException(status_code=400, detail=f"Unsupported control action '{req.action}'. Allowed: {sorted(allowed_actions)}")

    agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Source agent not found")
    source = db.query(SourceServer).filter(SourceServer.id == agent.source_id).first()

    rpc_payload: Dict[str, Any] = {"action": action}
    if req.preferred_cbt_backend:
        rpc_payload["preferred_cbt_backend"] = req.preferred_cbt_backend
    if req.heartbeat_interval_seconds:
        rpc_payload["heartbeat_interval_seconds"] = req.heartbeat_interval_seconds
    if req.log_level:
        rpc_payload["log_level"] = req.log_level.upper()

    if action == "self_upgrade":
        manifest = _load_binary_manifest()
        is_win = agent.os_type.lower() == "windows"
        bin_info = next(
            (b for b in manifest.get("binaries", []) if b.get("os_type", "").lower() == ("windows" if is_win else "linux")),
            {},
        )
        fname = bin_info.get(
            "filename",
            "glidestack-agent-windows-amd64.exe" if is_win else "glidestack-agent-linux-amd64",
        )
        cp_url = (req.control_plane_url or settings.control_plane_base_url).rstrip("/")
        rpc_payload["binary_url"] = f"{cp_url}/api/v1/agents/binaries/{fname}"
        rpc_payload["expected_sha256"] = bin_info.get("sha256", "")

    dispatch_mode = _resolve_dispatch_mode(agent, req.dispatch_mode)
    exec_id = f"act-{uuid.uuid4().hex[:10]}"

    # Default POLL mode: enqueue control command in durable DB queue for outbound Agent pull!
    if dispatch_mode == "POLL":
        now = utc_now_iso()
        exec_row = AgentCommandExecution(
            id=exec_id,
            agent_id=agent.id,
            source_id=agent.source_id,
            execution_type="CONTROL",
            script_key="",
            script_name=f"Agent Control: {action}",
            interpreter="agent-poll",
            script_content="",
            action=action,
            dispatch_mode="POLL",
            parameters=rpc_payload,
            status="QUEUED",
            exit_code=0,
            stdout="",
            stderr="",
            duration_ms=0,
            live_grpc_used=False,
            executed_by=user.username,
            created_at=now,
        )
        db.add(exec_row)
        record_audit_log(
            db,
            user_id=user.id,
            username=user.username,
            user_role=",".join(user.roles),
            action="AGENT_CONTROL_QUEUED",
            resource=f"/api/v1/agents/{agent.id}/control",
            details={
                "execution_id": exec_id,
                "control_action": action,
                "dispatch_mode": "POLL",
            },
        )
        db.commit()

        final_row = _wait_for_polled_execution(db, agent, exec_id, req.wait_seconds)
        agent = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
        return {
            "control": {
                "accepted": True,
                "action": action,
                "status": final_row.status,
                "message": final_row.stdout or f"Command '{action}' queued ({exec_id}); Agent will pull on next poll cycle.",
                "active_cbt_backend": agent.cbt_backend,
                "cbt_status": agent.cbt_status,
                "heartbeat_interval_seconds": agent.poll_interval_seconds,
                "agent_version": agent.agent_version,
            },
            "agent": _serialize_agent(db, agent),
            "execution": _serialize_execution(final_row),
            "dispatch_mode": "POLL",
            "queued": final_row.status in ("QUEUED", "RUNNING"),
            "live_grpc_used": False,
        }

    # Explicit PUSH mode (direct gRPC ControlAgent)
    live_grpc_used = False
    ctrl_res: Optional[Dict[str, Any]] = None
    client = _build_live_agent_client(agent, timeout=30)
    if client is not None:
        try:
            ctrl_res = client.control_agent(rpc_payload)
            live_grpc_used = True
        except Exception as exc:
            if settings.execution_mode == "production":
                raise HTTPException(status_code=502, detail=str(exc))

    if ctrl_res is None:
        probe_after = _simulated_probe_result(
            agent.os_type,
            req.preferred_cbt_backend or agent.cbt_backend or "auto",
        )
        ctrl_res = {
            "accepted": True,
            "action": action,
            "status": (
                "APPLIED" if action == "update_config"
                else "RELOADED" if action == "reload"
                else "RESTART_SCHEDULED" if action == "restart"
                else "UPGRADE_VERIFIED"
            ),
            "message": f"[SIM] Agent control action '{action}' completed (active_cbt={probe_after['active_backend']})",
            "active_cbt_backend": probe_after["active_backend"],
            "cbt_status": probe_after["cbt_status"],
            "heartbeat_interval_seconds": req.heartbeat_interval_seconds or 15,
            "agent_version": agent.agent_version,
        }

    # Synchronize updated CBT state back to DB
    now = utc_now_iso()
    if ctrl_res.get("active_cbt_backend"):
        agent.cbt_backend = ctrl_res["active_cbt_backend"]
        agent.cbt_capable = agent.cbt_backend != "none"
        agent.cbt_status = ctrl_res.get("cbt_status") or ("ACTIVE" if agent.cbt_capable else "UNSUPPORTED")
        agent.cbt_mechanism_label = (
            f"Go Native Agent CBT ({agent.cbt_backend})" if agent.cbt_capable else "None"
        )
        if agent.cbt_available_backends:
            updated_cands = []
            for c in agent.cbt_available_backends:
                cc = dict(c)
                cc["active"] = cc.get("backend") == agent.cbt_backend
                updated_cands.append(cc)
            agent.cbt_available_backends = updated_cands
    agent.last_heartbeat = now
    agent.updated_at = now
    if source:
        _sync_source_with_agent(source, agent)

    exec_row = AgentCommandExecution(
        id=exec_id,
        agent_id=agent.id,
        source_id=agent.source_id,
        execution_type="CONTROL",
        script_key="",
        script_name=f"Agent Control: {action}",
        interpreter="grpc",
        script_content="",
        action=action,
        dispatch_mode="PUSH",
        parameters=rpc_payload,
        status="SUCCEEDED" if ctrl_res.get("accepted", True) else "FAILED",
        exit_code=0 if ctrl_res.get("accepted", True) else 1,
        stdout=mask_secrets(str(ctrl_res.get("message", ""))),
        stderr="",
        duration_ms=18,
        live_grpc_used=live_grpc_used,
        executed_by=user.username,
        claimed_at=now,
        completed_at=now,
        created_at=now,
    )
    db.add(exec_row)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="AGENT_CONTROL",
        resource=f"/api/v1/agents/{agent.id}/control",
        details={
            "execution_id": exec_id,
            "control_action": action,
            "active_cbt_backend": agent.cbt_backend,
            "dispatch_mode": "PUSH",
            "live_grpc_used": live_grpc_used,
        },
    )
    db.commit()

    return {
        "control": ctrl_res,
        "agent": _serialize_agent(db, agent),
        "execution": _serialize_execution(exec_row),
        "dispatch_mode": "PUSH",
        "queued": False,
        "live_grpc_used": live_grpc_used,
    }
