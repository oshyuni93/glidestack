import os
import pytest

os.environ["DATABASE_URL"] = "sqlite:///./test_p2v_platform.db"
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.config import settings  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import (  # noqa: E402
    SourceAgent,
    SourceServer,
    SystemSetting,
)
from app.seed import seed_initial_data  # noqa: E402
from app.services.runtime_settings import (  # noqa: E402
    BOOTSTRAP_SEED_COMPLETED_KEY,
    AGENT_SEED_COMPLETED_KEY,
    load_runtime_settings_from_db,
    sync_runtime_settings_from_db,
)
from tests.test_p2v_platform import LocalAsgiTestClient  # noqa: E402


@pytest.fixture
def isolated_client():
    snapshot = {
        "execution_mode": settings.execution_mode,
        "dns_servers": list(settings.dns_servers),
        "harvester_api_url": settings.harvester_api_url,
        "harvester_namespace": settings.harvester_namespace,
        "harvester_api_token": settings.harvester_api_token,
        "harvester_verify_ssl": settings.harvester_verify_ssl,
        "staging_base_url": settings.staging_base_url,
        "control_plane_base_url": settings.control_plane_base_url,
        "default_storage_class": settings.default_storage_class,
        "cutover_enforce_sod": settings.cutover_enforce_sod,
        "qcow2_compression_enabled": settings.qcow2_compression_enabled,
        "staging_auto_cleanup_intermediates": settings.staging_auto_cleanup_intermediates,
        "windows_staging_smb_share": settings.windows_staging_smb_share,
        "windows_staging_smb_local_path": settings.windows_staging_smb_local_path,
        "windows_staging_smb_username": settings.windows_staging_smb_username,
        "windows_staging_smb_password": settings.windows_staging_smb_password,
    }
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()

    yield LocalAsgiTestClient(app)

    for k, v in snapshot.items():
        setattr(settings, k, v)


def test_runtime_settings_persist_across_restart_and_encrypt_token(isolated_client):
    patch_resp = isolated_client.patch(
        "/api/v1/settings",
        json={
            "execution_mode": "production",
            "dns_servers": ["10.10.0.53", "10.10.0.54"],
            "harvester_api_url": "https://192.168.100.10/",
            "harvester_namespace": "prod-ns",
            "harvester_api_token": "token-secret-xyz-12345",
            "harvester_verify_ssl": False,
            "staging_base_url": "http://172.21.73.106:8000/staging-images",
            "control_plane_base_url": "http://172.21.73.106:8000",
            "default_storage_class": "longhorn-fast",
            "cutover_enforce_sod": True,
        },
    )
    assert patch_resp.status_code == 200
    body = patch_resp.json()
    assert body["harvester_api_url"] == "https://192.168.100.10/"
    assert body["harvester_namespace"] == "prod-ns"
    assert body["harvester_verify_ssl"] is False
    assert body["harvester_token_configured"] is True
    assert body["dns_servers"] == ["10.10.0.53", "10.10.0.54"]
    assert body["default_storage_class"] == "longhorn-fast"
    assert body["cutover_enforce_sod"] is True

    # Verify token is stored encrypted, never plaintext, in system_settings
    db = SessionLocal()
    try:
        token_row = (
            db.query(SystemSetting)
            .filter(SystemSetting.key == "harvester_api_token")
            .first()
        )
        assert token_row is not None
        assert token_row.is_secret is True
        assert token_row.value_json is None
        assert token_row.encrypted_value.startswith("enc:v2:")
        assert "token-secret-xyz-12345" not in token_row.encrypted_value
    finally:
        db.close()

    # Simulate service/process restart by resetting in-memory `settings` back to defaults
    settings.execution_mode = "simulation"
    settings.dns_servers = ["8.8.8.8", "8.8.4.4"]
    settings.harvester_api_url = "https://harvester.infinitystack.internal:6443"
    settings.harvester_namespace = "default"
    settings.harvester_api_token = ""
    settings.harvester_verify_ssl = True
    settings.default_storage_class = "harvester-longhorn"
    settings.cutover_enforce_sod = False

    # Worker/API sync reloads persisted settings from DB
    sync_runtime_settings_from_db()
    assert settings.execution_mode == "production"
    assert settings.dns_servers == ["10.10.0.53", "10.10.0.54"]
    assert settings.harvester_api_url == "https://192.168.100.10/"
    assert settings.harvester_namespace == "prod-ns"
    assert settings.harvester_api_token == "token-secret-xyz-12345"
    assert settings.harvester_verify_ssl is False
    assert settings.default_storage_class == "longhorn-fast"
    assert settings.cutover_enforce_sod is True

    # Updating another field without sending token keeps the persisted encrypted token intact
    patch_resp_2 = isolated_client.patch(
        "/api/v1/settings",
        json={"harvester_namespace": "prod-ns-2"},
    )
    assert patch_resp_2.status_code == 200
    assert patch_resp_2.json()["harvester_namespace"] == "prod-ns-2"
    assert patch_resp_2.json()["harvester_token_configured"] is True

    settings.harvester_api_token = ""
    db = SessionLocal()
    try:
        load_runtime_settings_from_db(db)
    finally:
        db.close()
    assert settings.harvester_api_token == "token-secret-xyz-12345"


def test_seed_does_not_resurrect_deleted_sample_servers_or_agents(isolated_client):
    db = SessionLocal()
    try:
        assert db.query(SourceServer).count() > 0
        assert db.query(SourceAgent).count() > 0
        assert (
            db.query(SystemSetting)
            .filter(SystemSetting.key == BOOTSTRAP_SEED_COMPLETED_KEY)
            .first()
            is not None
        )
        assert (
            db.query(SystemSetting)
            .filter(SystemSetting.key == AGENT_SEED_COMPLETED_KEY)
            .first()
            is not None
        )

        # User deletes all sample agents and sample servers
        db.query(SourceAgent).delete()
        db.query(SourceServer).delete()
        db.commit()

        # Simulate API restart running seed_initial_data again
        seed_initial_data(db)

        assert db.query(SourceServer).count() == 0
        assert db.query(SourceAgent).count() == 0
    finally:
        db.close()


def test_source_registration_blocks_duplicate_hostname_or_address_port(isolated_client):
    payload = {
        "hostname": "bastion-dup-test",
        "os_type": "Linux",
        "address": "192.168.99.10",
        "port": 10022,
        "connection_method": "SSH",
        "auth_type": "ssh_key",
        "username": "ubuntu",
        "secret_payload": "\ufeff-----BEGIN RSA PRIVATE KEY-----\r\nFAKEKEYDATA\r\n-----END RSA PRIVATE KEY-----\r\n",
    }
    first = isolated_client.post("/api/v1/sources", json=payload)
    assert first.status_code == 201
    assert first.json()["auth_type"] == "ssh_key"

    # Exact duplicate (same hostname & address:port) returns 409 Conflict
    dup_same = isolated_client.post("/api/v1/sources", json=payload)
    assert dup_same.status_code == 409

    # Different hostname but same address:port also returns 409 Conflict
    dup_addr = isolated_client.post(
        "/api/v1/sources",
        json={**payload, "hostname": "bastion-dup-test-2"},
    )
    assert dup_addr.status_code == 409

    # Same hostname (case-insensitive) with different IP also returns 409 Conflict
    dup_host = isolated_client.post(
        "/api/v1/sources",
        json={**payload, "hostname": "BASTION-DUP-TEST", "address": "192.168.99.11"},
    )
    assert dup_host.status_code == 409


def test_non_lvm_linux_direct_block_capture_discovery_precheck_and_snapshot():
    import json
    from unittest.mock import MagicMock, patch
    from app.worker.adapters.linux import LinuxCaptureAdapter
    from app.worker.adapters.linux.discovery import run_linux_ssh_discovery
    from app.worker.adapters.linux.snapshot import (
        create_linux_snapshot,
        delete_linux_snapshot,
        verify_linux_snapshot_health,
    )

    lsblk_non_lvm = json.dumps({
        "blockdevices": [
            {
                "name": "vda",
                "type": "disk",
                "size": 10737418240,
                "tran": "virtio",
                "pttype": "gpt",
                "serial": "SN-VDA",
                "model": "VirtIO Disk",
                "children": [
                    {"name": "vda1", "type": "part", "size": 9662610944, "fstype": "ext4", "mountpoint": "/", "uuid": "root-uuid"},
                    {"name": "vda15", "type": "part", "size": 111149056, "fstype": "vfat", "mountpoint": "/boot/efi", "uuid": "efi-uuid"},
                ],
            }
        ]
    })

    executed = []

    def fake_run_ssh(ssh, cmd, timeout=30, sudo=False):
        executed.append(cmd)
        if "os-release" in cmd:
            return 0, "Ubuntu 24.04.3 LTS", ""
        if "uname -r" in cmd:
            return 0, "6.8.0-generic", ""
        if "uname -m" in cmd:
            return 0, "x86_64", ""
        if "nproc" in cmd:
            return 0, "2", ""
        if "/proc/meminfo" in cmd:
            return 0, "MemTotal: 4096000 kB", ""
        if "/sys/firmware/efi" in cmd:
            return 0, "BIOS", ""
        if "lsblk" in cmd:
            return 0, lsblk_non_lvm, ""
        if "vgs " in cmd or "lvs " in cmd or "pvs " in cmd:
            return 0, "", ""
        if "dmsetup" in cmd:
            return 0, "", ""
        if "ip -j addr" in cmd:
            return 0, "[]", ""
        if "test -b" in cmd or cmd == "sync":
            return 0, "", ""
        return 0, "", ""

    fake_ssh = MagicMock()
    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.linux.discovery.open_ssh_client", return_value=fake_ssh), \
             patch("app.worker.adapters.linux.discovery.run_ssh_command", side_effect=fake_run_ssh), \
             patch("app.worker.adapters.linux.snapshot.open_ssh_client", return_value=fake_ssh), \
             patch("app.worker.adapters.linux.snapshot.run_ssh_command", side_effect=fake_run_ssh):

            disc = run_linux_ssh_discovery({"address": "10.0.0.50", "username": "ubuntu", "decrypted_secret": "pw"})
            assert disc["snapshot_capable"] is True
            assert disc["snapshot_mechanism"] == "FS_FREEZE"

            pre = LinuxCaptureAdapter().precheck("src-non-lvm", disc)
            assert pre["overall_status"] == "WARNING"
            snap_chk = next(c for c in pre["checks"] if c["check"] == "SNAPSHOT_CAPABILITY")
            assert snap_chk["status"] == "WARNING"
            assert "FS_FREEZE" in snap_chk["detail"]
            assert "VG free space verified" not in snap_chk["detail"]

            snap = create_linux_snapshot("src-non-lvm", "dsk-vda", {
                "device": "/dev/vda",
                "connection_info": {"address": "10.0.0.50", "username": "ubuntu", "decrypted_secret": "pw"},
                "disk_metadata": {"vg_name": None, "primary_lv_path": None, "primary_mountpoint": "/"},
                "allow_crash_consistent": True,
            })
            assert snap["snapshot_ref"] == "/dev/vda"
            assert snap["mechanism"] == "FS_FREEZE"
            assert snap["consistency_level"] == "Crash-consistent"
            assert snap["cow_usage_percent"] == 0.0
            assert "sync" in executed

            # Health check & cleanup must succeed without running lvs/lvremove on /dev/vda
            health = verify_linux_snapshot_health({
                "connection_info": {"address": "10.0.0.50"},
                "snapshot_ref": "/dev/vda",
                "mechanism": "FS_FREEZE",
            })
            assert health["valid"] is True

            rel = delete_linux_snapshot("/dev/vda", {
                "replication_verified": True,
                "connection_info": {"address": "10.0.0.50"},
                "mechanism": "FS_FREEZE",
            })
            assert rel["status"] == "RELEASED"
            assert not any("lvremove" in c for c in executed)
    finally:
        settings.execution_mode = prev_mode


def test_migration_plan_update_reprecheck_and_delete_guards(isolated_client):
    # Create plan with invalid VM name containing dot -> precheck FAILED/BLOCKED
    create_res = isolated_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "bad-vm-name-plan",
            "source_id": "src-lnx-001",
            "target": {
                "platform": "harvester",
                "namespace": "default",
                "storage_class": "harvester-longhorn",
                "vm_name": "ad-ubuntu24.04-plan-mig",
                "cpu": 2,
                "memory_gib": 4,
                "disk_bus": "virtio",
            },
            "disk_policy": {"include_internal_disks": True, "format": "qcow2"},
            "consistency_policy": {"required_level": "filesystem-consistent", "allow_crash_consistent": False},
            "replication_policy": {
                "initial_copy": True,
                "incremental_copy": "optional",
                "replication_mode": "auto",
                "cutover_required": True,
                "rollback_policy": "READ_ONLY_UNTIL_VALIDATED",
            },
        },
    )
    assert create_res.status_code == 201
    plan_id = create_res.json()["id"]

    pre1 = isolated_client.post(f"/api/v1/migration-plans/{plan_id}/precheck")
    assert pre1.status_code == 200
    assert pre1.json()["precheck_status"] == "FAILED"
    assert pre1.json()["status"] == "BLOCKED"

    # Update VM name to valid RFC 1123 -> version bumps, status resets, re-precheck succeeds
    upd = isolated_client.patch(
        f"/api/v1/migration-plans/{plan_id}",
        json={
            "name": "fixed-vm-name-plan",
            "target": {
                "platform": "harvester",
                "namespace": "default",
                "storage_class": "harvester-longhorn",
                "vm_name": "ad-ubuntu24-04-plan-mig",
                "cpu": 2,
                "memory_gib": 4,
                "disk_bus": "virtio",
            },
        },
    )
    assert upd.status_code == 200
    assert upd.json()["version"] == 2
    assert upd.json()["status"] == "DRAFT"

    pre2 = isolated_client.post(f"/api/v1/migration-plans/{plan_id}/precheck")
    assert pre2.status_code == 200
    assert pre2.json()["precheck_status"] in ("PASSED", "WARNING")
    assert pre2.json()["status"] == "VALIDATED"

    # Deleting a plan with an active job (plan-001 has seeded job-001 in CUTOVER_PENDING) is blocked with 409
    del_active = isolated_client.request("DELETE", "/api/v1/migration-plans/plan-001")
    assert del_active.status_code == 409

    # Deleting our unexecuted plan succeeds
    del_ok = isolated_client.request("DELETE", f"/api/v1/migration-plans/{plan_id}")
    assert del_ok.status_code == 200
    assert del_ok.json()["deleted"] is True


def test_execute_plan_blocks_duplicate_active_job_until_cancelled(isolated_client):
    # plan-002 (src-win-001) has no active job initially
    ex1 = isolated_client.post(
        "/api/v1/migration-plans/plan-002/execute",
        headers={"Idempotency-Key": "exec-click-1"},
    )
    assert ex1.status_code == 201
    first_job_id = ex1.json()["job_id"]

    # Clicking execute again with a new Idempotency-Key must be rejected with 409 Conflict
    ex2 = isolated_client.post(
        "/api/v1/migration-plans/plan-002/execute",
        headers={"Idempotency-Key": "exec-click-2"},
    )
    assert ex2.status_code == 409
    assert first_job_id in ex2.json()["detail"]

    # After cancelling the active job, executing the plan again succeeds
    cancel_res = isolated_client.post(f"/api/v1/jobs/{first_job_id}/cancel")
    assert cancel_res.status_code == 200

    ex3 = isolated_client.post(
        "/api/v1/migration-plans/plan-002/execute",
        headers={"Idempotency-Key": "exec-click-3"},
    )
    assert ex3.status_code == 201
    assert ex3.json()["job_id"] != first_job_id


def test_job_delete_and_ownership_conflict_resolution(isolated_client):
    from app.models.entities import DiskImage, JobState, JobStep, JobStepType, MigrationJob

    # Execute plan-002 to create a job
    ex = isolated_client.post(
        "/api/v1/migration-plans/plan-002/execute",
        headers={"Idempotency-Key": "exec-conflict-test"},
    )
    assert ex.status_code == 201
    jid = ex.json()["job_id"]

    # Simulate RESOURCE_OWNERSHIP_CONFLICT at IMAGE_REGISTRATION
    db = SessionLocal()
    try:
        job = db.query(MigrationJob).filter(MigrationJob.id == jid).first()
        job.state = JobState.NEEDS_ATTENTION.value
        job.current_step = JobStepType.IMAGE_REGISTRATION.value
        job.error_code = "RESOURCE_OWNERSHIP_CONFLICT"
        job.error_message = "RESOURCE_OWNERSHIP_CONFLICT: VirtualMachineImage 'p2v-test-conflict-img' is owned by job 'job-old', not this job."
        job.is_retryable = False
        st = db.query(JobStep).filter(JobStep.job_id == jid, JobStep.step_type == JobStepType.IMAGE_REGISTRATION.value).first()
        if st:
            st.status = "FAILED"
        for img in db.query(DiskImage).filter(DiskImage.job_id == jid).all():
            img.harvester_status = "STAGED"
            img.harvester_image_name = "p2v-test-conflict-img"
        db.commit()
    finally:
        db.close()

    # 1. Resolve via rename_and_resume -> renames staged image with job suffix and resumes cleanly
    res_rename = isolated_client.post(
        f"/api/v1/jobs/{jid}/resolve-ownership-conflict",
        json={"mode": "rename_and_resume"},
    )
    assert res_rename.status_code == 200
    body = res_rename.json()
    assert body["error_code"] == ""
    assert body["state"] == "CUTOVER_PENDING"
    assert any(a.get("new_name", "").endswith(f"-{jid[-4:].lower()}") for a in body["resolution_actions"])

    # 2. Simulate conflict again and resolve via delete_conflicting
    db = SessionLocal()
    try:
        job = db.query(MigrationJob).filter(MigrationJob.id == jid).first()
        job.state = JobState.NEEDS_ATTENTION.value
        job.current_step = JobStepType.IMAGE_REGISTRATION.value
        job.error_code = "RESOURCE_OWNERSHIP_CONFLICT"
        job.error_message = "RESOURCE_OWNERSHIP_CONFLICT: VirtualMachineImage 'p2v-test-conflict-img' is owned by job 'job-old'."
        st = db.query(JobStep).filter(JobStep.job_id == jid, JobStep.step_type == JobStepType.IMAGE_REGISTRATION.value).first()
        if st:
            st.status = "FAILED"
        db.commit()
    finally:
        db.close()

    res_del_conf = isolated_client.post(
        f"/api/v1/jobs/{jid}/resolve-ownership-conflict",
        json={"mode": "delete_conflicting"},
    )
    assert res_del_conf.status_code == 200
    assert res_del_conf.json()["error_code"] == ""
    assert res_del_conf.json()["state"] == "CUTOVER_PENDING"

    # 3. Delete job (with Harvester & staging cleanup) -> succeeds and removes job from list
    del_res = isolated_client.request(
        "DELETE",
        f"/api/v1/jobs/{jid}?cleanup_harvester=true&cleanup_staging=true",
    )
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
    assert del_res.json()["job_id"] == jid

    get_after = isolated_client.get(f"/api/v1/jobs/{jid}")
    assert get_after.status_code == 404


def test_harvester_direct_upload_retry_limit_detection_and_staging_head(isolated_client, tmp_path):
    from unittest.mock import patch
    from app.core.security import create_staging_download_token
    from app.worker.harvester.client import HarvesterAdapter

    adapter = HarvesterAdapter()

    # 1. _evaluate_image_status immediately detects Harvester RetryLimitExceeded=True as FAILED
    failed_obj = {
        "status": {
            "failed": 4,
            "conditions": [
                {"type": "RetryLimitExceeded", "status": "True", "message": "retry attempted 3/3 failed: timeout"},
                {"type": "Initialized", "status": "False", "message": "retry attempted 3/3 failed: timeout"},
            ],
        }
    }
    st, reason = adapter._evaluate_image_status(failed_obj)
    assert st == "FAILED"
    assert "retry attempted 3/3" in reason

    # 2. HEAD /staging-images/{job_id}/{filename} returns 200 OK (not 405 Method Not Allowed)
    job_dir = os.path.join(settings.staging_storage_path, "job-headtest")
    os.makedirs(job_dir, exist_ok=True)
    qcow_file = os.path.join(job_dir, "disk0.qcow2")
    with open(qcow_file, "wb") as f:
        f.write(b"QFI\xfb" + b"\x00" * 1020)
    tok = create_staging_download_token("job-headtest", "disk0.qcow2")
    head_resp = isolated_client.request("HEAD", f"/staging-images/job-headtest/disk0.qcow2?token={tok}")
    assert head_resp.status_code == 200

    # 3. Production register_virtual_machine_image uses sourceType=upload when local_file_path exists
    local_qcow = tmp_path / "test-upload.qcow2"
    local_qcow.write_bytes(b"QFI\xfb" + b"\x00" * 4092)

    api_calls = []

    def fake_api_request(method, path, body=None, timeout=30):
        api_calls.append((method, path, body))
        if method == "GET" and "/virtualmachineimages/img-up-01" in path:
            if len([c for c in api_calls if c[0] == "POST"]) == 0:
                return 404, {"message": "Not Found"}
            return 200, {
                "metadata": {"name": "img-up-01", "labels": {"migration.infinitystack.io/job": "job-up1"}},
                "spec": {"sourceType": "upload"},
                "status": {"progress": 100, "size": 4096, "conditions": [{"type": "Imported", "status": "True"}]},
            }
        if method == "POST" and path.endswith("/virtualmachineimages"):
            assert body["spec"]["sourceType"] == "upload"
            assert "url" not in body["spec"]
            return 201, {
                "metadata": {"name": "img-up-01", "labels": {"migration.infinitystack.io/job": "job-up1"}},
                "spec": {"sourceType": "upload"},
                "status": {},
            }
        if method == "GET" and "/v1/harvester/harvesterhci.io.virtualmachineimages/" in path:
            return 200, {"actions": {"upload": "https://harvester.internal/v1/harvester/harvesterhci.io.virtualmachineimages/default/img-up-01?action=upload"}}
        return 200, {}

    uploaded_files = []
    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch.object(adapter, "_api_request", side_effect=fake_api_request), \
             patch.object(adapter, "_stream_upload_qcow2", side_effect=lambda u, p, timeout_seconds=1800: uploaded_files.append((u, p))):
            res = adapter.register_virtual_machine_image(
                image_name="img-up-01",
                namespace="default",
                staging_url="http://172.21.73.106:8000/staging-images/job-up1/test.qcow2?token=old",
                checksum="abc123",
                job_id="job-up1",
                disk_id="dsk-1",
                image_stage="test",
                local_file_path=str(local_qcow),
            )
            assert res["status"] == "ACTIVE"
            assert "sourceType=upload" in res["api_endpoint"]
            assert len(uploaded_files) == 1
            assert uploaded_files[0][1] == str(local_qcow)
    finally:
        settings.execution_mode = prev_mode


def test_harvester_networks_ssh_keys_api_and_vm_manifest(isolated_client):
    import json
    from unittest.mock import patch
    from app.worker.harvester.client import HarvesterAdapter

    ns_resp = isolated_client.get("/api/v1/targets/harvester/namespaces")
    assert ns_resp.status_code == 200
    ns_list = ns_resp.json()
    assert ns_list[0]["name"] == "default"
    assert ns_list[0]["is_default"] is True

    sc_resp = isolated_client.get("/api/v1/targets/harvester/storage-classes")
    assert sc_resp.status_code == 200
    sc_list = sc_resp.json()
    assert sc_list[0]["is_default"] is True

    nets = isolated_client.get("/api/v1/targets/harvester/networks")
    assert nets.status_code == 200
    net_ids = [n["id"] for n in nets.json()]
    assert "management" in net_ids
    assert any("vlan" in nid or "ovn" in nid for nid in net_ids)

    keys = isolated_client.get("/api/v1/targets/harvester/ssh-keys")
    assert keys.status_code == 200
    assert any(k["id"] == "default/default-key" for k in keys.json())

    adapter = HarvesterAdapter()
    # Production filtering: exclude storage network and per-image backingImage SCs
    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch.object(adapter, "_api_request") as mock_req:
            mock_req.return_value = (
                200,
                {
                    "items": [
                        {
                            "metadata": {
                                "name": "vlan102-net",
                                "namespace": "default",
                                "labels": {"network.harvesterhci.io/clusternetwork": "ext-net", "network.harvesterhci.io/type": "L2VlanNetwork", "network.harvesterhci.io/vlan-id": "102"},
                            }
                        },
                        {
                            "metadata": {
                                "name": "storagenetwork-cxm27",
                                "namespace": "harvester-system",
                                "labels": {"network.harvesterhci.io/clusternetwork": "storage-net", "network.harvesterhci.io/type": "L2VlanNetwork"},
                            }
                        },
                    ]
                },
            )
            prod_nets = adapter.list_networks()
            prod_net_ids = [n["id"] for n in prod_nets]
            assert "default/vlan102-net" in prod_net_ids
            assert "management" in prod_net_ids
            assert not any("storagenetwork" in nid for nid in prod_net_ids)

            mock_req.return_value = (
                200,
                {
                    "items": [
                        {"metadata": {"name": "lh-8760ee4a"}, "provisioner": "driver.longhorn.io", "parameters": {"backingImage": "vmi-8760ee4a"}},
                        {"metadata": {"name": "longhorn"}, "provisioner": "driver.longhorn.io", "parameters": {}},
                        {"metadata": {"name": "harvester-longhorn", "annotations": {"storageclass.kubernetes.io/is-default-class": "true"}}, "provisioner": "driver.longhorn.io", "parameters": {}},
                    ]
                },
            )
            prod_scs = adapter.list_storage_classes()
            assert [s["name"] for s in prod_scs] == ["harvester-longhorn", "longhorn"]
            assert prod_scs[0]["is_default"] is True
    finally:
        settings.execution_mode = prev_mode
    # Multus NAD + SSH KeyPair + per-image StorageClass
    m_nad = adapter.build_virtual_machine_manifest(
        vm_name="bastion-mig",
        namespace="default",
        cpu_cores=2,
        memory_gib=4,
        firmware="BIOS",
        disk_bus="virtio",
        nic_model="virtio",
        os_type="Linux",
        image_names=["p2v-img-01"],
        network_name="default/vlan102-net",
        ssh_key_names=["default/default-key"],
        image_storage_classes=["lh-image-sc-01"],
    )
    assert m_nad["spec"]["template"]["spec"]["networks"] == [
        {"name": "default", "multus": {"networkName": "default/vlan102-net"}}
    ]
    assert m_nad["spec"]["template"]["spec"]["domain"]["devices"]["interfaces"][0]["bridge"] == {}
    # Harvester UI reads resources.limits.memory to display VM memory in the list view
    assert m_nad["spec"]["template"]["spec"]["domain"]["resources"]["limits"] == {"cpu": "2", "memory": "4Gi"}
    assert m_nad["spec"]["template"]["spec"]["domain"]["resources"]["requests"]["memory"] == "4Gi"
    assert m_nad["spec"]["template"]["spec"]["domain"]["memory"] == {"guest": "4Gi"}
    ssh_ann = json.loads(m_nad["spec"]["template"]["metadata"]["annotations"]["harvesterhci.io/sshNames"])
    assert ssh_ann == ["default/default-key"]
    vct = json.loads(m_nad["metadata"]["annotations"]["harvesterhci.io/volumeClaimTemplates"])
    assert vct[0]["spec"]["storageClassName"] == "lh-image-sc-01"

    # Management (Pod Masquerade) network + exact non-inflated PVC size
    m_mgmt = adapter.build_virtual_machine_manifest(
        vm_name="bastion-mgmt",
        namespace="default",
        cpu_cores=1,
        memory_gib=2,
        firmware="BIOS",
        disk_bus="virtio",
        nic_model="virtio",
        os_type="Linux",
        image_names=["p2v-img-01"],
        disk_sizes_gib=[5],
        network_name="management",
    )
    assert m_mgmt["spec"]["template"]["spec"]["networks"] == [{"name": "default", "pod": {}}]
    assert m_mgmt["spec"]["template"]["spec"]["domain"]["devices"]["interfaces"][0]["masquerade"] == {}
    assert m_mgmt["spec"]["template"]["spec"]["domain"]["resources"]["limits"] == {"cpu": "1", "memory": "2Gi"}
    vct_mgmt = json.loads(m_mgmt["metadata"]["annotations"]["harvesterhci.io/volumeClaimTemplates"])
    assert vct_mgmt[0]["spec"]["resources"]["requests"]["storage"] == "5Gi"

    # Linux discovery skips ephemeral cloud-init / ISO-9660 seed drives (e.g. 1 MiB /dev/vdb)
    from app.worker.adapters.linux.discovery import _is_ephemeral_seed_or_optical_disk

    assert _is_ephemeral_seed_or_optical_disk({
        "name": "vdb",
        "size": 1048576,
        "type": "disk",
        "fstype": "iso9660",
        "label": "cidata",
        "uuid": "2026-10-03-07-11-44-00",
        "mountpoint": None,
    }) is True
    assert _is_ephemeral_seed_or_optical_disk({
        "name": "vdb",
        "size": 1048576,
        "type": "disk",
        "fstype": None,
        "label": None,
        "uuid": "2026-10-03-07-11-44-00",
        "mountpoint": None,
    }) is True
    assert _is_ephemeral_seed_or_optical_disk({
        "name": "vda",
        "size": 10737418240,
        "type": "disk",
        "fstype": None,
        "label": None,
        "uuid": None,
        "mountpoint": None,
        "children": [{"name": "vda1", "fstype": "ext4", "mountpoint": "/"}],
    }) is False


def test_cutover_mode_direct_skips_final_import_and_two_stage_replaces_vm(isolated_client):
    """Verify Option A: Direct 1-Pass skips Steps 12-14 & promotes VM; 2-Stage replaces VM with final images & cleans up test images."""
    import json
    from app.models.entities import DiskImage, JobStep, TargetVM

    sources = isolated_client.get("/api/v1/sources").json()
    src_id = sources[0]["id"]

    # 1) Direct 1-Pass mode (default when cutover_mode is omitted)
    p_direct = isolated_client.post(
        "/api/v1/migration-plans",
        headers={"Idempotency-Key": "direct-mode-plan-key"},
        json={
            "name": "direct-mode-plan",
            "source_id": src_id,
            "target": {
                "platform": "harvester",
                "namespace": "default",
                "storage_class": "harvester-longhorn",
                "vm_name": "direct-mode-vm",
                "network_name": "management",
                "cpu": 2,
                "memory_gib": 4,
                "disk_bus": "virtio",
            },
            "consistency_policy": {"required_level": "crash-consistent", "allow_crash_consistent": True},
            "replication_policy": {"incremental_copy": "optional", "replication_mode": "hash_delta"},
        },
    )
    assert p_direct.status_code == 201, p_direct.text
    plan_d = p_direct.json()
    assert plan_d["replication_policy"]["cutover_mode"] == "direct"
    assert isolated_client.post(f"/api/v1/migration-plans/{plan_d['id']}/precheck").status_code == 200

    ex_d = isolated_client.post(
        f"/api/v1/migration-plans/{plan_d['id']}/execute?sync=true",
        headers={"Idempotency-Key": "exec-direct-mode-key"},
    )
    assert ex_d.status_code == 201, ex_d.text
    job_d_id = ex_d.json()["job_id"]

    st_d = isolated_client.get(f"/api/v1/jobs/{job_d_id}/cutover/status").json()
    assert st_d["cutover_mode"] == "direct"
    assert st_d["downtime_breakdown"]["components"]["final_harvester_import_sec"] == 0

    assert isolated_client.post(f"/api/v1/jobs/{job_d_id}/cutover/approve", json={"approval_note": "direct test"}).status_code == 200
    cut_d = isolated_client.post(
        f"/api/v1/jobs/{job_d_id}/cutover/execute?sync=true",
        json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "source_fencing_verified": True},
    )
    assert cut_d.status_code == 200, cut_d.text

    db = SessionLocal()
    try:
        steps_d = {
            s.step_type: s.status
            for s in db.query(JobStep).filter(JobStep.job_id == job_d_id).all()
        }
        assert steps_d["FINAL_SYNC"] == "SKIPPED"
        assert steps_d["FINAL_ADAPTATION"] == "SKIPPED"
        assert steps_d["FINAL_IMPORT"] == "SKIPPED"
        assert steps_d["CUTOVER"] == "COMPLETED"
        assert steps_d["COMPLETED"] == "COMPLETED"

        final_imgs_d = db.query(DiskImage).filter(DiskImage.job_id == job_d_id, DiskImage.image_stage == "final").all()
        assert len(final_imgs_d) == 0

        vm_d = db.query(TargetVM).filter(TargetVM.job_id == job_d_id).first()
        assert vm_d is not None and vm_d.vm_stage == "final" and vm_d.status == "PRODUCTION_ACTIVE"
    finally:
        db.close()

    # 2) Two-Stage mode: runs Steps 12-14, replaces VM with final images (-final-pvc), cleans up test images
    p_two = isolated_client.post(
        "/api/v1/migration-plans",
        headers={"Idempotency-Key": "two-stage-plan-key"},
        json={
            "name": "two-stage-plan",
            "source_id": src_id,
            "target": {
                "platform": "harvester",
                "namespace": "default",
                "storage_class": "harvester-longhorn",
                "vm_name": "two-stage-vm",
                "network_name": "management",
                "cpu": 2,
                "memory_gib": 4,
                "disk_bus": "virtio",
            },
            "consistency_policy": {"required_level": "crash-consistent", "allow_crash_consistent": True},
            "replication_policy": {
                "incremental_copy": "optional",
                "replication_mode": "hash_delta",
                "cutover_mode": "two_stage",
            },
        },
    )
    assert p_two.status_code == 201, p_two.text
    plan_2 = p_two.json()
    assert plan_2["replication_policy"]["cutover_mode"] == "two_stage"
    assert isolated_client.post(f"/api/v1/migration-plans/{plan_2['id']}/precheck").status_code == 200

    ex_2 = isolated_client.post(
        f"/api/v1/migration-plans/{plan_2['id']}/execute?sync=true",
        headers={"Idempotency-Key": "exec-two-stage-key"},
    )
    assert ex_2.status_code == 201, ex_2.text
    job_2_id = ex_2.json()["job_id"]

    st_2 = isolated_client.get(f"/api/v1/jobs/{job_2_id}/cutover/status").json()
    assert st_2["cutover_mode"] == "two_stage"
    assert st_2["downtime_breakdown"]["components"]["final_harvester_import_sec"] > 0

    assert isolated_client.post(f"/api/v1/jobs/{job_2_id}/cutover/approve", json={"approval_note": "two-stage test"}).status_code == 200
    cut_2 = isolated_client.post(
        f"/api/v1/jobs/{job_2_id}/cutover/execute?sync=true",
        json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "source_fencing_verified": True},
    )
    assert cut_2.status_code == 200, cut_2.text

    db = SessionLocal()
    try:
        steps_2 = {
            s.step_type: s.status
            for s in db.query(JobStep).filter(JobStep.job_id == job_2_id).all()
        }
        assert steps_2["FINAL_SYNC"] == "COMPLETED"
        assert steps_2["FINAL_ADAPTATION"] == "COMPLETED"
        assert steps_2["FINAL_IMPORT"] == "COMPLETED"
        assert steps_2["CUTOVER"] == "COMPLETED"
        assert steps_2["COMPLETED"] == "COMPLETED"

        final_imgs_2 = db.query(DiskImage).filter(DiskImage.job_id == job_2_id, DiskImage.image_stage == "final").all()
        assert len(final_imgs_2) >= 1

        test_imgs_2 = db.query(DiskImage).filter(DiskImage.job_id == job_2_id, DiskImage.image_stage == "test").all()
        assert len(test_imgs_2) >= 1
        assert all(img.harvester_status == "CLEANED_UP" for img in test_imgs_2)

        vm_2 = db.query(TargetVM).filter(TargetVM.job_id == job_2_id).first()
        assert vm_2 is not None and vm_2.vm_stage == "final" and vm_2.status == "PRODUCTION_ACTIVE"
        manifest_2 = json.loads(vm_2.manifest_yaml)
        assert manifest_2["metadata"]["labels"]["migration.infinitystack.io/stage"] == "final"
        vct_2 = json.loads(manifest_2["metadata"]["annotations"]["harvesterhci.io/volumeClaimTemplates"])
        assert vct_2[0]["metadata"]["name"].endswith("-final-pvc")
    finally:
        db.close()

    # Step 16 COMPLETED automatically cleaned both completed jobs' staging directories
    assert not os.path.exists(os.path.join(settings.staging_storage_path, job_d_id))
    assert not os.path.exists(os.path.join(settings.staging_storage_path, job_2_id))

    # Dashboard staging usage measures actual staging directory size, and cleanup endpoint reclaims completed job files
    dummy_dir = os.path.join(settings.staging_storage_path, job_d_id)
    os.makedirs(dummy_dir, exist_ok=True)
    with open(os.path.join(dummy_dir, "leftover.qcow2"), "wb") as f:
        f.write(b"0" * 4096)
    cl_res = isolated_client.post("/api/v1/staging/cleanup-completed")
    assert cl_res.status_code == 200, cl_res.text
    cl_body = cl_res.json()
    assert cl_body["freed_bytes"] >= 4096
    assert not os.path.exists(dummy_dir)
    dash_res = isolated_client.get("/api/v1/dashboard/metrics").json()
    assert dash_res["worker_metrics"]["staging_used_gib"] == round(cl_body["remaining_staging_bytes"] / (1024 ** 3), 1)


def test_source_server_patch_updates_fields_credentials_and_blocks_duplicates(isolated_client):
    from app.core.security import decrypt_secret_payload
    from app.models.entities import AuditLog, SourceCredential

    # Create two sources
    s1 = isolated_client.post(
        "/api/v1/sources",
        json={
            "hostname": "edit-host-01",
            "os_type": "Linux",
            "address": "10.50.0.10",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_password",
            "username": "ubuntu",
            "secret_payload": "initial-pass-123",
            "os_version_hint": "Ubuntu 22.04",
        },
    )
    assert s1.status_code == 201, s1.text
    s1_id = s1.json()["id"]
    assert s1.json()["username"] == "ubuntu"

    s2 = isolated_client.post(
        "/api/v1/sources",
        json={
            "hostname": "edit-host-02",
            "os_type": "Linux",
            "address": "10.50.0.20",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_password",
            "username": "root",
            "secret_payload": "other-pass-456",
        },
    )
    assert s2.status_code == 201, s2.text

    # 1) Updating s1 without secret_payload updates metadata & username while preserving original secret
    p1 = isolated_client.patch(
        f"/api/v1/sources/{s1_id}",
        json={
            "hostname": "edit-host-01-renamed",
            "address": "10.50.0.11",
            "port": 2222,
            "os_version": "Ubuntu 24.04 LTS",
            "username": "opsadmin",
        },
    )
    assert p1.status_code == 200, p1.text
    b1 = p1.json()
    assert b1["hostname"] == "edit-host-01-renamed"
    assert b1["address"] == "10.50.0.11"
    assert b1["port"] == 2222
    assert b1["username"] == "opsadmin"

    db = SessionLocal()
    try:
        cred1 = (
            db.query(SourceCredential)
            .filter(SourceCredential.source_id == s1_id)
            .order_by(SourceCredential.created_at.desc())
            .first()
        )
        assert cred1 is not None
        assert cred1.username == "opsadmin"
        assert decrypt_secret_payload(cred1.encrypted_payload) == "initial-pass-123"
    finally:
        db.close()

    # 2) Replacing secret_payload encrypts the new secret and does NOT leak it in AuditLog
    new_pem = "-----BEGIN OPENSSH PRIVATE KEY-----\r\nFAKEKEYDATA\r\n-----END OPENSSH PRIVATE KEY-----"
    p2 = isolated_client.patch(
        f"/api/v1/sources/{s1_id}",
        json={
            "auth_type": "ssh_key",
            "secret_payload": new_pem,
        },
    )
    assert p2.status_code == 200, p2.text
    assert p2.json()["auth_type"] == "ssh_key"

    db = SessionLocal()
    try:
        cred2 = (
            db.query(SourceCredential)
            .filter(SourceCredential.source_id == s1_id)
            .order_by(SourceCredential.created_at.desc())
            .first()
        )
        assert cred2 is not None
        assert cred2.auth_type == "ssh_key"
        assert decrypt_secret_payload(cred2.encrypted_payload) == (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nFAKEKEYDATA\n-----END OPENSSH PRIVATE KEY-----\n"
        )
        last_audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "SOURCE_UPDATE", AuditLog.resource == f"/api/v1/sources/{s1_id}")
            .order_by(AuditLog.created_at.desc())
            .first()
        )
        assert last_audit is not None
        assert "secret_payload" not in (last_audit.details or {})
        assert (last_audit.details or {}).get("credential_updated") is True
    finally:
        db.close()

    # 3) Duplicate hostname or address:port collision with another source returns 409
    dup = isolated_client.patch(
        f"/api/v1/sources/{s1_id}",
        json={"hostname": "edit-host-02"},
    )
    assert dup.status_code == 409

    dup_addr = isolated_client.patch(
        f"/api/v1/sources/{s1_id}",
        json={"address": "10.50.0.20", "port": 22},
    )
    assert dup_addr.status_code == 409


def test_windows_disk2vhd_auto_provision_cleanup_and_precheck(tmp_path):
    import hashlib
    from unittest.mock import patch
    from app.worker.adapters.windows import WindowsCaptureAdapter
    from app.worker.adapters.windows.replication import (
        cleanup_remote_temp_vhdx,
        ensure_remote_disk2vhd,
    )

    # 1) Air-gapped Worker cache upload + SHA-256 verification
    fake_exe = tmp_path / "disk2vhd64.exe"
    fake_bytes = b"MZ-FAKE-DISK2VHD64-BINARY" * 100
    fake_exe.write_bytes(fake_bytes)
    expected_sha = hashlib.sha256(fake_bytes).hexdigest().lower()

    ps_calls = []

    def fake_run_ps(sess, script):
        ps_calls.append(script)
        if "Test-Path" in script and "EXISTS" in script:
            return 0, "MISSING", ""
        if "Get-FileHash" in script:
            return 0, expected_sha, ""
        return 0, "", ""

    with patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_run_ps):
        res_cache = ensure_remote_disk2vhd(
            object(),
            r"C:\Tools\disk2vhd64.exe",
            local_cache_path=str(fake_exe),
            download_url="",
        )
    assert res_cache["method"] == "uploaded_from_worker_cache"
    assert res_cache["sha256"] == expected_sha
    assert any("Add-Content" in c for c in ps_calls)

    # 2) Online download fallback when local cache does not exist
    ps_calls.clear()

    def fake_run_ps_online(sess, script):
        ps_calls.append(script)
        if "Test-Path" in script and "EXISTS" in script:
            return 0, "MISSING", ""
        if "Invoke-WebRequest" in script:
            return 0, "abc123def456", ""
        return 0, "", ""

    with patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_run_ps_online):
        res_online = ensure_remote_disk2vhd(
            object(),
            r"C:\Tools\disk2vhd64.exe",
            local_cache_path=str(tmp_path / "nonexistent.exe"),
            download_url="https://download.sysinternals.com/files/Disk2vhd.zip",
        )
    assert res_online["method"] == "downloaded_online"
    assert res_online["sha256"] == "abc123def456"

    # 3) Remote temp VHDX cleanup invokes Remove-Item on the remote path
    cleaned_cmds = []
    with patch(
        "app.worker.adapters.windows.replication.run_powershell",
        side_effect=lambda s, cmd: (cleaned_cmds.append(cmd) or (0, "", "")),
    ):
        cleanup_remote_temp_vhdx(object(), r"C:\P2VTemp\job-test.vhdx")
    assert len(cleaned_cmds) == 1
    assert "Remove-Item" in cleaned_cmds[0] and r"C:\P2VTemp\job-test.vhdx" in cleaned_cmds[0]

    # 4) Precheck evaluates DISK2VHD_TOOL_READINESS and WINDOWS_TEMP_CAPTURE_SPACE
    adapter = WindowsCaptureAdapter()
    prev_cache = settings.windows_disk2vhd_local_cache_path
    try:
        settings.windows_disk2vhd_local_cache_path = str(fake_exe)
        pre_ok = adapter.precheck(
            "src-win-test",
            {
                "encryption_detected": False,
                "dynamic_disk_detected": False,
                "vss_writers": [{"name": "System Writer", "state": "[1] Stable"}],
                "cbt_capable": False,
                "disk2vhd_present": False,
                "capture_temp_space": {
                    "total_bytes": 50 * 1024 ** 3,
                    "used_bytes": 14 * 1024 ** 3,
                    "free_bytes": 35 * 1024 ** 3,
                },
            },
        )
        checks_ok = {c["check"]: c for c in pre_ok["checks"]}
        assert checks_ok["DISK2VHD_TOOL_READINESS"]["status"] == "PASSED"
        assert checks_ok["WINDOWS_TEMP_CAPTURE_SPACE"]["status"] == "PASSED"

        pre_low = adapter.precheck(
            "src-win-test",
            {
                "encryption_detected": False,
                "dynamic_disk_detected": False,
                "vss_writers": [],
                "cbt_capable": False,
                "disk2vhd_present": True,
                "capture_temp_space": {
                    "total_bytes": 50 * 1024 ** 3,
                    "used_bytes": 35 * 1024 ** 3,
                    "free_bytes": 15 * 1024 ** 3,
                },
            },
        )
        checks_low = {c["check"]: c for c in pre_low["checks"]}
        assert checks_low["DISK2VHD_TOOL_READINESS"]["status"] == "PASSED"
        assert checks_low["WINDOWS_TEMP_CAPTURE_SPACE"]["status"] == "WARNING"
    finally:
        settings.windows_disk2vhd_local_cache_path = prev_cache

    # 5) Parallel GZip WinRM pull reassembles multi-chunk file with exact SHA-256 (including zero chunks)
    import base64
    import gzip
    import re
    from app.worker.adapters.windows.replication import pull_windows_vhdx_parallel

    chunk_a = b"WIN2022-VHDX-HEADER" + (b"A" * (65536 - 19))
    chunk_b = b"\x00" * 65536
    chunk_c = b"TAIL-DATA-" + (b"Z" * 12345)
    full_blob = chunk_a + chunk_b + chunk_c
    out_file = tmp_path / "parallel.vhdx"

    def fake_gz_pull(sess, script):
        m_off = re.search(r"Seek\((\d+),", script)
        m_len = re.search(r"byte\[\]\s+(\d+)", script)
        off = int(m_off.group(1))
        ln = int(m_len.group(1))
        part = full_blob[off : off + ln]
        return 0, "GZ:" + base64.b64encode(gzip.compress(part)).decode("ascii"), ""

    with patch("app.worker.adapters.windows.replication.open_winrm_session", return_value=object()), \
         patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_gz_pull):
        pull_windows_vhdx_parallel(
            conn_info={"address": "10.0.0.1", "port": 15985},
            remote_target=r"C:\P2VTemp\test.vhdx",
            remote_size=len(full_blob),
            local_dest=str(out_file),
            chunk_size=65536,
            max_workers=4,
        )
    assert out_file.read_bytes() == full_blob

    # 6) Disk2vhd boot capture uses '*' on single-disk Windows servers (preserving System Reserved / EFI)
    #    and enables temporary unlettered boot partition mounting on multi-disk boot captures.
    import json as _json
    from pathlib import Path
    from app.worker.adapters.windows.replication import copy_windows_vss_to_staging

    captured_scripts = []
    fake_vhdx_bytes = b"vhdxfile" + b"\x00" * 4088
    fake_sha = hashlib.sha256(fake_vhdx_bytes).hexdigest()

    def fake_capture_ps(sess, script):
        captured_scripts.append(script)
        if "ConvertTo-Json" in script:
            return 0, _json.dumps({"remote_path": r"C:\P2VTemp\000001.vhdx", "size_bytes": len(fake_vhdx_bytes), "sha256": fake_sha}), ""
        return 0, "", ""

    def fake_pull(conn_info, remote_target, remote_size, local_dest, **kwargs):
        Path(local_dest).write_bytes(fake_vhdx_bytes)

    prev_mode = settings.execution_mode
    prev_auto = settings.windows_disk2vhd_auto_install
    settings.execution_mode = "production"
    settings.windows_disk2vhd_auto_install = False
    try:
        with patch("app.worker.adapters.windows.replication.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_capture_ps), \
             patch("app.worker.adapters.windows.replication.pull_windows_vhdx_parallel", side_effect=fake_pull), \
             patch("app.worker.adapters.windows.replication.get_active_script", side_effect=lambda k, default: default):
            # Single-disk boot capture -> must use '*' instead of only 'C:'
            copy_windows_vss_to_staging(
                "vss-1",
                str(tmp_path / "single.raw"),
                4096,
                {
                    "connection_info": {"address": "10.0.0.1"},
                    "disk_metadata": {"disk_number": 0, "drive_letters": ["C:"]},
                    "is_boot_disk": True,
                    "internal_disk_count": 1,
                },
            )
            single_cap = [s for s in captured_scripts if "ConvertTo-Json" in s][-1]
            assert "@('*' -split" in single_cap
            assert "'{volumes_arg}'" not in single_cap

            # Multi-disk boot capture -> passes 'C:' with include_unlettered_boot='1' and disk_number='0'
            copy_windows_vss_to_staging(
                "vss-2",
                str(tmp_path / "multi.raw"),
                4096,
                {
                    "connection_info": {"address": "10.0.0.1"},
                    "disk_metadata": {"disk_number": 0, "drive_letters": ["C:"]},
                    "is_boot_disk": True,
                    "internal_disk_count": 2,
                },
            )
            multi_cap = [s for s in captured_scripts if "ConvertTo-Json" in s][-1]
            assert "@('C:' -split" in multi_cap
            assert "if ('1' -eq '1'" in multi_cap
            assert "Add-PartitionAccessPath" in multi_cap
            assert "Remove-PartitionAccessPath" in multi_cap
    finally:
        settings.execution_mode = prev_mode
        settings.windows_disk2vhd_auto_install = prev_auto


def test_multi_infinitystack_api_crud_constraints_and_cluster_routing(isolated_client):
    from app.models.entities import InfinitystackEndpoint
    from app.worker.harvester.client import HarvesterAdapter

    # 1. At least 1 default Infinitystack API is automatically registered
    settings_res = isolated_client.get("/api/v1/settings")
    assert settings_res.status_code == 200
    endpoints = settings_res.json()["harvester_endpoints"]
    assert len(endpoints) == 1
    primary = endpoints[0]
    assert primary["id"] == "infinitystack-local"
    assert primary["is_default"] is True

    # 2. Cannot delete the last remaining Infinitystack API (minimum 1 enforced)
    del_last = isolated_client.request(
        "DELETE", f"/api/v1/settings/infinitystack-apis/{primary['id']}"
    )
    assert del_last.status_code == 400
    assert "최소 1개 이상" in del_last.json()["detail"]

    # 3. Register a 2nd Infinitystack API with encrypted Bearer Token
    create_2 = isolated_client.post(
        "/api/v1/settings/infinitystack-apis",
        json={
            "name": "DR Infinitystack Cluster",
            "api_url": "https://10.50.0.20:6443",
            "namespace": "dr-prod",
            "api_token": "dr-super-secret-token-999",
            "verify_ssl": False,
            "description": "재해복구(DR) 센터 클러스터",
            "is_default": False,
        },
    )
    assert create_2.status_code == 201, create_2.text
    ep2 = create_2.json()
    assert ep2["name"] == "DR Infinitystack Cluster"
    assert ep2["api_url"] == "https://10.50.0.20:6443"
    assert ep2["namespace"] == "dr-prod"
    assert ep2["verify_ssl"] is False
    assert ep2["token_configured"] is True
    assert ep2["is_default"] is False
    assert "api_token" not in ep2

    # Duplicate name returns 409 Conflict; invalid URL returns 400
    dup_res = isolated_client.post(
        "/api/v1/settings/infinitystack-apis",
        json={"name": "dr infinitystack cluster", "api_url": "https://10.50.0.21:6443"},
    )
    assert dup_res.status_code == 409
    bad_url = isolated_client.post(
        "/api/v1/settings/infinitystack-apis",
        json={"name": "Invalid URL Cluster", "api_url": "ftp://10.50.0.22"},
    )
    assert bad_url.status_code == 400

    # Verify DB stores encrypted token (never plaintext)
    db = SessionLocal()
    try:
        ep2_row = (
            db.query(InfinitystackEndpoint)
            .filter(InfinitystackEndpoint.id == ep2["id"])
            .first()
        )
        assert ep2_row is not None
        assert ep2_row.encrypted_api_token.startswith("enc:v2:")
        assert "dr-super-secret-token-999" not in ep2_row.encrypted_api_token

        # HarvesterAdapter.for_cluster resolves specific endpoint credentials
        ad_dr = HarvesterAdapter.for_cluster(db, cluster_id=ep2["id"])
        assert ad_dr.base_url == "https://10.50.0.20:6443"
        assert ad_dr.default_namespace == "dr-prod"
        assert ad_dr.verify_ssl is False
        assert ad_dr._get_bearer_token() == "dr-super-secret-token-999"
    finally:
        db.close()

    # 4. Preflight targets the specified cluster_id
    pf_dr = isolated_client.get(
        f"/api/v1/targets/harvester/preflight?cluster_id={ep2['id']}"
    )
    assert pf_dr.status_code == 200
    pf_body = pf_dr.json()
    assert pf_body["cluster_id"] == ep2["id"]
    assert pf_body["cluster_name"] == "DR Infinitystack Cluster"
    assert pf_body["api_url"] == "https://10.50.0.20:6443"
    assert pf_body["namespace"] == "dr-prod"
    assert pf_body["verify_ssl"] is False

    # 5. Promote 2nd API as default -> syncs legacy settings & persists across restart
    set_def = isolated_client.post(
        f"/api/v1/settings/infinitystack-apis/{ep2['id']}/set-default"
    )
    assert set_def.status_code == 200
    assert set_def.json()["is_default"] is True

    settings_after = isolated_client.get("/api/v1/settings").json()
    assert len(settings_after["harvester_endpoints"]) == 2
    assert settings_after["harvester_api_url"] == "https://10.50.0.20:6443"
    assert settings_after["harvester_namespace"] == "dr-prod"
    assert settings_after["harvester_verify_ssl"] is False
    assert settings_after["harvester_token_configured"] is True

    # Simulate restart and verify sync restores default endpoint settings
    settings.harvester_api_url = "https://stale.invalid"
    settings.harvester_namespace = "stale"
    settings.harvester_api_token = ""
    settings.harvester_verify_ssl = True
    sync_runtime_settings_from_db()
    assert settings.harvester_api_url == "https://10.50.0.20:6443"
    assert settings.harvester_namespace == "dr-prod"
    assert settings.harvester_api_token == "dr-super-secret-token-999"
    assert settings.harvester_verify_ssl is False

    # 6. Update without token keeps existing token; clear_api_token=True clears it
    upd_keep = isolated_client.patch(
        f"/api/v1/settings/infinitystack-apis/{ep2['id']}",
        json={"description": "DR 클러스터 업데이트"},
    )
    assert upd_keep.status_code == 200
    assert upd_keep.json()["token_configured"] is True

    upd_clear = isolated_client.patch(
        f"/api/v1/settings/infinitystack-apis/{ep2['id']}",
        json={"clear_api_token": True},
    )
    assert upd_clear.status_code == 200
    assert upd_clear.json()["token_configured"] is False

    # 7. Deleting the current default when >= 2 exist promotes the remaining API automatically
    del_def = isolated_client.request(
        "DELETE", f"/api/v1/settings/infinitystack-apis/{ep2['id']}"
    )
    assert del_def.status_code == 200
    del_body = del_def.json()
    assert del_body["deleted"] is True
    assert del_body["promoted_default"]["id"] == primary["id"]
    assert del_body["promoted_default"]["is_default"] is True

    # 8. Non-admin (Viewer) can read but cannot create/delete endpoints
    viewer_headers = {"X-User-Role": "Viewer", "X-User-Name": "viewer"}
    assert (
        isolated_client.get(
            "/api/v1/settings/infinitystack-apis", headers=viewer_headers
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            "/api/v1/settings/infinitystack-apis",
            headers=viewer_headers,
            json={"name": "Unauthorized", "api_url": "https://10.0.0.1:6443"},
        ).status_code
        == 403
    )


def test_migration_plan_supports_six_target_nic_models(isolated_client):
    from app.schemas.api_schemas import SUPPORTED_NIC_MODELS
    from app.worker.harvester.client import HarvesterAdapter

    assert SUPPORTED_NIC_MODELS == ("virtio", "e1000", "e1000e", "ne2k_pci", "pcnet", "rtl8139")
    adapter = HarvesterAdapter()

    for idx, model in enumerate(SUPPORTED_NIC_MODELS):
        resp = isolated_client.post(
            "/api/v1/migration-plans",
            json={
                "name": f"nic-model-{model}-plan",
                "source_id": "src-lnx-001",
                "target": {
                    "platform": "harvester",
                    "namespace": "default",
                    "storage_class": "harvester-longhorn",
                    "vm_name": f"nic-test-{idx}-vm",
                    "network_name": "default/vlan104-net",
                    "nic_model": model,
                    "cpu": 2,
                    "memory_gib": 4,
                    "disk_bus": "virtio",
                },
            },
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["target"]["nic_model"] == model

        manifest = adapter.build_virtual_machine_manifest(
            vm_name=f"nic-test-{idx}-vm",
            namespace="default",
            cpu_cores=2,
            memory_gib=4,
            firmware="UEFI",
            disk_bus="virtio",
            nic_model=model,
            os_type="Linux",
            image_names=["p2v-img-01"],
            network_name="default/vlan104-net",
        )
        assert manifest["spec"]["template"]["spec"]["domain"]["devices"]["interfaces"][0]["model"] == model

    bad_resp = isolated_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "nic-model-invalid-plan",
            "source_id": "src-lnx-001",
            "target": {
                "platform": "harvester",
                "namespace": "default",
                "storage_class": "harvester-longhorn",
                "vm_name": "nic-test-bad-vm",
                "nic_model": "vmxnet3",
                "cpu": 2,
                "memory_gib": 4,
                "disk_bus": "virtio",
            },
        },
    )
    assert bad_resp.status_code == 422


def test_staging_optimization_and_smb_settings_persistence_and_compressed_qcow2(isolated_client, tmp_path):
    from app.worker.conversion.qemu_img import convert_image_to_qcow2

    # 1. Verify defaults (QCOW2 compression & auto-cleanup enabled by default)
    init_set = isolated_client.get("/api/v1/settings").json()
    assert init_set["qcow2_compression_enabled"] is True
    assert init_set["staging_auto_cleanup_intermediates"] is True

    # 2. Update SMB staging share + encrypted password + optimization toggles
    upd = isolated_client.patch(
        "/api/v1/settings",
        json={
            "qcow2_compression_enabled": True,
            "staging_auto_cleanup_intermediates": False,
            "windows_staging_smb_share": r"\\172.21.73.106\p2v-staging",
            "windows_staging_smb_local_path": "/var/lib/p2v/staging/smb",
            "windows_staging_smb_username": "p2vsmb",
            "windows_staging_smb_password": "smb-secret-password-777",
        },
    )
    assert upd.status_code == 200, upd.text
    body = upd.json()
    assert body["qcow2_compression_enabled"] is True
    assert body["staging_auto_cleanup_intermediates"] is False
    assert body["windows_staging_smb_share"] == r"\\172.21.73.106\p2v-staging"
    assert body["windows_staging_smb_local_path"] == "/var/lib/p2v/staging/smb"
    assert body["windows_staging_smb_username"] == "p2vsmb"
    assert body["windows_staging_smb_password_configured"] is True
    assert "windows_staging_smb_password" not in body

    # Verify encrypted storage in system_settings
    db = SessionLocal()
    try:
        pw_row = db.query(SystemSetting).filter(SystemSetting.key == "windows_staging_smb_password").first()
        assert pw_row is not None
        assert pw_row.is_secret is True
        assert pw_row.encrypted_value.startswith("enc:v2:")
        assert "smb-secret-password-777" not in pw_row.encrypted_value
    finally:
        db.close()

    # Simulate restart & reload
    settings.qcow2_compression_enabled = False
    settings.staging_auto_cleanup_intermediates = True
    settings.windows_staging_smb_share = ""
    settings.windows_staging_smb_password = ""
    sync_runtime_settings_from_db()
    assert settings.qcow2_compression_enabled is True
    assert settings.staging_auto_cleanup_intermediates is False
    assert settings.windows_staging_smb_share == r"\\172.21.73.106\p2v-staging"
    assert settings.windows_staging_smb_password == "smb-secret-password-777"

    # Clear SMB password
    clr = isolated_client.patch("/api/v1/settings", json={"clear_windows_smb_password": True})
    assert clr.status_code == 200
    assert clr.json()["windows_staging_smb_password_configured"] is False

    # 3. Verify real qemu-img compressed QCOW2 (-c) conversion passes check & compare
    src_raw = tmp_path / "compressible.raw"
    dst_qcow2 = tmp_path / "compressible.qcow2"
    buf = bytearray(4 * 1024 * 1024)
    buf[0:1024] = b"GLIDESTACK-COMPRESS-TEST" * 42 + b"0" * 16
    buf[510] = 0x55
    buf[511] = 0xAA
    src_raw.write_bytes(buf)

    res = convert_image_to_qcow2(
        source_image_path=str(src_raw),
        target_qcow2_path=str(dst_qcow2),
        source_format="raw",
        virtual_size_bytes=len(buf),
        snapshot_verified=True,
        job_id="job-comp-test",
        compress=True,
    )
    assert res["compressed"] is True
    assert res["qemu_check_status"].startswith("PASSED")
    assert dst_qcow2.exists()
    assert res["actual_size_bytes"] < len(buf)











