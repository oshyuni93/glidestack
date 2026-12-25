"""Unit tests for staging-side offline disk shrink (NTFS & ext4, >=300 GiB -> used * 1.30)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

from app.worker.conversion.disk_shrink import (
    GIB,
    _is_trailing_recovery_partition,
    _parse_ext_min_bytes,
    _parse_ntfsresize_min_bytes,
    _parse_parted_machine_output,
    check_shrink_runtime_available,
    compute_disk_shrink_plan,
    get_shrink_runtime_diagnostics,
    rebuild_qcow2_to_target_size,
    shrink_qcow2_image_offline,
)
from app.worker.orchestrator import _compute_target_vm_disk_size_gib


def test_shrink_plan_2tb_disk_with_130gib_used():
    plan = compute_disk_shrink_plan(
        disk_id="dsk-01",
        device="D:",
        size_bytes=int(1.78 * 1024 * GIB),  # ~1823 GiB
        used_bytes=130 * GIB,
    )
    assert plan.should_shrink is True
    assert plan.target_gib == 169  # ceil(130 * 1.30)
    assert plan.saved_gib == plan.physical_gib - 169
    assert plan.reason == "used_130gib_plus_30pct"


def test_shrink_plan_300gib_threshold_boundary():
    # 350 GiB >= 300 GiB -> shrink to 100 * 1.30 = 130 GiB
    p_above = compute_disk_shrink_plan(
        disk_id="dsk-above",
        device="/dev/sda",
        size_bytes=350 * GIB,
        used_bytes=100 * GIB,
    )
    assert p_above.should_shrink is True
    assert p_above.target_gib == 130

    # 250 GiB < 300 GiB -> do not shrink
    p_below = compute_disk_shrink_plan(
        disk_id="dsk-below",
        device="/dev/sdb",
        size_bytes=250 * GIB,
        used_bytes=80 * GIB,
    )
    assert p_below.should_shrink is False
    assert p_below.target_gib == 250
    assert p_below.reason == "below_threshold_300gib"


def test_shrink_plan_respects_disabled_and_custom_headroom():
    p_off = compute_disk_shrink_plan(
        disk_id="dsk-off",
        device="D:",
        size_bytes=450 * GIB,
        used_bytes=100 * GIB,
        disk_policy={"auto_shrink_enabled": False},
    )
    assert p_off.should_shrink is False
    assert p_off.target_gib == 450

    p_custom = compute_disk_shrink_plan(
        disk_id="dsk-custom",
        device="D:",
        size_bytes=1000 * GIB,
        used_bytes=130 * GIB,
        disk_policy={"auto_shrink_headroom_pct": 40},
    )
    assert p_custom.should_shrink is True
    assert p_custom.target_gib == 182  # ceil(130 * 1.40)


def test_shrink_plan_manual_override_and_max_cap():
    p_ov = compute_disk_shrink_plan(
        disk_id="dsk-ov",
        device="C:",
        size_bytes=1000 * GIB,
        used_bytes=130 * GIB,
        disk_policy={"target_volume_sizes_gib": {"dsk-ov": 220}},
    )
    assert p_ov.should_shrink is True
    assert p_ov.target_gib == 220
    assert p_ov.reason == "manual_override"

    # Clamped to max_vm_volume_gib=500
    p_cap = compute_disk_shrink_plan(
        disk_id="dsk-cap",
        device="C:",
        size_bytes=1000 * GIB,
        used_bytes=450 * GIB,
        max_vm_volume_gib=500,
    )
    assert p_cap.target_gib == 500


def test_parse_parted_and_fs_min_outputs():
    parted_out = "\n".join(
        [
            "BYT;",
            "/dev/nbd0:2000398934016B:unknown:512:512:gpt:Linux NBD:;",
            "1:1048576B:273678335B:272629760B:fat32:EFI system partition:boot, esp;",
            "2:273678336B:290455551B:16777216B::Microsoft reserved partition:msftres;",
            "3:290455552B:1998000000000B:1997709544449B:ntfs:Basic data partition:msftdata;",
            "4:1998000000512B:1999073741824B:1073741313B:ntfs:Recovery:hidden, diag;",
        ]
    )
    table, disk_b, parts = _parse_parted_machine_output(parted_out)
    assert table == "gpt"
    assert disk_b == 2000398934016
    assert len(parts) == 4
    assert _is_trailing_recovery_partition(parts[3]) is True
    assert _is_trailing_recovery_partition(parts[2]) is False

    ntfs_out = "You might resize at 139586437120 bytes or 139587 MB (freeing 1860812 MB)."
    assert _parse_ntfsresize_min_bytes(ntfs_out) == 139586437120

    ext_min = _parse_ext_min_bytes(
        "Estimated minimum size of the filesystem: 26214400",
        "Block size:               4096",
    )
    assert ext_min == 26214400 * 4096


def test_orchestrator_target_vm_disk_size_matches_shrunk_image():
    disk = SimpleNamespace(
        id="dsk-win-1",
        device="C:",
        size_bytes=1800 * GIB,
        used_bytes=130 * GIB,
    )
    # After offline shrink to 170 GiB, PVC size matches 170 GiB
    sz = _compute_target_vm_disk_size_gib(disk, {"auto_shrink_enabled": True}, actual_virtual_size_bytes=170 * GIB)
    assert sz == 170


def test_offline_shrink_skips_gracefully_on_xfs():
    orig_vsize = 1000 * GIB
    parted_xfs = "\n".join(
        [
            "BYT;",
            f"/dev/nbd0:{orig_vsize}B:unknown:512:512:gpt:Linux NBD:;",
            f"1:1048576B:{orig_vsize - 1048576}B:{orig_vsize - 2097152}B:xfs:root:;",
        ]
    )

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["qemu-img", "info"]:
            return 0, json.dumps({"virtual-size": orig_vsize}), ""
        if cmd[0] == "qemu-nbd":
            return 0, "", ""
        if cmd[0] == "partprobe":
            return 0, "", ""
        if cmd[0] == "parted":
            return 0, parted_xfs, ""
        if cmd[0] == "blkid":
            return 0, "xfs\n", ""
        return 0, "", ""

    with patch("app.worker.conversion.disk_shrink.check_shrink_runtime_available", return_value=(True, "ok")), \
         patch("app.worker.conversion.disk_shrink._find_free_nbd_device", return_value="/dev/nbd0"), \
         patch("app.worker.conversion.disk_shrink._wait_for_partition_node", return_value="/dev/nbd0p1"), \
         patch("app.worker.conversion.disk_shrink.os.path.exists", return_value=True), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run):
        res = shrink_qcow2_image_offline(qcow2_path="/tmp/fake.qcow2", target_gib=170, allow_tier2_rebuild=False)

    assert res.shrunk is False
    assert res.skipped is True
    assert "xfs" in res.reason.lower()
    assert res.final_virtual_bytes == orig_vsize


def test_offline_shrink_ntfs_with_trailing_recovery_mocked():
    orig_vsize = 1000 * GIB
    part_start = 290 * 1024 * 1024
    part_end = 998 * GIB
    parted_win = "\n".join(
        [
            "BYT;",
            f"/dev/nbd0:{orig_vsize}B:unknown:512:512:gpt:Linux NBD:;",
            "1:1048576B:273678335B:272629760B:fat32:EFI:boot, esp;",
            f"2:{part_start}B:{part_end}B:{part_end - part_start}B:ntfs:OS:msftdata;",
            f"3:{part_end + 1048576}B:{part_end + 1074790400}B:1073741824B:ntfs:Recovery:hidden, diag;",
        ]
    )
    executed = []

    def fake_run(cmd, **kwargs):
        executed.append(cmd)
        if cmd[:2] == ["qemu-img", "info"]:
            return 0, json.dumps({"virtual-size": orig_vsize}), ""
        if cmd[0] == "parted" and "print" in cmd:
            return 0, parted_win, ""
        if cmd[0] == "blkid":
            return 0, "ntfs\n", ""
        if cmd[0] == "ntfsresize" and "--info" in cmd:
            return 0, f"You might resize at {120 * GIB} bytes", ""
        return 0, "", ""

    with patch("app.worker.conversion.disk_shrink.check_shrink_runtime_available", return_value=(True, "ok")), \
         patch("app.worker.conversion.disk_shrink._find_free_nbd_device", return_value="/dev/nbd0"), \
         patch("app.worker.conversion.disk_shrink._wait_for_partition_node", return_value="/dev/nbd0p2"), \
         patch("app.worker.conversion.disk_shrink.os.path.exists", return_value=True), \
         patch("app.worker.conversion.disk_shrink.shutil.which", return_value="/usr/bin/mock"), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run):
        res = shrink_qcow2_image_offline(qcow2_path="/tmp/fake.qcow2", target_gib=170)

    assert res.shrunk is True
    assert res.skipped is False
    assert res.filesystem_type == "ntfs"
    assert res.dropped_trailing_partitions == [3]
    assert 170 * GIB <= res.final_virtual_bytes <= 171 * GIB
    # Verify sgdisk -e and qemu-img resize --shrink were invoked
    assert any(c[:3] == ["qemu-img", "resize", "--shrink"] for c in executed)
    assert any(c[:2] == ["sgdisk", "-e"] for c in executed)


def test_orchestrator_target_vm_disk_size_never_undersizes_when_shrink_skipped():
    """Option A: If offline shrink was skipped (image virtualSize stays 1863 GiB),
    PVC size MUST fall back to >= 1863 GiB instead of capping at target_gib (169 GiB)
    or max_vm_volume_gib (500 GiB), so Harvester/Longhorn does not leave PVC Unbound.
    """
    disk = SimpleNamespace(
        id="dsk-win-2tb",
        device="C:",
        size_bytes=1863 * GIB,
        used_bytes=130 * GIB,
    )
    # Shrink skipped -> actual QCOW2 virtual size is still 1863 GiB
    sz = _compute_target_vm_disk_size_gib(
        disk,
        {"auto_shrink_enabled": True},
        actual_virtual_size_bytes=1863 * GIB,
    )
    assert sz == 1863

    # Also verify disk=None path never undersizes below actual virtual size
    sz_no_disk = _compute_target_vm_disk_size_gib(
        None,
        None,
        actual_virtual_size_bytes=1863 * GIB,
    )
    assert sz_no_disk == 1863


def test_check_shrink_runtime_auto_loads_nbd_module():
    glob_calls = {"n": 0}

    def fake_glob(pattern):
        glob_calls["n"] += 1
        return [] if glob_calls["n"] == 1 else ["/dev/nbd0", "/dev/nbd1"]

    executed = []

    def fake_run(cmd, **kwargs):
        executed.append(cmd)
        return 0, "", ""

    with patch("app.worker.conversion.disk_shrink.shutil.which", return_value="/usr/sbin/mock"), \
         patch("app.worker.conversion.disk_shrink.glob.glob", side_effect=fake_glob), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run), \
         patch("app.worker.conversion.disk_shrink.time.sleep"):
        ok, msg = check_shrink_runtime_available()

    assert ok is True
    assert "2 nbd" in msg
    assert ["modprobe", "nbd", "max_part=16"] in executed


def test_offline_shrink_ntfs_dirty_flag_and_kpartx_fallback():
    orig_vsize = 1800 * GIB
    part_start = 290 * 1024 * 1024
    part_end = 1798 * GIB
    parted_win = "\n".join(
        [
            "BYT;",
            f"/dev/nbd0:{orig_vsize}B:unknown:512:512:gpt:Linux NBD:;",
            "1:1048576B:273678335B:272629760B:fat32:EFI:boot, esp;",
            f"2:{part_start}B:{part_end}B:{part_end - part_start}B:ntfs:OS:msftdata;",
        ]
    )
    executed = []
    ntfs_info_attempts = {"n": 0}

    def fake_run(cmd, **kwargs):
        executed.append(cmd)
        if cmd[:2] == ["qemu-img", "info"]:
            return 0, json.dumps({"virtual-size": orig_vsize}), ""
        if cmd[0] == "parted" and "print" in cmd:
            return 0, parted_win, ""
        if cmd[0] == "blkid":
            return 0, "ntfs\n", ""
        if cmd[0] == "ntfsresize" and "--info" in cmd:
            ntfs_info_attempts["n"] += 1
            if ntfs_info_attempts["n"] == 1:
                return 1, "", "Volume is scheduled for check."
            return 0, f"You might resize at {120 * GIB} bytes", ""
        return 0, "", ""

    def fake_exists(path):
        # /dev/nbd0p2 does not appear (simulating max_part=0), but /dev/mapper/nbd0p2 does after kpartx -av
        return path == "/dev/mapper/nbd0p2"

    with patch("app.worker.conversion.disk_shrink.check_shrink_runtime_available", return_value=(True, "ok")), \
         patch("app.worker.conversion.disk_shrink._find_free_nbd_device", return_value="/dev/nbd0"), \
         patch("app.worker.conversion.disk_shrink._wait_for_partition_node", return_value=None), \
         patch("app.worker.conversion.disk_shrink.os.path.exists", side_effect=fake_exists), \
         patch("app.worker.conversion.disk_shrink.shutil.which", return_value="/usr/bin/mock"), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run), \
         patch("app.worker.conversion.disk_shrink.time.sleep"):
        res = shrink_qcow2_image_offline(qcow2_path="/tmp/fake.qcow2", target_gib=182)

    assert res.shrunk is True
    assert res.target_partition == "/dev/mapper/nbd0p2"
    assert ["kpartx", "-av", "/dev/nbd0"] in executed
    assert ["kpartx", "-d", "/dev/nbd0"] in executed
    assert ["ntfsfix", "-b", "-d", "/dev/mapper/nbd0p2"] in executed
    # Verify actual ntfsresize shrink used double --force after ntfsfix retry
    assert any(
        c[0] == "ntfsresize" and c.count("--force") == 2 and "--size" in c
        for c in executed
    )


def test_tier2_rebuild_windows_ntfs_2tb_to_169gib_with_wimlib():
    """When Tier 1 in-place shrink fails (e.g. unmovable NTFS metadata near 1.8TB),
    Tier 2 rebuilds a fresh 169 GiB QCOW2, sector-copies EFI/MSR boot partitions,
    and migrates Windows NTFS data via wimlib-imagex.
    """
    orig_vsize = 1863 * GIB
    part_start = 290 * 1024 * 1024
    part_end = 1860 * GIB
    parted_win = "\n".join(
        [
            "BYT;",
            f"/dev/nbd0:{orig_vsize}B:unknown:512:512:gpt:Linux NBD:;",
            "1:1048576B:273678335B:272629760B:fat32:EFI:boot, esp;",
            "2:273678336B:290455551B:16777216B::MSR:msftres;",
            f"3:{part_start}B:{part_end}B:{part_end - part_start}B:ntfs:OS:msftdata;",
        ]
    )
    executed = []

    def fake_run(cmd, **kwargs):
        executed.append(cmd)
        if cmd[:2] == ["qemu-img", "info"]:
            return 0, json.dumps({"virtual-size": orig_vsize}), ""
        if cmd[0] == "parted" and "print" in cmd:
            return 0, parted_win, ""
        if cmd[0] == "blkid" and "TYPE" in cmd:
            return 0, "ntfs\n", ""
        if cmd[0] == "blkid" and "LABEL" in cmd:
            return 0, "WindowsOS\n", ""
        if cmd[0] == "blkid" and "UUID" in cmd:
            return 0, "ABCD-1234\n", ""
        if cmd[:2] == ["sgdisk", "-p"]:
            return 0, "Disk identifier (GUID): 11111111-2222-3333-4444-555555555555\n", ""
        if cmd[:2] == ["sgdisk", "-i"]:
            return 0, "Partition GUID code: EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\nPartition unique GUID: AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE\n", ""
        if cmd[0] == "ntfsresize" and "--info" in cmd:
            # Simulate unmovable NTFS metadata stuck at 1860 GiB -> forces Tier 1 skip -> Tier 2 rebuild!
            return 0, f"You might resize at {1859 * GIB} bytes", ""
        return 0, "", ""

    with patch("app.worker.conversion.disk_shrink.check_shrink_runtime_available", return_value=(True, "ok")), \
         patch("app.worker.conversion.disk_shrink._find_free_nbd_devices", side_effect=[["/dev/nbd0"], ["/dev/nbd0", "/dev/nbd1"]]), \
         patch("app.worker.conversion.disk_shrink._wait_for_partition_node", side_effect=lambda dev, n, timeout_s=4.0: f"{dev}p{n}"), \
         patch("app.worker.conversion.disk_shrink._preclean_ntfs_staging_partition", return_value=[]), \
         patch("app.worker.conversion.disk_shrink.os.path.exists", return_value=True), \
         patch("app.worker.conversion.disk_shrink.os.replace") as mock_replace, \
         patch("app.worker.conversion.disk_shrink.shutil.which", return_value="/usr/bin/mock"), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run), \
         patch("app.worker.conversion.disk_shrink.time.sleep"):
        res = shrink_qcow2_image_offline(qcow2_path="/tmp/win2tb.qcow2", target_gib=169)

    assert res.shrunk is True
    assert res.method == "tier2_rebuild"
    assert res.final_virtual_bytes == 169 * GIB
    assert res.filesystem_type == "ntfs"
    assert mock_replace.called
    assert any(c[:3] == ["qemu-img", "create", "-f"] and str(169 * GIB) in c for c in executed)
    assert any(c[:2] == ["wimlib-imagex", "capture"] for c in executed)
    assert any(c[:2] == ["wimlib-imagex", "apply"] for c in executed)
    assert any(c[0] == "dd" for c in executed)


def test_tier2_rebuild_linux_xfs_2tb_to_169gib():
    """XFS cannot be shrunk in-place (Tier 1), so Tier 2 automatically rebuilds a 169 GiB QCOW2 with mkfs.xfs + rsync."""
    orig_vsize = 1863 * GIB
    parted_xfs = "\n".join(
        [
            "BYT;",
            f"/dev/nbd0:{orig_vsize}B:unknown:512:512:gpt:Linux NBD:;",
            "1:1048576B:537919487B:536870912B:fat32:EFI:boot, esp;",
            f"2:537919488B:{orig_vsize - 1048576}B:{orig_vsize - 538968064}B:xfs:root:;",
        ]
    )
    executed = []

    def fake_run(cmd, **kwargs):
        executed.append(cmd)
        if cmd[:2] == ["qemu-img", "info"]:
            return 0, json.dumps({"virtual-size": orig_vsize}), ""
        if cmd[0] == "parted" and "print" in cmd:
            return 0, parted_xfs, ""
        if cmd[0] == "blkid" and "TYPE" in cmd:
            return 0, "xfs\n", ""
        if cmd[0] == "blkid" and "UUID" in cmd:
            return 0, "12345678-1234-1234-1234-1234567890ab\n", ""
        return 0, "", ""

    with patch("app.worker.conversion.disk_shrink.check_shrink_runtime_available", return_value=(True, "ok")), \
         patch("app.worker.conversion.disk_shrink._find_free_nbd_devices", side_effect=[["/dev/nbd0"], ["/dev/nbd0", "/dev/nbd1"]]), \
         patch("app.worker.conversion.disk_shrink._wait_for_partition_node", side_effect=lambda dev, n, timeout_s=4.0: f"{dev}p{n}"), \
         patch("app.worker.conversion.disk_shrink.os.path.exists", return_value=True), \
         patch("app.worker.conversion.disk_shrink.os.replace") as mock_replace, \
         patch("app.worker.conversion.disk_shrink.shutil.which", return_value="/usr/bin/mock"), \
         patch("app.worker.conversion.disk_shrink._run_cmd", side_effect=fake_run), \
         patch("app.worker.conversion.disk_shrink.time.sleep"):
        res = shrink_qcow2_image_offline(qcow2_path="/tmp/xfs2tb.qcow2", target_gib=169)

    assert res.shrunk is True
    assert res.method == "tier2_rebuild"
    assert res.final_virtual_bytes == 169 * GIB
    assert res.filesystem_type == "xfs"
    assert mock_replace.called
    assert any(c[0] == "mkfs.xfs" and "-m" in c for c in executed)
    assert any(c[0] == "rsync" for c in executed)


def test_shrink_runtime_diagnostics_structure():
    diag = get_shrink_runtime_diagnostics()
    assert "tier1_inplace_ready" in diag
    assert "tier2_windows_rebuild_ready" in diag
    assert "tier2_linux_rebuild_ready" in diag
    assert "tools" in diag and "wimlib-imagex" in diag["tools"]
