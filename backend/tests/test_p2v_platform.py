import asyncio
import json
import os
from typing import Any, Dict, Optional
from urllib.parse import urlsplit
import pytest

# Point to isolated test SQLite DB before importing app
os.environ["DATABASE_URL"] = "sqlite:///./test_p2v_platform.db"
os.environ["EXECUTION_MODE"] = "simulation"

from app.main import app  # noqa: E402
from app.core.database import Base, engine, SessionLocal  # noqa: E402
from app.core.security import mask_secrets, ROLE_VIEWER, ROLE_MIGRATION_OPERATOR, ROLE_CUTOVER_OPERATOR  # noqa: E402
from app.models.entities import SourceCredential, OutboxEvent  # noqa: E402
from app.seed import seed_initial_data  # noqa: E402
from app.worker.conversion.qemu_img import convert_image_to_qcow2  # noqa: E402
from app.worker.adapters.linux.snapshot import verify_linux_snapshot_health  # noqa: E402


class AsgiResponse:
    def __init__(self, status_code: int, body: bytes, headers: Dict[str, str]):
        self.status_code = status_code
        self.content = body
        self.headers = headers

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8")) if self.content else None


class LocalAsgiTestClient:
    """Zero-dependency ASGI TestClient compatible with airgapped environments without httpx."""

    def __init__(self, asgi_app):
        self.app = asgi_app

    def request(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> AsgiResponse:
        parsed = urlsplit(path)
        body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        raw_headers = [(b"host", b"testserver")]
        if json_body is not None:
            raw_headers.append((b"content-type", b"application/json"))
            raw_headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))
        if headers:
            for k, v in headers.items():
                raw_headers.append((k.lower().encode("ascii"), v.encode("utf-8")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed.path,
            "raw_path": parsed.path.encode("utf-8"),
            "query_string": parsed.query.encode("utf-8"),
            "headers": raw_headers,
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
        }

        status_code = 500
        resp_headers: Dict[str, str] = {}
        resp_chunks = []
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status_code, resp_headers
            if message["type"] == "http.response.start":
                status_code = message["status"]
                resp_headers = {
                    k.decode("latin1"): v.decode("latin1") for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                resp_chunks.append(message.get("body", b""))

        asyncio.run(self.app(scope, receive, send))
        return AsgiResponse(status_code, b"".join(resp_chunks), resp_headers)

    def get(self, path: str, headers: Optional[Dict[str, str]] = None) -> AsgiResponse:
        return self.request("GET", path, headers=headers)

    def post(
        self,
        path: str,
        json: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> AsgiResponse:
        return self.request("POST", path, json_body=json, headers=headers)

    def patch(
        self,
        path: str,
        json: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> AsgiResponse:
        return self.request("PATCH", path, json_body=json, headers=headers)

    def delete(self, path: str, headers: Optional[Dict[str, str]] = None) -> AsgiResponse:
        return self.request("DELETE", path, headers=headers)


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()
    if os.path.exists("./test_p2v_platform.db"):
        try:
            os.remove("./test_p2v_platform.db")
        except OSError:
            pass


def test_health_and_dashboard_metrics(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    dash = client.get("/api/v1/dashboard/metrics")
    assert dash.status_code == 200
    data = dash.json()
    assert data["total_source_servers"] >= 4
    assert data["linux_sources"] >= 2
    assert data["windows_sources"] >= 2
    assert "replication_throughput_mbps" in data
    assert "replication_iops" in data
    assert "worker_metrics" in data
    assert "harvester_image_summary" in data


def test_source_registration_credential_encryption_and_discovery(client):
    create_res = client.post(
        "/api/v1/sources",
        json={
            "hostname": "fin-core-ubuntu24.corp.internal",
            "os_type": "Linux",
            "address": "10.20.30.55",
            "port": 22,
            "connection_method": "SSH",
            "username": "root",
            "secret_payload": "SUPER_SECRET_SSH_PRIVATE_KEY_9999",
            "os_version_hint": "Ubuntu 24.04.1 LTS",
            "simulation_profile": "standard",
        },
    )
    assert create_res.status_code == 201
    src_id = create_res.json()["id"]

    # Verify credential is encrypted in DB (never plaintext per PRD Section 15.2)
    db = SessionLocal()
    cred = db.query(SourceCredential).filter(SourceCredential.source_id == src_id).first()
    assert cred is not None
    assert "SUPER_SECRET_SSH_PRIVATE_KEY_9999" not in cred.encrypted_payload
    assert cred.encrypted_payload.startswith("enc:v2:")
    db.close()

    # Run Discovery
    disc_res = client.post(f"/api/v1/sources/{src_id}/discovery")
    assert disc_res.status_code == 200
    disc_body = disc_res.json()
    assert disc_body["source"]["firmware_type"] == "UEFI"
    assert disc_body["source"]["partition_style"] == "GPT"
    assert disc_body["source"]["support_grade"] == "Supported"
    # 2 internal disks selected, 1 external SAN LUN excluded per PRD Section 1.3
    assert disc_body["source"]["internal_disk_count"] == 2
    assert disc_body["source"]["total_disk_count"] == 3


def test_bitlocker_and_non_cbt_precheck_restrictions(client):
    # Seeded src-win-002 has BitLocker enabled -> Precheck must be BLOCKED (PRD Section 7.4)
    pre_res = client.get("/api/v1/sources/src-win-002/precheck")
    assert pre_res.status_code == 200
    pre_data = pre_res.json()
    assert pre_data["encryption_type"] == "BitLocker"
    assert pre_data["precheck_status"] == "BLOCKED"

    # Register a non-LVM / non-CBT Linux server and verify plan precheck blocks required incremental sync (PRD Section 8.3)
    src_no_cbt = client.post(
        "/api/v1/sources",
        json={
            "hostname": "raw-ext4-nocbt.corp.internal",
            "os_type": "Linux",
            "address": "10.20.40.10",
            "port": 22,
            "simulation_profile": "non_lvm_no_cbt",
        },
    ).json()
    plan_no_cbt = client.post(
        "/api/v1/migration-plans",
        json={
            "name": "plan-requiring-cbt-on-non-cbt-host",
            "source_id": src_no_cbt["id"],
            "target": {"vm_name": "nocbt-vm", "cpu": 4, "memory_gib": 8},
            "replication_policy": {
                "initial_copy": True,
                "incremental_copy": "required",
                "cutover_required": True,
            },
        },
    ).json()
    plan_check = client.post(f"/api/v1/migration-plans/{plan_no_cbt['id']}/precheck")
    assert plan_check.status_code == 200
    assert plan_check.json()["precheck_status"] == "FAILED"
    assert plan_check.json()["status"] == "BLOCKED"


def test_idempotency_key_and_transactional_outbox(client):
    headers = {"Idempotency-Key": "p2v-plan-20261113-idem-001"}
    payload = {
        "name": "idem-windows-2025-plan",
        "source_id": "src-win-001",
        "target": {
            "platform": "harvester",
            "namespace": "default",
            "vm_name": "idem-win2025-vm",
            "cpu": 8,
            "memory_gib": 16,
        },
    }
    res1 = client.post("/api/v1/migration-plans", json=payload, headers=headers)
    res2 = client.post("/api/v1/migration-plans", json=payload, headers=headers)
    assert res1.status_code == 201
    assert res1.json()["id"] == res2.json()["id"]

    plan_id = res1.json()["id"]
    exec_headers = {"Idempotency-Key": "p2v-exec-20261113-idem-001"}
    exec1 = client.post(f"/api/v1/migration-plans/{plan_id}/execute", headers=exec_headers)
    exec2 = client.post(f"/api/v1/migration-plans/{plan_id}/execute", headers=exec_headers)
    assert exec1.status_code == 201
    assert exec1.json()["job_id"] == exec2.json()["job_id"]
    assert exec1.json()["state"] == "CUTOVER_PENDING"

    # Verify OutboxEvent payload contains no credentials (PRD Section 5.1)
    db = SessionLocal()
    outbox = db.query(OutboxEvent).filter(OutboxEvent.id == exec1.json()["outbox_event_id"]).first()
    assert outbox is not None
    assert outbox.status == "PUBLISHED"
    assert outbox.payload["schema_version"] == "1.0"
    for forbidden_key in ("password", "private_key", "secret_payload", "harvester_token"):
        assert forbidden_key not in outbox.payload
    db.close()


def test_qemu_live_disk_guard_and_snapshot_overflow():
    # PRD Section 3.3.G: qemu-img must forbid converting an un-snapshotted live disk
    with pytest.raises(RuntimeError, match="QEMU_LIVE_DISK_FORBIDDEN"):
        convert_image_to_qcow2(
            source_image_path="/tmp/nonexistent.raw",
            target_qcow2_path="/tmp/out.qcow2",
            snapshot_verified=False,
        )

    # PRD Section 7.2: LVM COW Snapshot at 100% must trigger SNAPSHOT_OVERFLOW and be non-retryable
    overflow_check = verify_linux_snapshot_health({"cow_usage_percent": 100.0})
    assert overflow_check["valid"] is False
    assert overflow_check["error_code"] == "SNAPSHOT_OVERFLOW"
    assert overflow_check["is_retryable"] is False


def test_job_pause_resume_and_checkpoints(client):
    chk_res = client.get("/api/v1/jobs/job-001/checkpoints")
    assert chk_res.status_code == 200
    assert len(chk_res.json()["checkpoints"]) >= 2
    assert len(chk_res.json()["snapshots"]) >= 2

    pause_res = client.post("/api/v1/jobs/job-001/pause")
    assert pause_res.status_code == 200
    assert pause_res.json()["state"] == "PAUSED"

    resume_res = client.post("/api/v1/jobs/job-001/resume")
    assert resume_res.status_code == 200
    assert resume_res.json()["state"] == "CUTOVER_PENDING"


def test_rbac_and_full_14_step_cutover_workflow(client):
    # 1. Migration Operator or Viewer MUST be forbidden from approving Cutover (PRD Section 14.5 & 15.1)
    forbidden_res = client.post(
        "/api/v1/jobs/job-001/cutover/approve",
        json={"approval_note": "Unauthorized attempt", "acknowledge_write_freeze": True},
        headers={"X-User-Role": ROLE_MIGRATION_OPERATOR, "X-User-Name": "operator"},
    )
    assert forbidden_res.status_code == 403

    viewer_res = client.post(
        "/api/v1/jobs/job-001/cutover/prepare",
        json={"verify_cbt_continuity": True, "estimated_downtime_minutes": 5},
        headers={"X-User-Role": ROLE_VIEWER, "X-User-Name": "viewer"},
    )
    assert viewer_res.status_code == 403

    # 2. Cutover Operator prepares, approves, and executes Cutover
    cutover_headers = {"X-User-Role": ROLE_CUTOVER_OPERATOR, "X-User-Name": "cutover_lead"}
    prep_res = client.post(
        "/api/v1/jobs/job-001/cutover/prepare",
        json={"verify_cbt_continuity": True, "estimated_downtime_minutes": 5},
        headers=cutover_headers,
    )
    assert prep_res.status_code == 200

    app_res = client.post(
        "/api/v1/jobs/job-001/cutover/approve",
        json={"approval_note": "Maintenance window approved", "acknowledge_write_freeze": True},
        headers=cutover_headers,
    )
    assert app_res.status_code == 200
    assert app_res.json()["cutover_approved_by"] == "cutover_lead"

    exec_res = client.post(
        "/api/v1/jobs/job-001/cutover/execute",
        json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "switch_dns_and_vip": True},
        headers=cutover_headers,
    )
    assert exec_res.status_code == 200
    assert exec_res.json()["state"] == "COMPLETED"
    assert exec_res.json()["cutover_state"] == "COMPLETED"

    # 3. Verify Rollback Divergence Guard (PRD Section 9.3):
    rb_blocked = client.post(
        "/api/v1/jobs/job-001/rollback/execute",
        json={
            "rollback_mode": "OPERATOR_ACKNOWLEDGED_DIVERGENCE",
            "acknowledge_data_divergence_risk": False,
        },
        headers=cutover_headers,
    )
    assert rb_blocked.status_code == 409


def test_secret_masking_in_logs():
    raw = "Connecting with password=MySecretPass123 and Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"
    masked = mask_secrets(raw)
    assert "MySecretPass123" not in masked
    assert "eyJhbGciOiJIUzI1NiJ9" not in masked
    assert "***MASKED***" in masked
