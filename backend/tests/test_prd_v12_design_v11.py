import hashlib
import os
from pathlib import Path
from unittest.mock import patch
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import (
    ROLE_CUTOVER_APPROVER,
    ROLE_CUTOVER_OPERATOR,
    ROLE_MIGRATION_OPERATOR,
)
from app.main import app
from app.seed import seed_initial_data
from app.worker.adaptation.engine import GuestAdaptationEngine
from app.worker.harvester.client import HarvesterAdapter
from app.worker.replication.hashmap import apply_hash_delta, compute_file_digest
from tests.test_p2v_platform import LocalAsgiTestClient


@pytest.fixture(scope="module")
def v12_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def test_t04_hash_delta_changed_zero_last_block_and_immutability(tmp_path):
    """
    Detailed Design v1.1 Section 8.2 & T04:
    - Fixed-block SHA-256 hash delta
    - Handles changed non-zero block, explicit all-zero overwrite block, and non-aligned last partial block
    - Preserves immutable base file digest
    - Rejects size mismatch with FULL_COPY_REQUIRED and refuses overwriting existing output
    """
    block_size = 4096
    # 3 full blocks + 512-byte partial last block
    base_data = bytearray(b"A" * block_size + b"B" * block_size + b"C" * block_size + b"D" * 512)
    snap_data = bytearray(base_data)
    # Block 1: explicitly overwritten with ALL ZEROS
    snap_data[block_size : 2 * block_size] = b"\x00" * block_size
    # Partial last block: modified
    snap_data[3 * block_size :] = b"Z" * 512

    base_file = tmp_path / "000001.raw"
    snap_file = tmp_path / "000002.snap"
    out_file = tmp_path / "000002.raw"
    map_file = tmp_path / "000002.map.json"
    base_file.write_bytes(bytes(base_data))
    snap_file.write_bytes(bytes(snap_data))

    base_sha_before = compute_file_digest(base_file, block_size=block_size)
    res = apply_hash_delta(base_file, snap_file, out_file, block_size=block_size, map_output=map_file)

    assert res["changed_bytes"] == block_size + 512
    assert res["zero_blocks_written"] == 1
    assert res["checksum"] == compute_file_digest(snap_file, block_size=block_size)
    assert out_file.read_bytes() == bytes(snap_data)
    assert compute_file_digest(base_file, block_size=block_size) == base_sha_before
    assert map_file.exists() and res["map_sha256"]

    # No-overwrite protection on existing generation
    with pytest.raises(FileExistsError):
        apply_hash_delta(base_file, snap_file, out_file, block_size=block_size)

    # Size mismatch -> FULL_COPY_REQUIRED
    grown = tmp_path / "grown.snap"
    grown.write_bytes(bytes(snap_data) + b"\x00" * 1024)
    with pytest.raises(ValueError, match="FULL_COPY_REQUIRED"):
        apply_hash_delta(base_file, grown, tmp_path / "000003.raw", block_size=block_size)


def test_t03_guest_adaptation_immutability_and_firmware_guard(tmp_path):
    """
    PRD v1.2 FR-101~104 & T03:
    - Immutable source generation verified (source_sha256 unchanged)
    - Linux and Windows ruleset selection & change manifest
    - BIOS <-> UEFI mismatch blocked (FR-104)
    """
    src_gen = tmp_path / "000001.raw"
    src_gen.write_bytes(b"IMG_HEADER" + (b"\x11" * 16374))
    orig_sha = hashlib.sha256(src_gen.read_bytes()).hexdigest()

    engine_adp = GuestAdaptationEngine()

    # Linux Rocky 9 UEFI
    lnx_res = engine_adp.adapt_disk_image(
        job_id="job-adp-t03",
        disk_id="dsk-01",
        source_generation_path=str(src_gen),
        stage="test",
        generation=1,
        os_type="Linux",
        os_version="Rocky Linux 9.4",
        architecture="x86_64",
        source_firmware="UEFI",
        target_firmware="UEFI",
        partition_style="GPT",
        disk_bus="virtio",
        nic_model="virtio",
    )
    assert lnx_res["ruleset_id"] == "linux-rocky9-v1"
    assert lnx_res["source_immutable_verified"] is True
    assert lnx_res["source_sha256"] == orig_sha
    assert Path(lnx_res["work_image_path"]).exists()
    assert Path(lnx_res["manifest_path"]).exists()

    # Windows Server 2022 UEFI
    win_res = engine_adp.adapt_disk_image(
        job_id="job-adp-t03",
        disk_id="dsk-02",
        source_generation_path=str(src_gen),
        stage="final",
        generation=2,
        os_type="Windows",
        os_version="Microsoft Windows Server 2022 Datacenter",
        architecture="x86_64",
        source_firmware="UEFI",
        target_firmware="UEFI",
        partition_style="GPT",
        disk_bus="virtio",
        nic_model="virtio",
    )
    assert win_res["ruleset_id"] == "windows-ws2022-v1"
    assert win_res["source_immutable_verified"] is True
    assert any(c["rule"] == "windows_virtio_storage_driver" for c in win_res["changes"])

    # FR-104: Automatic BIOS -> UEFI conversion must be blocked
    with pytest.raises(RuntimeError, match="FIRMWARE_MISMATCH_BLOCKED"):
        engine_adp.adapt_disk_image(
            job_id="job-adp-t03",
            disk_id="dsk-03",
            source_generation_path=str(src_gen),
            stage="test",
            generation=1,
            os_type="Linux",
            os_version="Ubuntu 24.04.1 LTS",
            architecture="x86_64",
            source_firmware="BIOS",
            target_firmware="UEFI",
            partition_style="MBR",
            disk_bus="virtio",
            nic_model="virtio",
        )


def test_idempotency_conflict_409_and_plan_hash_invalidation(v12_client):
    """
    Detailed Design v1.1 Section 5 & PRD v1.2 Section 3:
    - Same Idempotency-Key + different payload -> HTTP 409 Conflict
    - Plan update increments version, changes spec_hash, and invalidates prior CutoverApproval
    """
    idem_hdr = {"Idempotency-Key": "v12-plan-conflict-key-001"}
    payload_a = {
        "name": "v12-hash-delta-plan",
        "source_id": "src-lnx-001",
        "target": {
            "vm_name": "v12-hashdelta-vm",
            "cpu": 4,
            "memory_gib": 16,
            "storage_class": "harvester-longhorn",
        },
        "replication_policy": {
            "initial_copy": True,
            "incremental_copy": "required",
            "replication_mode": "hash_delta",
            "cutover_mode": "two_stage",
            "max_downtime_seconds": 900,
        },
    }
    res_a1 = v12_client.post("/api/v1/migration-plans", json=payload_a, headers=idem_hdr)
    assert res_a1.status_code == 201
    plan = res_a1.json()
    assert plan["version"] == 1
    assert len(plan["spec_hash"]) == 64

    # Same key + different payload -> HTTP 409
    payload_b = {**payload_a, "name": "different-name-same-key"}
    res_conflict = v12_client.post("/api/v1/migration-plans", json=payload_b, headers=idem_hdr)
    assert res_conflict.status_code == 409
    assert "IDEMPOTENCY_PAYLOAD_CONFLICT" in res_conflict.json()["detail"]

    # Execute plan -> produces test adaptation + test image + CUTOVER_PENDING
    ex = v12_client.post(f"/api/v1/migration-plans/{plan['id']}/execute")
    assert ex.status_code == 201
    job_id = ex.json()["job_id"]
    assert ex.json()["state"] == "CUTOVER_PENDING"

    # Verify Guest Adaptation report exists for stage='test'
    adps = v12_client.get(f"/api/v1/jobs/{job_id}/adaptations").json()
    assert len(adps) >= 1
    assert all(a["stage"] == "test" and a["source_immutable_verified"] for a in adps)

    # Approve Cutover as Cutover Approver
    approver_hdr = {"X-User-Role": ROLE_CUTOVER_APPROVER, "X-User-Name": "cutover_approver"}
    apr = v12_client.post(
        f"/api/v1/jobs/{job_id}/cutover/approve",
        json={
            "approval_note": "Approved v1",
            "acknowledge_write_freeze": True,
            "recovery_owner": "sre-lead",
            "expected_plan_hash": plan["spec_hash"],
        },
        headers=approver_hdr,
    )
    assert apr.status_code == 200
    assert apr.json()["plan_hash"] == plan["spec_hash"]

    # Cutover Approver MUST NOT be able to execute cutover (403 RBAC)
    forbid_exec = v12_client.post(
        f"/api/v1/jobs/{job_id}/cutover/execute",
        json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "switch_dns_and_vip": True},
        headers=approver_hdr,
    )
    assert forbid_exec.status_code == 403

    # Modify plan -> invalidates prior Cutover Approval!
    patched = v12_client.patch(
        f"/api/v1/migration-plans/{plan['id']}",
        json={"target": {"vm_name": "v12-hashdelta-vm", "cpu": 6, "memory_gib": 16, "storage_class": "harvester-longhorn"}},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["spec_hash"] != plan["spec_hash"]
    assert patched.json()["invalidated_approvals"] == 1

    # Executing cutover now MUST fail with 409 because plan changed after approval
    op_hdr = {"X-User-Role": ROLE_CUTOVER_OPERATOR, "X-User-Name": "cutover_lead"}
    blocked_exec = v12_client.post(
        f"/api/v1/jobs/{job_id}/cutover/execute",
        json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "switch_dns_and_vip": True},
        headers=op_hdr,
    )
    assert blocked_exec.status_code == 409

    # Re-approve with v2 hash and test Separation of Duties + Final Adaptation/Import + Production Write Rollback Guard
    prev_sod = settings.cutover_enforce_sod
    settings.cutover_enforce_sod = True
    try:
        # With SoD enabled, Cutover Operator cannot approve
        sod_forbid = v12_client.post(
            f"/api/v1/jobs/{job_id}/cutover/approve",
            json={"approval_note": "Self approve attempt", "acknowledge_write_freeze": True},
            headers=op_hdr,
        )
        assert sod_forbid.status_code == 403

        # Cutover Approver approves v2
        apr2 = v12_client.post(
            f"/api/v1/jobs/{job_id}/cutover/approve",
            json={"approval_note": "Approved v2", "acknowledge_write_freeze": True, "expected_plan_hash": patched.json()["spec_hash"]},
            headers=approver_hdr,
        )
        assert apr2.status_code == 200

        # Cutover Operator executes Cutover -> produces final adaptation + final DiskImage + production_writes_started_at
        exec_ok = v12_client.post(
            f"/api/v1/jobs/{job_id}/cutover/execute",
            json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "switch_dns_and_vip": True},
            headers=op_hdr,
        )
        assert exec_ok.status_code == 200
        assert exec_ok.json()["state"] == "COMPLETED"
    finally:
        settings.cutover_enforce_sod = prev_sod

    # Verify both 'test' and 'final' Guest Adaptation reports & DiskImages exist cleanly separated!
    all_adps = v12_client.get(f"/api/v1/jobs/{job_id}/adaptations").json()
    stages = {a["stage"] for a in all_adps}
    assert stages == {"test", "final"}

    all_imgs = [i for i in v12_client.get("/api/v1/targets/images").json() if i["job_id"] == job_id]
    img_stages = {i["image_stage"] for i in all_imgs}
    assert img_stages == {"test", "final"}

    # Verify production_writes_started_at recorded and automatic rollback blocked (409)
    c_stat = v12_client.get(f"/api/v1/jobs/{job_id}/cutover/status").json()
    assert c_stat["production_writes_started_at"] != ""
    rb_auto = v12_client.post(
        f"/api/v1/jobs/{job_id}/rollback/execute",
        json={"rollback_mode": "READ_ONLY_UNTIL_VALIDATED", "acknowledge_data_divergence_risk": False},
        headers=op_hdr,
    )
    assert rb_auto.status_code == 409
    assert "ROLLBACK_AUTO_FORBIDDEN_AFTER_PROD_WRITES" in rb_auto.json()["detail"]


def test_source_fence_unknown_blocks_target_boot_and_new_endpoints(v12_client):
    """
    Detailed Design v1.1 Section 10.1, 10.4, 11, 12, 15:
    - SOURCE_FENCE_UNKNOWN blocks target VM production boot
    - Compatibility Matrix, Harvester Capabilities, Cursor-based Events, and Ownership Conflict check
    """
    # 1. Compatibility Matrix & Cluster Capability Profile
    mx = v12_client.get("/api/v1/compatibility-matrix?priority=P0")
    assert mx.status_code == 200
    assert mx.json()["summary"]["p0_candidates"] >= 8
    assert all(r["priority"] == "P0" for r in mx.json()["matrix"])

    cap = v12_client.get("/api/v1/targets/harvester/capabilities")
    assert cap.status_code == 200
    assert any(sc["name"] == "harvester-longhorn" and sc["priority"] == "P0" for sc in cap.json()["storage_classes"])

    # 2. Cursor pagination on /jobs/job-001/events
    ev_page1 = v12_client.get("/api/v1/jobs/job-001/events?limit=2")
    assert ev_page1.status_code == 200
    assert len(ev_page1.json()) <= 2

    # 3. Harvester RESOURCE_OWNERSHIP_CONFLICT detection (T10)
    harvester = HarvesterAdapter()
    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch.object(
            harvester,
            "_api_request",
            return_value=(200, {"metadata": {"name": "img-owned", "labels": {"migration.infinitystack.io/job": "other-job"}}}),
        ):
            with pytest.raises(RuntimeError, match="RESOURCE_OWNERSHIP_CONFLICT"):
                harvester.register_virtual_machine_image(
                    image_name="img-owned",
                    namespace="default",
                    staging_url="https://staging.internal/img.qcow2",
                    checksum="abc",
                    job_id="my-job",
                )
    finally:
        settings.execution_mode = prev_mode

    # 4. SOURCE_FENCE_UNKNOWN prevents production switch
    p = v12_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "fence-unknown-plan",
            "source_id": "src-lnx-001",
            "target": {"vm_name": "fence-unknown-vm", "cpu": 4, "memory_gib": 8},
        },
    ).json()
    ex = v12_client.post(f"/api/v1/migration-plans/{p['id']}/execute").json()
    jid = ex["job_id"]
    approver_hdr = {"X-User-Role": ROLE_CUTOVER_APPROVER, "X-User-Name": "cutover_approver"}
    op_hdr = {"X-User-Role": ROLE_CUTOVER_OPERATOR, "X-User-Name": "cutover_lead"}
    v12_client.post(
        f"/api/v1/jobs/{jid}/cutover/approve",
        json={"approval_note": "OK", "acknowledge_write_freeze": True},
        headers=approver_hdr,
    )
    res_fence = v12_client.post(
        f"/api/v1/jobs/{jid}/cutover/execute",
        json={"fence_action": "UNKNOWN", "source_fencing_verified": False},
        headers=op_hdr,
    )
    assert res_fence.status_code == 200
    assert res_fence.json()["error_code"] == "SOURCE_FENCE_UNKNOWN"
    assert res_fence.json()["state"] == "NEEDS_ATTENTION"
