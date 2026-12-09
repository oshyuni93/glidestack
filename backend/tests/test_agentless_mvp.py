import base64
import hashlib
import io
import json
import os
import tempfile
from unittest.mock import MagicMock, patch
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import (
    create_staging_download_token,
    decrypt_secret_payload,
    encrypt_secret_payload,
    verify_staging_download_token,
)
from app.main import app
from app.seed import seed_initial_data
from app.services.worker_lease import acquire_or_renew_lease, release_lease, report_worker_health
from app.worker.adapters.linux.discovery import run_linux_ssh_discovery
from app.worker.adapters.linux.replication import copy_linux_snapshot_to_staging
from app.worker.adapters.linux.snapshot import (
    create_linux_snapshot,
    delete_linux_snapshot,
    verify_linux_snapshot_health,
)
from app.worker.adapters.windows.discovery import run_windows_winrm_discovery
from app.worker.adapters.windows.replication import copy_windows_vss_to_staging
from app.worker.adapters.windows.vss import create_windows_vss_snapshot, evaluate_vss_writers
from app.worker.conversion.qemu_img import convert_image_to_qcow2, get_qemu_img_version
from app.worker.harvester.client import HarvesterAdapter
from tests.test_p2v_platform import LocalAsgiTestClient


@pytest.fixture(scope="module")
def mvp_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def test_aes256_gcm_credential_encryption_and_staging_tokens():
    secret = "-----BEGIN OPENSSH PRIVATE KEY-----\nTEST_KEY_DATA_12345\n-----END OPENSSH PRIVATE KEY-----"
    ct1 = encrypt_secret_payload(secret)
    ct2 = encrypt_secret_payload(secret)
    assert ct1.startswith("enc:v2:")
    assert ct1 != ct2  # Random 96-bit nonce per encryption
    assert decrypt_secret_payload(ct1) == secret
    assert decrypt_secret_payload(ct2) == secret

    token = create_staging_download_token("job-test1", "disk-01.qcow2", ttl_seconds=60)
    assert verify_staging_download_token("job-test1", "disk-01.qcow2", token) is True
    assert verify_staging_download_token("job-test1", "other.qcow2", token) is False
    assert verify_staging_download_token("job-test1", "disk-01.qcow2", "1.badtoken") is False


def test_agentless_linux_ssh_discovery_snapshot_copy_and_cleanup(tmp_path):
    """Verify full Linux Agentless SSH lifecycle in production mode using mocked SSH transport."""
    lsblk_sample = json.dumps({
        "blockdevices": [
            {
                "name": "sda",
                "type": "disk",
                "size": 107374182400,
                "model": "DELL PERC",
                "serial": "SN-TEST-01",
                "tran": "sas",
                "pttype": "gpt",
                "children": [
                    {"name": "sda1", "type": "part", "size": 536870912, "start": 2048, "fstype": "vfat", "mountpoint": "/boot/efi", "uuid": "EFI-1"},
                    {
                        "name": "sda2",
                        "type": "part",
                        "size": 106837311488,
                        "start": 1050624,
                        "fstype": "LVM2_member",
                        "mountpoint": None,
                        "children": [
                            {"name": "vg0-lv_data", "type": "lvm", "size": 53687091200, "fstype": "xfs", "mountpoint": "/data", "uuid": "DATA-1"}
                        ],
                    },
                ],
            },
            {
                "name": "sdb",
                "type": "disk",
                "size": 500000000000,
                "model": "SAN LUN",
                "tran": "iscsi",
            },
        ]
    })
    vgs_sample = json.dumps({"report": [{"vg": [{"vg_name": "vg0", "vg_size": "106837311488", "vg_free": "40000000000"}]}]})
    lvs_sample = json.dumps({"report": [{"lv": [{"lv_name": "lv_data", "vg_name": "vg0", "lv_path": "/dev/vg0/lv_data", "lv_size": "53687091200", "lv_attr": "-wi-ao----"}]}]})
    pvs_sample = json.dumps({"report": [{"pv": [{"pv_name": "/dev/sda2", "vg_name": "vg0", "pv_size": "106837311488", "pv_free": "40000000000"}]}]})

    executed_cmds = []

    def fake_run_ssh(ssh, cmd, timeout=30, sudo=False):
        executed_cmds.append(cmd)
        if "uname -a" in cmd:
            return 0, "Linux prod-01 6.8.0-45-generic x86_64 GNU/Linux", ""
        if "uname -m" in cmd:
            return 0, "x86_64", ""
        if "/etc/os-release" in cmd:
            return 0, 'PRETTY_NAME="Ubuntu 24.04.1 LTS"', ""
        if cmd == "nproc":
            return 0, "8", ""
        if "/proc/meminfo" in cmd:
            return 0, "MemTotal:       16777216 kB", ""
        if "/sys/firmware/efi" in cmd:
            return 0, "UEFI", ""
        if "lsblk" in cmd:
            return 0, lsblk_sample, ""
        if "vgs --units b" in cmd:
            return 0, vgs_sample, ""
        if "vgs --noheadings" in cmd:
            return 0, "40000000000", ""
        if "lvs --units b" in cmd:
            return 0, lvs_sample, ""
        if "pvs --units b" in cmd:
            return 0, pvs_sample, ""
        if "lvs --noheadings --units b" in cmd:
            return 0, "17179869184 2.5", ""
        if "lvs --noheadings -o snap_percent" in cmd:
            return 0, "12.4 swi-a-s---", ""
        if "lvcreate" in cmd or "fsfreeze" in cmd or "lvremove" in cmd:
            return 0, "", ""
        if "ip -j addr" in cmd:
            return 0, '[{"ifname":"eth0","address":"00:11:22:33:44:55","addr_info":[{"family":"inet","local":"10.0.0.10"}]}]', ""
        return 0, "", ""

    fake_ssh = MagicMock()
    raw_block = b"LINUX_RAW_DISK_BLOCK_CONTENT" + (b"\x00" * (1024 * 1024 - 28))
    fake_stdout = io.BytesIO(raw_block)
    fake_stdout.channel = MagicMock()
    fake_stdout.channel.recv_exit_status.return_value = 0
    fake_stderr = io.BytesIO(b"")
    fake_ssh.exec_command.return_value = (MagicMock(), fake_stdout, fake_stderr)

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.linux.discovery.open_ssh_client", return_value=fake_ssh), \
             patch("app.worker.adapters.linux.discovery.run_ssh_command", side_effect=fake_run_ssh), \
             patch("app.worker.adapters.linux.snapshot.open_ssh_client", return_value=fake_ssh), \
             patch("app.worker.adapters.linux.snapshot.run_ssh_command", side_effect=fake_run_ssh), \
             patch("app.worker.adapters.linux.replication.open_ssh_client", return_value=fake_ssh):

            disc = run_linux_ssh_discovery({"address": "10.0.0.10", "username": "root", "decrypted_secret": "pw"})
            assert disc["os_version"] == "Ubuntu 24.04.1 LTS"
            assert disc["firmware_type"] == "UEFI"
            assert disc["cbt_capable"] is False  # Agentless LVM is NOT CBT!
            assert disc["snapshot_capable"] is True
            assert len(disc["disks"]) == 2
            internal = [d for d in disc["disks"] if d["is_internal"]]
            assert len(internal) == 1
            assert internal[0]["disk_metadata"]["vg_name"] == "vg0"
            assert len(internal[0]["partitions"]) >= 2

            snap = create_linux_snapshot("src-1", "dsk-1", {
                "connection_info": {"address": "10.0.0.10"},
                "disk_metadata": internal[0]["disk_metadata"],
                "fs_freeze": True,
            })
            assert snap["consistency_level"] == "Filesystem-consistent"
            assert any("fsfreeze --freeze /data" in c for c in executed_cmds)
            assert any("fsfreeze --unfreeze /data" in c for c in executed_cmds)
            assert any("lvcreate --snapshot" in c for c in executed_cmds)

            health = verify_linux_snapshot_health({"connection_info": {"address": "10.0.0.10"}, "snapshot_ref": snap["snapshot_ref"]})
            assert health["valid"] is True
            assert health["cow_usage_percent"] == 12.4

            dest_raw = str(tmp_path / "disk1.raw")
            copy_res = copy_linux_snapshot_to_staging(
                snap["snapshot_ref"], dest_raw, len(raw_block), {"connection_info": {"address": "10.0.0.10"}}
            )
            assert copy_res["checksum"] == hashlib.sha256(raw_block).hexdigest()
            assert copy_res["bytes_copied"] == len(raw_block)

            del_res = delete_linux_snapshot(snap["snapshot_ref"], {"replication_verified": True, "connection_info": {"address": "10.0.0.10"}})
            assert del_res["status"] == "RELEASED"
            assert any("lvremove -f" in c for c in executed_cmds)
    finally:
        settings.execution_mode = prev_mode


def test_agentless_windows_winrm_discovery_vss_and_disk2vhd(tmp_path):
    """Verify Agentless Windows WinRM Discovery, VSS writer evaluation, and Disk2vhd VHDX staging."""
    vss_text = (
        "Writer name: 'System Writer'\n   State: [1] Stable\n   Last error: No error\n\n"
        "Writer name: 'SqlServerWriter'\n   State: [1] Stable\n   Last error: No error\n"
    )
    disc_json = json.dumps({
        "caption": "Microsoft Windows Server 2022 Standard",
        "build": "20348",
        "arch": "64-bit",
        "cpu_cores": 8,
        "cpu_threads": 16,
        "memory_bytes": 34359738368,
        "firmware_type": "UEFI",
        "bitlocker_active": False,
        "vss_raw": vss_text,
        "virtio_drivers": [],
        "disks": [{
            "number": 0,
            "device": r"\\.\PhysicalDrive0",
            "serial": "WIN-SN-01",
            "wwn": "wwn-1",
            "device_uuid": "guid-1",
            "model": "HPE Logical Volume",
            "size_bytes": 107374182400,
            "used_bytes": 40000000000,
            "is_internal": True,
            "is_boot_disk": True,
            "partition_table": "GPT",
            "storage_layout": "Standard",
            "bus_type": "RAID",
            "encryption": "None",
            "partitions": [
                {"name": "Partition 1", "start_offset": 1048576, "size_bytes": 268435456, "fs_type": "FAT32", "mountpoint": "EFI", "fs_uuid": "esp", "is_efi": True, "is_system_reserved": False},
                {"name": "Partition 2", "start_offset": 269484032, "size_bytes": 107000000000, "fs_type": "NTFS", "mountpoint": "C:\\", "fs_uuid": "volc", "is_efi": False, "is_system_reserved": False},
            ],
        }],
    })
    vhdx_bytes = b"vhdxfile" + (b"\x00" * 65528)
    vhdx_sha = hashlib.sha256(vhdx_bytes).hexdigest()

    def fake_ps(session, script):
        if "Win32_OperatingSystem" in script and "Get-Disk" in script:
            return 0, disc_json, ""
        if "vssadmin list writers" in script:
            return 0, vss_text, ""
        if "Win32_ShadowCopy" in script:
            return 0, json.dumps({"shadow_id": "{1111-2222}", "device_object": r"\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopy1"}), ""
        if "Test-Path" in script and "EXISTS" in script:
            return 0, "EXISTS", ""
        if "Start-Process" in script and "Get-FileHash" in script:
            return 0, json.dumps({"remote_path": r"C:\P2VTemp\disk.vhdx", "size_bytes": len(vhdx_bytes), "sha256": vhdx_sha}), ""
        if "ToBase64String" in script:
            return 0, base64.b64encode(vhdx_bytes).decode("ascii"), ""
        return 0, "", ""

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.windows.discovery.open_winrm_session", return_value=MagicMock()), \
             patch("app.worker.adapters.windows.discovery.run_powershell", side_effect=fake_ps), \
             patch("app.worker.adapters.windows.vss.open_winrm_session", return_value=MagicMock()), \
             patch("app.worker.adapters.windows.vss.run_powershell", side_effect=fake_ps), \
             patch("app.worker.adapters.windows.replication.open_winrm_session", return_value=MagicMock()), \
             patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_ps):

            disc = run_windows_winrm_discovery({"address": "10.0.0.20", "username": "Administrator", "decrypted_secret": "pw"})
            assert "Windows Server 2022" in disc["os_version"]
            assert disc["cbt_capable"] is False  # Disk2vhd is NOT CBT!
            assert disc["virtio_installed"] is False
            assert len(disc["vss_writers"]) == 2

            snap = create_windows_vss_snapshot("src-win", "dsk-0", {
                "connection_info": {"address": "10.0.0.20"},
                "disk_metadata": disc["disks"][0]["disk_metadata"],
            })
            assert snap["consistency_level"] == "Application-consistent"
            assert snap["vss_state"] == "APP_CONSISTENT_VERIFIED"

            dest_raw = str(tmp_path / "win_disk0.raw")
            copy_res = copy_windows_vss_to_staging(
                snap["snapshot_ref"], dest_raw, len(vhdx_bytes), {"connection_info": {"address": "10.0.0.20"}, "disk_metadata": disc["disks"][0]["disk_metadata"]}
            )
            assert copy_res["source_format"] == "vhdx"
            assert copy_res["checksum"] == vhdx_sha
            assert copy_res["staging_raw_path"].endswith(".vhdx")
    finally:
        settings.execution_mode = prev_mode

    # Also verify VSS writer failure policy enforcement
    # [5] Waiting for completion / No error (normal post-WMI shadow copy state) is healthy
    wc_res = evaluate_vss_writers(
        [
            {"name": "System Writer", "state": "[5] Waiting for completion", "last_error": "No error"},
            {"name": "MSSearch Service Writer", "state": "[5] Waiting for completion", "last_error": "No error"},
            {"name": "WMI Writer", "state": "[5] Waiting for completion", "last_error": "No error"},
        ],
        allow_crash_consistent=False,
    )
    assert wc_res["healthy"] is True
    assert wc_res["consistency_level"] == "Filesystem-consistent"
    # Non-'No error' on [5] still fails when crash-consistent fallback is disabled
    with pytest.raises(RuntimeError, match="VSS_WRITER_ERROR"):
        evaluate_vss_writers(
            [{"name": "WMI Writer", "state": "[5] Waiting for completion", "last_error": "Retryable error"}],
            allow_crash_consistent=False,
        )
    with pytest.raises(RuntimeError, match="VSS_WRITER_ERROR"):
        evaluate_vss_writers([{"name": "SqlServerWriter", "state": "[7] Failed", "last_error": "Timed out"}], allow_crash_consistent=False)
    fallback = evaluate_vss_writers([{"name": "SqlServerWriter", "state": "[7] Failed", "last_error": "Timed out"}], allow_crash_consistent=True)
    assert fallback["consistency_level"] == "Crash-consistent"


def test_real_qemu_img_convert_and_signed_staging_download(mvp_client, tmp_path):
    """Run actual qemu-img convert + check on a real RAW image and test signed Staging HTTP download."""
    ver = get_qemu_img_version()
    assert "qemu-img" in ver.lower() or ver != "unknown"

    job_dir = os.path.join(settings.staging_storage_path, "job-qemutest")
    os.makedirs(job_dir, exist_ok=True)
    src_raw = os.path.join(job_dir, "disk0.raw")
    dst_qcow2 = os.path.join(job_dir, "disk0.qcow2")

    with open(src_raw, "wb") as f:
        buf = bytearray(2 * 1024 * 1024)
        buf[510] = 0x55
        buf[511] = 0xAA
        f.write(buf)

    res = convert_image_to_qcow2(src_raw, dst_qcow2, source_format="raw", virtual_size_bytes=2 * 1024 * 1024, snapshot_verified=True, job_id="job-qemutest")
    assert res["used_qemu_binary"] is True
    assert res["target_format"] == "qcow2"
    assert os.path.exists(dst_qcow2)

    # Test signed Staging HTTP download endpoint
    tok = create_staging_download_token("job-qemutest", "disk0.qcow2")
    ok_resp = mvp_client.get(f"/staging-images/job-qemutest/disk0.qcow2?token={tok}")
    assert ok_resp.status_code == 200
    assert hashlib.sha256(ok_resp.content).hexdigest() == res["checksum"]

    bad_resp = mvp_client.get("/staging-images/job-qemutest/disk0.qcow2?token=0.invalid")
    assert bad_resp.status_code == 403


def test_harvester_v18_ready_polling_and_worker_lease_fencing(mvp_client):
    """Verify Harvester v1.8.2 Ready polling, Idempotency labels, and Worker Lease fencing."""
    harvester = HarvesterAdapter()
    calls = []

    def fake_api(method, path, body=None, timeout=30):
        calls.append((method, path))
        if method == "GET" and "virtualmachineimages/img-ready" in path:
            if len([c for c in calls if c[0] == "GET"]) == 1:
                return 404, {"message": "not found"}
            return 200, {"status": {"conditions": [{"type": "Imported", "status": "True", "message": "Imported OK"}]}}
        if method == "POST" and path.endswith("/virtualmachineimages"):
            assert body["metadata"]["labels"]["p2v.migration/job-id"] == "job-h1"
            return 201, {"status": {"conditions": [{"type": "Imported", "status": "Unknown"}], "progress": 50}}
        if method == "GET" and "virtualmachines/vm-h1" in path:
            return 404, {"message": "not found"}
        if method == "POST" and path.endswith("/virtualmachines"):
            assert "harvesterhci.io/volumeClaimTemplates" in body["metadata"]["annotations"]
            return 201, {"metadata": {"uid": "k8s-uid-9999"}}
        return 200, {}

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch.object(harvester, "_api_request", side_effect=fake_api), patch("time.sleep", return_value=None):
            img_res = harvester.register_virtual_machine_image(
                image_name="img-ready",
                namespace="default",
                staging_url="http://p2v/staging-images/job-h1/disk.qcow2?token=abc",
                checksum="deadbeef",
                job_id="job-h1",
                disk_id="dsk-1",
            )
            assert img_res["status"] == "ACTIVE"
            assert "Imported" in img_res["ready_reason"]

            vm_res = harvester.provision_virtual_machine(
                vm_name="vm-h1",
                namespace="default",
                cpu_cores=4,
                memory_gib=8,
                firmware="UEFI",
                disk_bus="sata",
                nic_model="virtio",
                os_type="Windows",
                image_names=["img-ready"],
                job_id="job-h1",
                disk_sizes_gib=[80],
            )
            assert vm_res["vm_uid"] == "k8s-uid-9999"
    finally:
        settings.execution_mode = prev_mode

    # Test Worker Lease exclusive locking and fencing
    db = SessionLocal()
    try:
        lease1 = acquire_or_renew_lease(db, "job-lease-1", worker_id="worker-A", ttl_seconds=60)
        assert lease1.fencing_token == 1
        with pytest.raises(RuntimeError, match="WORKER_LEASE_CONFLICT"):
            acquire_or_renew_lease(db, "job-lease-1", worker_id="worker-B", ttl_seconds=60)
        release_lease(db, "job-lease-1", worker_id="worker-A")
        node = report_worker_health(db, worker_id="worker-A", active_jobs=0)
        assert node.staging_total_bytes > 0
    finally:
        db.close()

    # Test new MVP endpoints: /sources/{id}/test-connection, /targets/harvester/preflight, /workers
    conn_res = mvp_client.post("/api/v1/sources/src-lnx-001/test-connection")
    assert conn_res.status_code == 200
    assert conn_res.json()["reachable"] is True

    pf_res = mvp_client.get("/api/v1/targets/harvester/preflight")
    assert pf_res.status_code == 200
    assert pf_res.json()["reachable"] is True

    wk_res = mvp_client.get("/api/v1/workers")
    assert wk_res.status_code == 200
    assert len(wk_res.json()["workers"]) >= 1


def test_multi_stage_live_progress_callbacks(tmp_path):
    """Verify progress callbacks across Adaptation, QCOW2 Conversion, Harvester Image Registration, and Orchestrator."""
    from app.worker.adaptation.engine import GuestAdaptationEngine
    from app.worker.orchestrator import _format_step_progress_message

    src_raw = str(tmp_path / "source-disk.raw")
    with open(src_raw, "wb") as f:
        f.write(b"\x55\xaa" * (512 * 1024))  # 1 MiB

    # 1. Guest Adaptation progress callback
    adapt_events = []
    engine = GuestAdaptationEngine()
    adapt_res = engine.adapt_disk_image(
        job_id="job-prog-test",
        disk_id="dsk-prog-01",
        source_generation_path=src_raw,
        stage="test",
        generation=1,
        os_type="Linux",
        os_version="Ubuntu 22.04 LTS",
        architecture="x86_64",
        source_firmware="UEFI",
        target_firmware="UEFI",
        partition_style="GPT",
        disk_bus="virtio",
        nic_model="virtio",
        progress_callback=lambda d, t, spd, sub: adapt_events.append((d, t, spd, sub)),
    )
    adapt_stages = {e[3] for e in adapt_events}
    assert "hashing_source" in adapt_stages
    assert "copying_work_image" in adapt_stages
    assert "adapting_guest" in adapt_stages
    assert "verifying_adaptation_hash" in adapt_stages
    assert adapt_events[-1][0] == adapt_events[-1][1]

    # 2. QCOW2 conversion progress callback
    conv_events = []
    dst_qcow2 = str(tmp_path / "converted.qcow2")
    conv_res = convert_image_to_qcow2(
        source_image_path=adapt_res["work_image_path"],
        target_qcow2_path=dst_qcow2,
        source_format="raw",
        virtual_size_bytes=1024 * 1024,
        snapshot_verified=True,
        job_id="job-prog-test",
        progress_callback=lambda d, t, spd, sub: conv_events.append((d, t, spd, sub)),
    )
    conv_stages = {e[3] for e in conv_events}
    assert "converting_qcow2" in conv_stages
    assert "hashing_qcow2" in conv_stages
    assert conv_events[-1][0] == conv_events[-1][1]
    assert conv_res["checksum"]

    # 3. Harvester image registration progress callback (direct upload + polling)
    harvester = HarvesterAdapter()
    img_events = []
    poll_state = {"calls": 0}

    def fake_api_req(method, path, body=None, timeout=30):
        if method == "GET" and "/virtualmachineimages/img-prog" in path:
            poll_state["calls"] += 1
            if poll_state["calls"] == 1:
                return 404, {"message": "Not Found"}
            if poll_state["calls"] == 2:
                return 200, {
                    "metadata": {"name": "img-prog", "labels": {"migration.infinitystack.io/job": "job-prog-test"}},
                    "spec": {"sourceType": "upload"},
                    "status": {"progress": 50, "conditions": [{"type": "Imported", "status": "False"}]},
                }
            return 200, {
                "metadata": {"name": "img-prog", "labels": {"migration.infinitystack.io/job": "job-prog-test"}},
                "spec": {"sourceType": "upload"},
                "status": {"progress": 100, "conditions": [{"type": "Imported", "status": "True"}]},
            }
        if method == "POST" and path.endswith("/virtualmachineimages"):
            return 201, {
                "metadata": {"name": "img-prog", "labels": {"migration.infinitystack.io/job": "job-prog-test"}},
                "spec": {"sourceType": "upload"},
                "status": {},
            }
        if method == "GET" and "/v1/harvester/harvesterhci.io.virtualmachineimages/" in path:
            return 200, {"actions": {"upload": "https://harvester.internal/v1/harvester/upload"}}
        return 200, {}

    def fake_upload(upload_url, local_file_path, timeout_seconds=1800, progress_callback=None):
        sz = os.path.getsize(local_file_path)
        if progress_callback:
            progress_callback(sz // 2, sz, 25.0, "uploading_image")
            progress_callback(sz, sz, 30.0, "uploading_image")

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch.object(harvester, "_api_request", side_effect=fake_api_req), \
             patch.object(harvester, "_stream_upload_qcow2", side_effect=fake_upload), \
             patch("app.worker.harvester.client.time.sleep", return_value=None):
            reg = harvester.register_virtual_machine_image(
                image_name="img-prog",
                namespace="default",
                staging_url="http://staging/img.qcow2",
                checksum=conv_res["checksum"],
                job_id="job-prog-test",
                disk_id="dsk-prog-01",
                local_file_path=dst_qcow2,
                progress_callback=lambda d, t, spd, sub: img_events.append((d, t, spd, sub)),
            )
            assert reg["status"] == "ACTIVE"
    finally:
        settings.execution_mode = prev_mode

    img_stages = {e[3] for e in img_events}
    assert "preparing_harvester_image" in img_stages
    assert "uploading_image" in img_stages
    assert "polling_harvester_import" in img_stages
    assert img_events[-1][0] == img_events[-1][1]

    # 4. Korean stage message formatting sanity check
    assert "QCOW2 포맷 변환 중" in _format_step_progress_message("[1/1]", "converting_qcow2", 50, 100, 50.0, 120.5)
    assert "Infinitystack QCOW2 업로드 중" in _format_step_progress_message("[1/1]", "uploading_image", 1024 ** 3, 2 * (1024 ** 3), 50.0, 45.2)
    assert "격리 작업 이미지 복제 중" in _format_step_progress_message("[1/1]", "copying_work_image", 1024 ** 3, 2 * (1024 ** 3), 50.0, 220.0)


def test_windows_vm_manifest_virtio_container_disk_default_and_override():
    """Windows VM manifests default to registry.suse.com/suse/vmdp/vmdp:2.5.5, allow per-plan override, and allow empty string to disable."""
    harvester = HarvesterAdapter()
    prev_img = settings.windows_virtio_container_disk_image
    try:
        settings.windows_virtio_container_disk_image = "registry.suse.com/suse/vmdp/vmdp:2.5.5"

        # 1. Default (virtio_container_disk_image=None) -> uses server default with IfNotPresent
        m_default = harvester.build_virtual_machine_manifest(
            vm_name="win-default-cdrom",
            namespace="default",
            cpu_cores=2,
            memory_gib=4,
            firmware="UEFI",
            disk_bus="sata",
            nic_model="virtio",
            os_type="Windows",
            image_names=["img-win-01"],
            job_id="job-win-1",
        )
        t_spec_def = m_default["spec"]["template"]["spec"]
        cd_vols = [v for v in t_spec_def["volumes"] if v["name"] == "virtio-container-disk"]
        assert len(cd_vols) == 1
        assert cd_vols[0]["containerDisk"]["image"] == "registry.suse.com/suse/vmdp/vmdp:2.5.5"
        assert cd_vols[0]["containerDisk"]["imagePullPolicy"] == "IfNotPresent"

        # 2. Explicit empty string ("") -> disables CD-ROM attachment even when server default is set
        m_disabled = harvester.build_virtual_machine_manifest(
            vm_name="win-no-cdrom",
            namespace="default",
            cpu_cores=2,
            memory_gib=4,
            firmware="UEFI",
            disk_bus="sata",
            nic_model="virtio",
            os_type="Windows",
            image_names=["img-win-01"],
            job_id="job-win-2",
            virtio_container_disk_image="",
        )
        t_spec_dis = m_disabled["spec"]["template"]["spec"]
        assert "virtio-container-disk" not in [d["name"] for d in t_spec_dis["domain"]["devices"]["disks"]]
        assert "virtio-container-disk" not in [v["name"] for v in t_spec_dis["volumes"]]

        # 3. Custom per-plan air-gapped registry override
        m_custom = harvester.build_virtual_machine_manifest(
            vm_name="win-custom-cdrom",
            namespace="default",
            cpu_cores=2,
            memory_gib=4,
            firmware="UEFI",
            disk_bus="sata",
            nic_model="virtio",
            os_type="Windows",
            image_names=["img-win-01"],
            job_id="job-win-3",
            virtio_container_disk_image="harbor.corp.local/suse/vmdp:2.5.5",
        )
        t_spec_cust = m_custom["spec"]["template"]["spec"]
        cust_vols = [v for v in t_spec_cust["volumes"] if v["name"] == "virtio-container-disk"]
        assert len(cust_vols) == 1
        assert cust_vols[0]["containerDisk"]["image"] == "harbor.corp.local/suse/vmdp:2.5.5"
    finally:
        settings.windows_virtio_container_disk_image = prev_img


