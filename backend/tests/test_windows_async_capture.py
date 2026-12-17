import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.worker.adapters.windows.replication import copy_windows_vss_to_staging
from app.worker.orchestrator import _format_step_progress_message


def test_windows_async_capture_polling_recovers_from_transient_winrm_400(tmp_path):
    """Verify detached Win32_Process launch, live progress callbacks, transient WinRM 400 recovery, and cleanup."""
    vhdx_bytes = b"vhdxfile" + (b"\x01" * 4088)
    vhdx_sha = hashlib.sha256(vhdx_bytes).hexdigest()

    progress_events = []
    cleanup_called = []
    poll_step = {"count": 0}
    sessions_opened = []

    def fake_open_session(conn_info):
        sess = object()
        sessions_opened.append(sess)
        return sess

    def fake_run_ps(sess, script):
        if "Win32_Process" in script and "async_launched" in script:
            return (
                0,
                json.dumps(
                    {
                        "mode": "async_launched",
                        "pid": 4321,
                        "status_file": r"C:\Temp\p2v_status_test.json",
                        "script_file": r"C:\Temp\p2v_cap_test.ps1",
                        "runner_file": r"C:\Temp\p2v_run_test.ps1",
                        "target_dir": r"D:\P2VTemp",
                        "target_path": r"D:\P2VTemp\000001.vhdx",
                        "stem_name": "000001",
                    }
                ),
                "",
            )
        if "Remove-Item -Path" in script and "p2v_status_test.json" in script:
            cleanup_called.append(script)
            return 0, "", ""
        if "disk2vhd_alive" in script:
            poll_step["count"] += 1
            n = poll_step["count"]
            if n == 1:
                return (
                    0,
                    json.dumps(
                        {
                            "alive": True,
                            "disk2vhd_alive": True,
                            "file_size_bytes": 2048,
                            "status": {
                                "state": "capturing_vhdx",
                                "target_dir": r"D:\P2VTemp",
                                "target_path": r"D:\P2VTemp\000001.vhdx",
                                "stem_name": "000001",
                                "bytes_written": 2048,
                            },
                        }
                    ),
                    "",
                )
            if n == 2:
                # Simulate transient WinRM HTTP 400 during long-running capture
                raise RuntimeError("SOURCE_CONNECTION_FAILED: WinRM PowerShell execution error: Bad HTTP response returned from server. Code 400")
            if n == 3:
                return (
                    0,
                    json.dumps(
                        {
                            "alive": True,
                            "disk2vhd_alive": False,
                            "file_size_bytes": len(vhdx_bytes),
                            "status": {
                                "state": "hashing_remote_vhdx",
                                "bytes_written": len(vhdx_bytes),
                            },
                        }
                    ),
                    "",
                )
            return (
                0,
                json.dumps(
                    {
                        "alive": False,
                        "disk2vhd_alive": False,
                        "file_size_bytes": len(vhdx_bytes),
                        "status": {
                            "state": "completed",
                            "result": {
                                "remote_path": r"D:\P2VTemp\000001.vhdx",
                                "size_bytes": len(vhdx_bytes),
                                "sha256": vhdx_sha,
                            },
                        },
                    }
                ),
                "",
            )
        return 0, "", ""

    def fake_pull(conn_info, remote_target, remote_size, local_dest, **kwargs):
        assert remote_target == r"D:\P2VTemp\000001.vhdx"
        assert remote_size == len(vhdx_bytes)
        Path(local_dest).write_bytes(vhdx_bytes)

    prev_mode = settings.execution_mode
    prev_auto = settings.windows_disk2vhd_auto_install
    settings.execution_mode = "production"
    settings.windows_disk2vhd_auto_install = False
    try:
        with patch("app.worker.adapters.windows.replication.open_winrm_session", side_effect=fake_open_session), \
             patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_run_ps), \
             patch("app.worker.adapters.windows.replication.pull_windows_vhdx_parallel", side_effect=fake_pull), \
             patch("app.worker.adapters.windows.replication.get_active_script", side_effect=lambda k, default: default):
            res = copy_windows_vss_to_staging(
                "vss-async-1",
                str(tmp_path / "000001.partial.raw"),
                len(vhdx_bytes),
                {
                    "connection_info": {"address": "192.168.219.8"},
                    "disk_metadata": {"disk_number": 0, "drive_letters": ["C:", "D:"]},
                    "is_boot_disk": True,
                    "internal_disk_count": 1,
                    "capture_poll_interval_sec": 0.0,
                    "progress_callback": lambda cur, tot, spd, stg: progress_events.append((cur, tot, stg)),
                },
            )
    finally:
        settings.execution_mode = prev_mode
        settings.windows_disk2vhd_auto_install = prev_auto

    assert res["checksum"] == vhdx_sha
    assert res["source_format"] == "vhdx"
    # Session refreshed after transient HTTP 400
    assert len(sessions_opened) == 2
    assert len(cleanup_called) == 1
    stages = [e[2] for e in progress_events]
    assert "capturing_vhdx" in stages
    assert "hashing_remote_vhdx" in stages
    assert "transferring" in stages
    assert "verifying_sha256" in stages


def test_windows_async_capture_propagates_background_stall_failure(tmp_path):
    """Verify background Disk2vhd growth-stall error is surfaced immediately instead of hanging."""

    def fake_run_ps(sess, script):
        if "Win32_Process" in script and "async_launched" in script:
            return (
                0,
                json.dumps(
                    {
                        "mode": "async_launched",
                        "pid": 9999,
                        "status_file": r"C:\Temp\p2v_status_fail.json",
                        "script_file": r"C:\Temp\p2v_cap_fail.ps1",
                        "runner_file": r"C:\Temp\p2v_run_fail.ps1",
                        "target_dir": r"D:\P2VTemp",
                        "target_path": r"D:\P2VTemp\000001.vhdx",
                        "stem_name": "000001",
                    }
                ),
                "",
            )
        if "disk2vhd_alive" in script:
            return (
                0,
                json.dumps(
                    {
                        "alive": False,
                        "disk2vhd_alive": False,
                        "file_size_bytes": 1048576,
                        "status": {
                            "state": "failed",
                            "error": "Disk2vhd stalled with no file growth for 900s at 1048576B on 'D:\\P2VTemp\\000001.vhdx'",
                        },
                    }
                ),
                "",
            )
        return 0, "", ""

    prev_mode = settings.execution_mode
    prev_auto = settings.windows_disk2vhd_auto_install
    settings.execution_mode = "production"
    settings.windows_disk2vhd_auto_install = False
    try:
        with patch("app.worker.adapters.windows.replication.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_run_ps), \
             patch("app.worker.adapters.windows.replication.get_active_script", side_effect=lambda k, default: default):
            with pytest.raises(RuntimeError, match="no file growth for 900s"):
                copy_windows_vss_to_staging(
                    "vss-async-fail",
                    str(tmp_path / "fail.raw"),
                    1024 * 1024 * 1024,
                    {
                        "connection_info": {"address": "192.168.219.8"},
                        "disk_metadata": {"disk_number": 0, "drive_letters": ["C:"]},
                        "capture_poll_interval_sec": 0.0,
                    },
                )
    finally:
        settings.execution_mode = prev_mode
        settings.windows_disk2vhd_auto_install = prev_auto


def test_progress_message_formatting_for_async_capture_and_remote_hash():
    msg_cap = _format_step_progress_message("[1/1]", "capturing_vhdx", 100 * 1024**3, 500 * 1024**3, 20.0, 95.5)
    assert "100.00 / 500.00 GiB (20.0%)" in msg_cap
    assert "95.50 MB/s" in msg_cap

    msg_hash = _format_step_progress_message("[1/1]", "hashing_remote_vhdx", 450 * 1024**3, 450 * 1024**3, 100.0, 0.0)
    assert "원격 VHDX SHA-256 해시 계산 중 (450.00 GiB)" in msg_hash


def test_async_capture_uses_estimated_bytes_and_skips_recovery_and_p2vtemp(tmp_path):
    """Verify estimated_bytes overrides stale disk_size_bytes and scripts exclude P2VTemp/*.vhdx & Recovery."""
    from app.services.script_registry import DEFAULT_AUTOMATION_SCRIPTS
    from app.worker.adapters.windows.discovery import WINDOWS_DISCOVERY_PS

    # 1) Discovery scripts exclude leftover P2VTemp\*.vhdx from disk used_bytes
    assert r":\P2VTemp" in WINDOWS_DISCOVERY_PS
    assert "*.vhdx" in WINDOWS_DISCOVERY_PS
    reg_by_key = {s["script_key"]: s["content"] for s in DEFAULT_AUTOMATION_SCRIPTS}
    assert r":\P2VTemp" in reg_by_key["windows_discovery"]
    assert "de94bba4-06d1-4d40-a16a-bfd50179d6ac" in reg_by_key["windows_disk2vhd_capture"]
    assert "estimated_bytes" in reg_by_key["windows_disk2vhd_capture"]

    # 2) Polling uses status.estimated_bytes instead of inflated stale disk_size_bytes
    vhdx_bytes = b"vhdxfile" + (b"\x02" * 4088)
    vhdx_sha = hashlib.sha256(vhdx_bytes).hexdigest()
    progress_events = []
    poll_n = {"n": 0}

    def fake_run_ps(sess, script):
        if "Win32_Process" in script and "async_launched" in script:
            return 0, json.dumps({
                "mode": "async_launched",
                "pid": 5555,
                "status_file": r"C:\Temp\p2v_est.json",
                "script_file": r"C:\Temp\p2v_cap_est.ps1",
                "runner_file": r"C:\Temp\p2v_run_est.ps1",
                "target_dir": r"D:\P2VTemp",
                "target_path": r"D:\P2VTemp\000001.vhdx",
                "stem_name": "000001",
            }), ""
        if "disk2vhd_alive" in script:
            poll_n["n"] += 1
            if poll_n["n"] == 1:
                return 0, json.dumps({
                    "alive": True,
                    "disk2vhd_alive": True,
                    "file_size_bytes": 2000,
                    "status": {
                        "state": "capturing_vhdx",
                        "bytes_written": 2000,
                        "estimated_bytes": 4096,
                    },
                }), ""
            return 0, json.dumps({
                "alive": False,
                "disk2vhd_alive": False,
                "file_size_bytes": len(vhdx_bytes),
                "status": {
                    "state": "completed",
                    "result": {
                        "remote_path": r"D:\P2VTemp\000001.vhdx",
                        "size_bytes": len(vhdx_bytes),
                        "sha256": vhdx_sha,
                    },
                },
            }), ""
        return 0, "", ""

    def fake_pull(conn_info, remote_target, remote_size, local_dest, **kwargs):
        Path(local_dest).write_bytes(vhdx_bytes)

    prev_mode = settings.execution_mode
    prev_auto = settings.windows_disk2vhd_auto_install
    settings.execution_mode = "production"
    settings.windows_disk2vhd_auto_install = False
    try:
        with patch("app.worker.adapters.windows.replication.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.replication.run_powershell", side_effect=fake_run_ps), \
             patch("app.worker.adapters.windows.replication.pull_windows_vhdx_parallel", side_effect=fake_pull), \
             patch("app.worker.adapters.windows.replication.get_active_script", side_effect=lambda k, default: default):
            copy_windows_vss_to_staging(
                "vss-est-1",
                str(tmp_path / "est.raw"),
                999999,  # stale inflated disk_size_bytes
                {
                    "connection_info": {"address": "192.168.219.8"},
                    "disk_metadata": {"disk_number": 0, "drive_letters": ["C:", "D:"]},
                    "capture_poll_interval_sec": 0.0,
                    "progress_callback": lambda cur, tot, spd, stg: progress_events.append((cur, tot, stg)),
                },
            )
    finally:
        settings.execution_mode = prev_mode
        settings.windows_disk2vhd_auto_install = prev_auto

    cap_events = [e for e in progress_events if e[2] == "capturing_vhdx" and e[0] == 2000]
    assert len(cap_events) == 1
    assert cap_events[0][1] == 4096  # used estimated_bytes instead of stale 999999


def test_windows_discovery_guards_missing_manage_bde_and_vssadmin():
    """Verify Windows discovery/precheck scripts guard manage-bde & vssadmin for servers without BitLocker feature."""
    from app.services.script_registry import DEFAULT_AUTOMATION_SCRIPTS
    from app.worker.adapters.windows.discovery import WINDOWS_DISCOVERY_PS

    reg_by_key = {s["script_key"]: s["content"] for s in DEFAULT_AUTOMATION_SCRIPTS}
    assert WINDOWS_DISCOVERY_PS.strip() == reg_by_key["windows_discovery"].strip()

    for script in (WINDOWS_DISCOVERY_PS, reg_by_key["windows_discovery"]):
        assert "& manage-bde" not in script
        assert "& vssadmin" not in script
        assert "Get-Command manage-bde -ErrorAction SilentlyContinue" in script
        assert "Get-BitLockerVolume" in script
        assert "Win32_EncryptableVolume" in script
        assert "Get-Command vssadmin -ErrorAction SilentlyContinue" in script

    for key in ("windows_precheck", "windows_cbt_probe"):
        assert "Get-Command manage-bde -ErrorAction SilentlyContinue" in reg_by_key[key]


def test_resolve_existing_staged_generation_supports_windows_vhdx_and_gen2(tmp_path, monkeypatch):
    """Verify resume resolves 000001.vhdx / 000002.vhdx with vhdx format instead of falling back to missing .raw."""
    from unittest.mock import MagicMock
    from app.core.config import settings
    from app.worker.orchestrator import _infer_disk_image_format, _resolve_existing_staged_generation

    monkeypatch.setattr(settings, "staging_storage_path", str(tmp_path))

    # Mock DB session returning no checkpoint so disk fallback path is exercised
    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None

    job_id = "job-win-resume"
    disk_id = "dsk-src-win-01"
    gen_dir = tmp_path / job_id / disk_id / "generations"
    gen_dir.mkdir(parents=True, exist_ok=True)
    vhdx_gen1 = gen_dir / "000001.vhdx"
    vhdx_gen1.write_bytes(b"vhdxfile" + b"\x00" * 64)

    path, fmt, gen = _resolve_existing_staged_generation(fake_db, job_id, disk_id)
    assert path == str(vhdx_gen1)
    assert fmt == "vhdx"
    assert gen == 1

    # When generation 2 VHDX also exists, prefer gen 2
    vhdx_gen2 = gen_dir / "000002.vhdx"
    vhdx_gen2.write_bytes(b"vhdxfile" + b"\x00" * 64)
    path2, fmt2, gen2 = _resolve_existing_staged_generation(fake_db, job_id, disk_id)
    assert path2 == str(vhdx_gen2)
    assert fmt2 == "vhdx"
    assert gen2 == 2

    # When a VERIFIED Checkpoint points to an existing file, prefer it
    chk = MagicMock()
    chk.destination_id = str(vhdx_gen1)
    fake_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = chk
    path_chk, fmt_chk, gen_chk = _resolve_existing_staged_generation(fake_db, job_id, disk_id)
    assert path_chk == str(vhdx_gen1)
    assert fmt_chk == "vhdx"
    assert gen_chk == 1
    assert _infer_disk_image_format("000001.raw") == "raw"
    assert _infer_disk_image_format("000001.vhdx") == "vhdx"


def test_disk2vhd_capture_script_omits_unsupported_accepteula_flag():
    """Verify Disk2vhd uses HKCU EulaAccepted registry key and does NOT pass -accepteula CLI arg (which triggers Usage dialog)."""
    from pathlib import Path
    from app.services.script_registry import DEFAULT_AUTOMATION_SCRIPTS

    reg_by_key = {s["script_key"]: s["content"] for s in DEFAULT_AUTOMATION_SCRIPTS}
    capture_script = reg_by_key["windows_disk2vhd_capture"]
    assert "-accepteula" not in capture_script
    assert "EulaAccepted" in capture_script
    assert "$directTokens = @('-c') + $volTokens" in capture_script
    assert "mountvol.exe" in capture_script
    assert "System32\\WindowsPowerShell\\v1.0\\Modules" in capture_script

    rep_src = Path(__file__).resolve().parents[1] / "app" / "worker" / "adapters" / "windows" / "replication.py"
    rep_text = rep_src.read_text(encoding="utf-8")
    assert "@('-accepteula')" not in rep_text
    assert "EulaAccepted" in rep_text
    assert "$directTokens = @('-c') + $volTokens" in rep_text
    assert "mountvol.exe" in rep_text
    assert "System32\\WindowsPowerShell\\v1.0\\Modules" in rep_text


def test_reclaim_job_retry_staging_resources(tmp_path):
    """Verify retry reclamation frees quarantine, temp/partial files, and superseded gen1 only when gen2 exists."""
    from app.services.worker_lease import cleanup_job_staging_directory, reclaim_job_retry_staging_resources

    job_id = "job-reclaim-01"
    job_dir = tmp_path / job_id
    q_dir = tmp_path / "quarantine" / job_id
    q_dir.mkdir(parents=True)
    (q_dir / "failed.tmp.qcow2").write_bytes(b"q" * 1000)

    # Disk 1: has both gen1 and gen2 -> gen1 should be pruned, gen2 & work/test preserved
    d1_gen = job_dir / "dsk-01" / "generations"
    d1_work = job_dir / "dsk-01" / "work" / "test"
    d1_gen.mkdir(parents=True)
    d1_work.mkdir(parents=True)
    (d1_gen / "000001.vhdx").write_bytes(b"1" * 2000)
    (d1_gen / "000002.vhdx").write_bytes(b"2" * 2500)
    (d1_gen / "000002.11.abcd.snapshot.tmp").write_bytes(b"s" * 500)
    (d1_gen / "000002.vhdx.11.abcd.partial").write_bytes(b"p" * 600)
    (d1_work / "adapted.vhdx").write_bytes(b"w" * 3000)
    (job_dir / "job-reclaim-01-dsk-01-test-g2.qcow2.tmp.qcow2").write_bytes(b"t" * 700)

    # Disk 2: ONLY has gen1 (no gen2) -> gen1 MUST be preserved
    d2_gen = job_dir / "dsk-02" / "generations"
    d2_gen.mkdir(parents=True)
    (d2_gen / "000001.vhdx").write_bytes(b"1" * 1500)

    res = reclaim_job_retry_staging_resources(job_id, root_path=str(tmp_path), prune_superseded_gen1=True)
    assert res["quarantine_freed_bytes"] == 1000
    assert res["temp_freed_bytes"] == 500 + 600 + 700
    assert res["superseded_gen1_freed_bytes"] == 2000
    assert res["total_freed_bytes"] == 4800

    assert not q_dir.exists()
    assert not (d1_gen / "000001.vhdx").exists()
    assert (d1_gen / "000002.vhdx").exists()
    assert (d1_work / "adapted.vhdx").exists()
    assert (d2_gen / "000001.vhdx").exists()

    # Verify full cleanup also removes quarantine if recreated
    q_dir.mkdir(parents=True)
    (q_dir / "again.tmp.qcow2").write_bytes(b"x" * 400)
    freed_all = cleanup_job_staging_directory(job_id, root_path=str(tmp_path))
    assert freed_all == 2500 + 3000 + 1500 + 400
    assert not job_dir.exists()
    assert not q_dir.exists()


def test_harvester_url_download_mode_and_vm_volume_cap():
    """Verify URL download preference for reachable staging URLs and <=500 GiB VM volume capping."""
    from types import SimpleNamespace
    from app.worker.harvester.client import HarvesterAdapter
    from app.worker.orchestrator import _compute_target_vm_disk_size_gib

    assert HarvesterAdapter._is_cluster_reachable_staging_url("http://192.168.202.11:8000/staging-images/job-1/a.qcow2") is True
    assert HarvesterAdapter._is_cluster_reachable_staging_url("http://p2v-api:8000/staging-images/job-1/a.qcow2") is False
    assert HarvesterAdapter._is_cluster_reachable_staging_url("http://localhost:8000/staging-images/job-1/a.qcow2") is False

    # Longhorn validator.longhorn.io rejects 64-char SHA-256 in spec.checksum (requires 128-char SHA-512)
    adapter = HarvesterAdapter()
    sha256 = "a" * 64
    m256 = adapter.build_vm_image_manifest(
        image_name="img-test",
        namespace="default",
        staging_url="http://192.168.202.11:8000/staging-images/job-1/a.qcow2",
        checksum=sha256,
        description="test",
        source_type="download",
    )
    assert "checksum" not in m256["spec"]
    assert m256["metadata"]["annotations"]["p2v.migration/sha256"] == sha256

    sha512 = "b" * 128
    m512 = adapter.build_vm_image_manifest(
        image_name="img-test-512",
        namespace="default",
        staging_url="http://192.168.202.11:8000/staging-images/job-1/a.qcow2",
        checksum=sha512,
        description="test",
        source_type="download",
    )
    assert m512["spec"]["checksum"] == sha512

    # 2 TB physical disk with 138 GiB used -> auto-capped <= 500 GiB (recommended ~173 GiB)
    big_disk = SimpleNamespace(
        id="dsk-2tb",
        size_bytes=2000 * (1024 ** 3),
        used_bytes=138 * (1024 ** 3),
    )
    auto_gib = _compute_target_vm_disk_size_gib(big_disk, {})
    assert 138 < auto_gib <= 500

    # Explicit override > 500 GiB is still hard-capped at 500 GiB
    capped_gib = _compute_target_vm_disk_size_gib(big_disk, {"target_volume_sizes_gib": {"dsk-2tb": 900}})
    assert capped_gib == 500

    # Explicit valid override (e.g. 250 GiB) is honored
    custom_gib = _compute_target_vm_disk_size_gib(big_disk, {"target_volume_sizes_gib": {"dsk-2tb": 250}})
    assert custom_gib == 250


def test_ova_extraction_and_format_detection(tmp_path):
    """Verify VHDX/VMDK/OVA format detection and safe OVA tar extraction + OVF metadata parsing."""
    import tarfile
    import pytest
    from app.worker.image_migration import detect_image_format, extract_ova_disks

    assert detect_image_format("server01.vhdx") == "vhdx"
    assert detect_image_format("server01.VMDK") == "vmdk"
    assert detect_image_format("appliance.ova") == "ova"
    assert detect_image_format("disk.qcow2") == "qcow2"
    with pytest.raises(ValueError):
        detect_image_format("malware.exe")

    # Build a synthetic OVA archive containing an OVF descriptor and a VMDK disk
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    ovf_file = src_dir / "vm.ovf"
    ovf_file.write_text(
        "<Envelope><VirtualHardwareSection>"
        "<Item><ResourceType>3</ResourceType><VirtualQuantity>8</VirtualQuantity></Item>"
        "<Item><ResourceType>4</ResourceType><VirtualQuantity>16384</VirtualQuantity></Item>"
        "</VirtualHardwareSection></Envelope>",
        encoding="utf-8",
    )
    vmdk_file = src_dir / "vm-disk1.vmdk"
    vmdk_file.write_bytes(b"KDMV" + b"\x00" * 1024)

    ova_path = tmp_path / "vm.ova"
    with tarfile.open(ova_path, "w") as tf:
        tf.add(ovf_file, arcname="vm.ovf")
        tf.add(vmdk_file, arcname="vm-disk1.vmdk")

    out_dir = tmp_path / "extracted"
    disks, meta = extract_ova_disks(str(ova_path), str(out_dir))
    assert len(disks) == 1
    assert disks[0].endswith("vm-disk1.vmdk")
    assert meta["ovf_cpu"] == 8
    assert meta["ovf_memory_mib"] == 16384







