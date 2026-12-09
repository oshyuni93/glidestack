import hashlib
import os
import socket
import subprocess
import time
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import encrypt_secret_payload
from app.main import app
from app.models.entities import SourceAgent
from app.seed import seed_initial_data
from app.worker.agent_grpc.client import AgentGrpcClient
from tests.test_p2v_platform import LocalAsgiTestClient


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def phase2_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def _admin_headers(client: LocalAsgiTestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "master77!!"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_airgapped_go_agent_binaries_manifest_and_download(phase2_client):
    hdr = _admin_headers(phase2_client)
    res = phase2_client.get("/api/v1/agents/binaries", headers=hdr)
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == "2.0.0-go-grpc"
    bins = {b["filename"]: b for b in data["binaries"]}
    assert "glidestack-agent-linux-amd64" in bins
    assert "glidestack-agent-windows-amd64.exe" in bins
    assert bins["glidestack-agent-linux-amd64"]["available"] is True
    assert bins["glidestack-agent-windows-amd64.exe"]["available"] is True

    # Download Linux binary and verify SHA-256 integrity
    dl = phase2_client.get("/api/v1/agents/binaries/glidestack-agent-linux-amd64")
    assert dl.status_code == 200
    actual_sha = hashlib.sha256(dl.content).hexdigest()
    assert actual_sha == bins["glidestack-agent-linux-amd64"]["sha256"]


def test_enrollment_token_register_heartbeat_and_continuity_loss(phase2_client):
    hdr = _admin_headers(phase2_client)

    # 1. Issue one-time enrollment token for src-lnx-002 (initially agentless SSH)
    tok_res = phase2_client.post(
        "/api/v1/agents/tokens",
        json={"source_id": "src-lnx-002", "preferred_cbt_backend": "lvm_thin_delta", "ttl_minutes": 30},
        headers=hdr,
    )
    assert tok_res.status_code == 201
    tok_data = tok_res.json()
    raw_token = tok_data["enrollment_token"]
    assert raw_token.startswith("gsa_")
    assert "glidestack-agent-linux-amd64" in tok_data["recommended_command"]

    # 2. Register agent with one-time token
    reg_res = phase2_client.post(
        "/api/v1/agents/register",
        json={
            "enrollment_token": raw_token,
            "source_id": "src-lnx-002",
            "agent_name": "glidestack-agent-rhel8",
            "hostname": "legacy-billing-rhel8.corp.internal",
            "os_type": "Linux",
            "architecture": "amd64",
            "agent_version": "2.0.0-go-grpc",
            "grpc_endpoint": "10.20.10.15:50052",
            "grpc_port": 50052,
            "tls_enabled": False,
            "cbt_capable": True,
            "cbt_backend": "lvm_thin_delta",
            "cbt_status": "ACTIVE",
            "cbt_mechanism_label": "Go Native Agent CBT (lvm_thin_delta)",
        },
    )
    assert reg_res.status_code == 201
    agent = reg_res.json()
    agent_id = agent["id"]
    agent_auth_token = agent["agent_auth_token"]
    assert agent["cbt_backend"] == "lvm_thin_delta"

    # 3. Reusing the one-time token must fail (409)
    reuse_res = phase2_client.post(
        "/api/v1/agents/register",
        json={
            "enrollment_token": raw_token,
            "source_id": "src-lnx-002",
            "grpc_endpoint": "10.20.10.15:50052",
        },
    )
    assert reuse_res.status_code == 409

    # 4. Invalid X-Agent-Token rejected on heartbeat
    bad_hb = phase2_client.post(
        f"/api/v1/agents/{agent_id}/heartbeat",
        json={"status": "ONLINE"},
        headers={"X-Agent-Token": "wrong-secret"},
    )
    assert bad_hb.status_code == 401

    # 5. Valid heartbeat reporting CONTINUITY_LOST degrades agent & marks source cbt_capable=False
    hb_lost = phase2_client.post(
        f"/api/v1/agents/{agent_id}/heartbeat",
        json={"status": "ONLINE", "cbt_capable": False, "cbt_backend": "lvm_thin_delta", "cbt_status": "CONTINUITY_LOST"},
        headers={"X-Agent-Token": agent_auth_token},
    )
    assert hb_lost.status_code == 200
    assert hb_lost.json()["status"] == "DEGRADED"

    src_after = phase2_client.get("/api/v1/sources/src-lnx-002", headers=hdr).json()
    assert src_after["cbt_capable"] is False

    # 6. Revoke agent restores SSH connection method
    rev = phase2_client.delete(f"/api/v1/agents/{agent_id}", headers=hdr)
    assert rev.status_code == 200
    src_restored = phase2_client.get("/api/v1/sources/src-lnx-002", headers=hdr).json()
    assert src_restored["connection_method"] == "SSH"
    assert src_restored["agent_id"] is None


def test_live_go_native_agent_grpc_streaming_and_pipeline_e2e(phase2_client, tmp_path):
    """
    Launch the real compiled Go native binary (`glidestack-agent-linux-amd64`),
    invoke live gRPC ProbeCBT, GetChangedBlocks, StreamBlocks (with gzip + SHA-256 RAW patching),
    and execute a Migration Job through Orchestrator Step 5 (INCREMENTAL_SYNC) using live gRPC streaming!
    """
    hdr = _admin_headers(phase2_client)
    bin_path = os.path.join(settings.agent_binaries_dir, "glidestack-agent-linux-amd64")
    assert os.path.exists(bin_path), f"Compiled Go binary missing at {bin_path}"

    port = _find_free_port()
    live_token = "live-e2e-grpc-secret-2026"
    proc = subprocess.Popen(
        [
            bin_path,
            "--simulate",
            "--simulate-os", "Linux",
            "--listen", f"127.0.0.1:{port}",
            "--auth-token", live_token,
            "--cbt-backend", "auto",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    try:
        client = AgentGrpcClient(endpoint=f"127.0.0.1:{port}", auth_token=live_token, timeout=5)
        ready = False
        for _ in range(30):
            try:
                h = client.health_check()
                if h.get("agent_version") == "2.0.0-go-grpc":
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "Go Native Agent binary did not become ready in time"

        # Register a fresh source server and deploy/bind it to the live Go Agent gRPC endpoint
        src_res = phase2_client.post(
            "/api/v1/sources",
            json={
                "hostname": "live-go-agent-node.corp.internal",
                "os_type": "Linux",
                "address": "127.0.0.1",
                "port": 22,
                "connection_method": "Agent",
            },
            headers=hdr,
        )
        assert src_res.status_code == 201
        src_id = src_res.json()["id"]

        # Issue token & register pointing to our live 127.0.0.1:<port> Go binary
        tok = phase2_client.post(
            "/api/v1/agents/tokens",
            json={"source_id": src_id, "preferred_cbt_backend": "auto"},
            headers=hdr,
        ).json()["enrollment_token"]

        reg = phase2_client.post(
            "/api/v1/agents/register",
            json={
                "enrollment_token": tok,
                "source_id": src_id,
                "agent_name": "glidestack-agent-live-e2e",
                "hostname": "live-go-agent-node.corp.internal",
                "os_type": "Linux",
                "communication_mode": "PUSH",
                "grpc_endpoint": f"127.0.0.1:{port}",
                "grpc_port": port,
                "cbt_capable": True,
                "cbt_backend": "dm-era",
                "cbt_status": "ACTIVE",
                "cbt_mechanism_label": "Go Native Agent CBT (dm-era)",
            },
        )
        assert reg.status_code == 201
        agent_id = reg.json()["id"]

        # Align stored agent auth token with the live Go binary's static token
        db = SessionLocal()
        try:
            row = db.query(SourceAgent).filter(SourceAgent.id == agent_id).first()
            row.auth_token_encrypted = encrypt_secret_payload(live_token)
            db.commit()
        finally:
            db.close()

        # 1. Live gRPC ProbeCBT via Control Plane API -> switches to blksnap!
        probe_res = phase2_client.post(
            f"/api/v1/agents/{agent_id}/probe-cbt",
            json={"preferred_backend": "blksnap"},
            headers=hdr,
        )
        assert probe_res.status_code == 200
        assert probe_res.json()["live_grpc_used"] is True
        assert probe_res.json()["agent"]["cbt_backend"] == "blksnap"

        # 1b. Live gRPC ExecuteScript (edit AutomationScript + save_to_registry + live run)
        exec_script_res = phase2_client.post(
            f"/api/v1/agents/{agent_id}/execute-script",
            json={
                "script_key": "linux_cbt_probe",
                "interpreter": "bash",
                "content": "#!/usr/bin/env bash\necho 'LIVE_AGENT_SCRIPT_OK'\n",
                "timeout_seconds": 30,
                "save_to_registry": True,
            },
            headers=hdr,
        )
        assert exec_script_res.status_code == 200
        ex_body = exec_script_res.json()
        assert ex_body["live_grpc_used"] is True
        assert ex_body["saved_to_registry"] is True
        assert ex_body["execution"]["status"] == "SUCCEEDED"
        assert "[GO-AGENT SIMULATE]" in ex_body["execution"]["stdout"]

        # Verify AutomationScript was updated in registry, then reset it cleanly
        sc_after = phase2_client.get("/api/v1/scripts/linux_cbt_probe", headers=hdr).json()
        assert sc_after["is_customized"] is True
        assert "LIVE_AGENT_SCRIPT_OK" in sc_after["content"]
        phase2_client.post("/api/v1/scripts/linux_cbt_probe/reset", headers=hdr)

        # 1c. Live gRPC ControlAgent (update_config -> lvm_thin_delta, then self_upgrade, then back to blksnap)
        ctrl_res = phase2_client.post(
            f"/api/v1/agents/{agent_id}/control",
            json={"action": "update_config", "preferred_cbt_backend": "lvm_thin_delta", "heartbeat_interval_seconds": 25, "log_level": "DEBUG"},
            headers=hdr,
        )
        assert ctrl_res.status_code == 200
        assert ctrl_res.json()["live_grpc_used"] is True
        assert ctrl_res.json()["agent"]["cbt_backend"] == "lvm_thin_delta"

        upg_res = phase2_client.post(
            f"/api/v1/agents/{agent_id}/control",
            json={"action": "self_upgrade"},
            headers=hdr,
        )
        assert upg_res.status_code == 200
        assert upg_res.json()["control"]["status"] == "UPGRADE_VERIFIED"

        # Verify executions audit history contains both SCRIPT and CONTROL entries
        hist = phase2_client.get(f"/api/v1/agents/{agent_id}/executions", headers=hdr).json()
        assert len(hist) >= 3
        assert {h["execution_type"] for h in hist} >= {"SCRIPT", "CONTROL"}

        # Switch back to blksnap for subsequent pipeline assertion
        phase2_client.post(
            f"/api/v1/agents/{agent_id}/probe-cbt",
            json={"preferred_backend": "blksnap"},
            headers=hdr,
        )

        # 2. Direct live gRPC StreamBlocks -> real RAW file byte-offset patching & SHA-256 verification
        raw_file = str(tmp_path / "live_patch.raw")
        with open(raw_file, "wb") as f:
            f.write(b"\x00" * (12 * 1024 * 1024))
        delta = client.get_changed_blocks("dsk-live", "gen-0", "gen-1", cbt_backend="blksnap")
        assert delta["continuity_valid"] is True
        assert len(delta["extents"]) == 3

        stream_res = client.stream_blocks_to_file(
            session_id="rpl-e2e-1",
            job_id="job-e2e",
            disk_id="dsk-live",
            snapshot_ref="dsk-live",
            generation_id="gen-1",
            extents=delta["extents"],
            destination_path=raw_file,
            compress_gzip=True,
        )
        assert stream_res["chunks_received"] == 3
        assert stream_res["bytes_patched"] == 2 * 1024 * 1024
        # Verify patched marker bytes exist at exact offset 4 MiB inside the RAW file!
        with open(raw_file, "rb") as f:
            f.seek(4 * 1024 * 1024)
            marker = f.read(32)
        assert b"GLIDESTACK-GO-AGENT-CBT:" in marker

        # 3. Full Migration Plan + Job Pipeline using live Go Agent gRPC streaming in Step 5
        phase2_client.post(f"/api/v1/sources/{src_id}/discovery", headers=hdr)
        plan_res = phase2_client.post(
            "/api/v1/migration-plans",
            json={
                "name": "live-go-agent-plan",
                "source_id": src_id,
                "target": {"vm_name": "live-go-agent-vm", "cpu": 4, "memory_gib": 8},
                "replication_policy": {"incremental_copy": "required"},
            },
            headers={**hdr, "Idempotency-Key": f"idem-live-go-{port}"},
        )
        assert plan_res.status_code == 201
        plan_id = plan_res.json()["id"]

        exec_res = phase2_client.post(
            f"/api/v1/migration-plans/{plan_id}/execute?sync=true",
            headers={**hdr, "Idempotency-Key": f"idem-exec-go-{port}"},
        )
        assert exec_res.status_code in (201, 202)
        job_id = exec_res.json()["job_id"]

        job_detail = phase2_client.get(f"/api/v1/jobs/{job_id}", headers=hdr).json()
        assert job_detail["state"] == "CUTOVER_PENDING"
        assert job_detail["metrics"]["agent_grpc_streamed"] is True
        assert job_detail["metrics"]["cbt_backend"] == "blksnap"

        chks = phase2_client.get(f"/api/v1/jobs/{job_id}/checkpoints", headers=hdr).json()
        assert any("go-agent-grpc-2.0.0-go-grpc" in s["engine_type"] for s in chks["sessions"])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_remote_agent_deploy_endpoint_and_dashboard_summary(phase2_client):
    hdr = _admin_headers(phase2_client)
    dep = phase2_client.post(
        "/api/v1/agents/deploy",
        json={"source_id": "src-lnx-002", "preferred_cbt_backend": "lvm_thin_delta", "grpc_port": 50052},
        headers=hdr,
    )
    assert dep.status_code == 201
    body = dep.json()
    assert body["deployed"] is True
    assert body["agent"]["cbt_backend"] == "lvm_thin_delta"

    dash = phase2_client.get("/api/v1/dashboard/metrics", headers=hdr).json()
    assert dash["agent_summary"]["online_agents"] >= 2
    assert dash["agent_summary"]["cbt_active_agents"] >= 2

    cfg = phase2_client.get("/api/v1/settings", headers=hdr).json()
    assert "Phase 2" in cfg["capture_phase"]
    assert cfg["agent_grpc_service"] == "p2v.agent.v1.AgentControlService"


def test_agent_outbound_polling_queue_and_report_lifecycle(phase2_client):
    """Verify durable Agent Polling (Outbound Pull) queue -> /poll -> /report lifecycle."""
    hdr = _admin_headers(phase2_client)

    # 1. Register a pure POLL mode source & agent (no inbound grpc_endpoint needed!)
    src_id = phase2_client.post(
        "/api/v1/sources",
        json={"hostname": "poll-only-linux.corp.internal", "os_type": "Linux", "address": "10.99.0.10", "port": 22},
        headers=hdr,
    ).json()["id"]

    tok = phase2_client.post(
        "/api/v1/agents/tokens",
        json={"source_id": src_id, "communication_mode": "POLL", "preferred_cbt_backend": "auto"},
        headers=hdr,
    ).json()
    assert "--mode poll" in tok["recommended_command"]
    assert "--listen" not in tok["recommended_command"]

    reg = phase2_client.post(
        "/api/v1/agents/register",
        json={
            "enrollment_token": tok["enrollment_token"],
            "source_id": src_id,
            "agent_name": "glidestack-agent-poll-only",
            "hostname": "poll-only-linux.corp.internal",
            "os_type": "Linux",
            "communication_mode": "POLL",
            "grpc_endpoint": "",
            "cbt_capable": True,
            "cbt_backend": "dm-era",
            "cbt_status": "ACTIVE",
            "cbt_mechanism_label": "Go Native Agent CBT (dm-era)",
        },
    ).json()
    agent_id = reg["id"]
    agent_tok = reg["agent_auth_token"]
    assert reg["communication_mode"] == "POLL"

    # 2. Enqueue a script execution and a control command while agent hasn't polled yet
    q_script = phase2_client.post(
        f"/api/v1/agents/{agent_id}/execute-script",
        json={"script_key": "linux_cbt_probe", "wait_seconds": 0},
        headers=hdr,
    ).json()
    assert q_script["dispatch_mode"] == "POLL"
    assert q_script["queued"] is True
    assert q_script["execution"]["status"] == "QUEUED"
    script_exec_id = q_script["execution"]["id"]

    q_ctrl = phase2_client.post(
        f"/api/v1/agents/{agent_id}/control",
        json={"action": "update_config", "preferred_cbt_backend": "lvm_thin_delta", "heartbeat_interval_seconds": 4, "wait_seconds": 0},
        headers=hdr,
    ).json()
    assert q_ctrl["queued"] is True
    ctrl_exec_id = q_ctrl["execution"]["id"]

    # Pending queue count reflects 2 queued commands
    agt_state = phase2_client.get(f"/api/v1/agents/{agent_id}", headers=hdr).json()
    assert agt_state["pending_commands_count"] == 2

    # 3. Agent polls (max_commands=1) -> atomically claims oldest command (script_exec_id)
    poll1 = phase2_client.post(
        f"/api/v1/agents/{agent_id}/poll",
        json={"max_commands": 1, "status": "ONLINE"},
        headers={"X-Agent-Token": agent_tok},
    )
    assert poll1.status_code == 200
    cmds1 = poll1.json()["commands"]
    assert len(cmds1) == 1
    assert cmds1[0]["id"] == script_exec_id

    # Agent reports script output (with secret masking verified)
    rep1 = phase2_client.post(
        f"/api/v1/agents/{agent_id}/executions/{script_exec_id}/report",
        json={"status": "SUCCEEDED", "exit_code": 0, "stdout": "DM_ERA_MODULE=LOADED password=mysecret123", "duration_ms": 15},
        headers={"X-Agent-Token": agent_tok},
    )
    assert rep1.status_code == 200
    assert "mysecret123" not in rep1.json()["execution"]["stdout"]

    # 4. Agent polls again -> claims control command and reports new CBT backend
    poll2 = phase2_client.post(
        f"/api/v1/agents/{agent_id}/poll",
        json={"max_commands": 1, "status": "ONLINE"},
        headers={"X-Agent-Token": agent_tok},
    ).json()
    assert len(poll2["commands"]) == 1
    assert poll2["commands"][0]["id"] == ctrl_exec_id

    rep2 = phase2_client.post(
        f"/api/v1/agents/{agent_id}/executions/{ctrl_exec_id}/report",
        json={
            "status": "SUCCEEDED",
            "exit_code": 0,
            "stdout": "[POLL] Config updated",
            "duration_ms": 8,
            "result_payload": {
                "cbt_capable": True,
                "active_cbt_backend": "lvm_thin_delta",
                "cbt_status": "ACTIVE",
                "poll_interval_seconds": 4,
            },
        },
        headers={"X-Agent-Token": agent_tok},
    )
    assert rep2.status_code == 200
    assert rep2.json()["agent"]["cbt_backend"] == "lvm_thin_delta"
    assert rep2.json()["agent"]["poll_interval_seconds"] == 4
    assert rep2.json()["agent"]["pending_commands_count"] == 0
