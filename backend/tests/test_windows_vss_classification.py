"""Unit tests for Windows VSS partition classification, System Reserved separation (VSS-001~008)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.worker.adapters.windows.vss import (
    classify_vss_return_value,
    create_windows_vss_snapshot,
    delete_windows_vss_snapshot,
)

HEALTHY_WRITERS_OUT = """Writer name: 'System Writer'
   Writer Id: {e8132975-6f93-4464-a53e-1050253ae220}
   State: [1] Stable
   Last error: No error
"""


def test_dedicated_system_reserved_partition_bypasses_vss_and_uses_system_partition_copy():
    """VSS-001 / VSS-002: 47.03MB System Reserved (SystemVolume=True, BootVolume=False)
    is classified as SYSTEM_PARTITION_COPY instead of failing with ReturnValue=6.
    """
    syspart_json = json.dumps(
        {
            "strategy": "SYSTEM_PARTITION_COPY",
            "shadow_id": "",
            "device_object": "",
            "volume_name": "Z:\\",
            "volume_guid": "\\\\?\\Volume{32e0d9e7-0000-0000-007e-000000000000}\\",
            "volume_label": "System Reserved",
            "filesystem": "NTFS",
            "size_mb": 47.03,
            "free_mb": 12.4,
            "system_volume": True,
            "boot_volume": False,
            "return_value": 0,
        }
    )

    def fake_ps(session, script):
        if "vssadmin list writers" in script:
            return 0, HEALTHY_WRITERS_OUT, ""
        assert "SystemVolume" in script and "BootVolume" in script
        return 0, syspart_json, ""

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.windows.vss.get_active_script", side_effect=lambda k, d: d), \
             patch("app.worker.adapters.windows.vss.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.vss.run_powershell", side_effect=fake_ps):
            res = create_windows_vss_snapshot(
                "src-win-1",
                "dsk-sys-0",
                {
                    "connection_info": {"ip": "10.0.0.10"},
                    "disk_metadata": {"drive_letters": ["Z:"]},
                },
            )
    finally:
        settings.execution_mode = prev_mode

    assert res["mechanism"] == "SYSTEM_PARTITION_COPY"
    assert res["vss_state"] == "SYSTEM_PARTITION_BYPASS_VSS"
    assert "32e0d9e7-0000-0000-007e-000000000000" in res["snapshot_ref"]
    assert "ReturnValue=6" in res["consistency_evidence"]

    # Deleting a SYSTEM_PARTITION_COPY ref is a safe no-op
    del_res = delete_windows_vss_snapshot(
        res["snapshot_ref"],
        {"mechanism": "SYSTEM_PARTITION_COPY", "replication_verified": False},
    )
    assert del_res["status"] == "RELEASED"


def test_vss_return_value_6_surfaces_volume_guid_and_reason_without_retry():
    """VSS-005 / VSS-008: ReturnValue=6 is non-retryable and includes Volume GUID + human-readable reason."""
    calls = {"create": 0}

    def fake_ps(session, script):
        if "vssadmin list writers" in script:
            return 0, HEALTHY_WRITERS_OUT, ""
        calls["create"] += 1
        return (
            1,
            "",
            "Win32_ShadowCopy.Create failed with ReturnValue=6 "
            "[Volume=C:\\, VolumeGUID=\\\\?\\Volume{32e0d9e7-0000-0000-007e-000000000000}\\, SizeMB=47.03, FreeMB=12.4]",
        )

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.windows.vss.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.vss.run_powershell", side_effect=fake_ps):
            with pytest.raises(RuntimeError) as exc_info:
                create_windows_vss_snapshot(
                    "src-win-1",
                    "dsk-win-0",
                    {"connection_info": {"ip": "10.0.0.10"}, "disk_metadata": {"drive_letters": ["C:"]}},
                )
    finally:
        settings.execution_mode = prev_mode

    assert calls["create"] == 1  # ReturnValue=6 is non-retryable
    msg = str(exc_info.value)
    assert "UNSUPPORTED_OR_INSUFFICIENT_STORAGE" in msg
    assert "32e0d9e7-0000-0000-007e-000000000000" in msg


def test_vss_return_value_9_retries_and_succeeds():
    """VSS-008: ReturnValue=9 (another shadow copy in progress) retries automatically and succeeds."""
    calls = {"create": 0}

    def fake_ps(session, script):
        if "vssadmin list writers" in script:
            return 0, HEALTHY_WRITERS_OUT, ""
        calls["create"] += 1
        if calls["create"] == 1:
            return 1, "", "Win32_ShadowCopy.Create failed with ReturnValue=9 [Volume=C:\\]"
        return 0, json.dumps(
            {
                "strategy": "VSS_SNAPSHOT",
                "shadow_id": "{SHADOW-1234}",
                "device_object": "\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy1",
                "volume_name": "C:\\",
                "volume_guid": "\\\\?\\Volume{aaaa}\\",
            }
        ), ""

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.windows.vss.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.vss.run_powershell", side_effect=fake_ps), \
             patch("app.worker.adapters.windows.vss.time.sleep"):
            res = create_windows_vss_snapshot(
                "src-win-1",
                "dsk-win-0",
                {"connection_info": {"ip": "10.0.0.10"}, "disk_metadata": {"drive_letters": ["C:"]}},
            )
    finally:
        settings.execution_mode = prev_mode

    assert calls["create"] == 2
    assert res["mechanism"] == "VSS"
    assert res["shadow_id"] == "{SHADOW-1234}"
    assert classify_vss_return_value(9)["retryable"] is True
    assert classify_vss_return_value(6)["retryable"] is False


def test_vss_prioritizes_c_over_stale_or_temp_z_drive_letter():
    """When disk_metadata.drive_letters contains ['Z:', 'C:'] (e.g. Z: from prior System Reserved mount),
    vss.py must prioritize C:\\ ahead of Z:\\ instead of calling VSS on Z:\\.
    """
    captured_scripts = []

    def fake_ps(session, script):
        if "vssadmin list writers" in script:
            return 0, HEALTHY_WRITERS_OUT, ""
        captured_scripts.append(script)
        return 0, json.dumps(
            {
                "strategy": "VSS_SNAPSHOT",
                "shadow_id": "{SHADOW-C}",
                "device_object": "\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy2",
                "volume_name": "C:\\",
                "volume_guid": "\\\\?\\Volume{cccc}\\",
            }
        ), ""

    prev_mode = settings.execution_mode
    settings.execution_mode = "production"
    try:
        with patch("app.worker.adapters.windows.vss.get_active_script", side_effect=lambda k, d: d), \
             patch("app.worker.adapters.windows.vss.open_winrm_session", return_value=object()), \
             patch("app.worker.adapters.windows.vss.run_powershell", side_effect=fake_ps):
            res = create_windows_vss_snapshot(
                "src-win-1",
                "dsk-win-0",
                {
                    "connection_info": {"ip": "10.0.0.10"},
                    "disk_metadata": {"drive_letters": ["Z:", "C:"]},
                },
            )
    finally:
        settings.execution_mode = prev_mode

    assert res["mechanism"] == "VSS"
    assert captured_scripts and "C:\\,Z:\\" in captured_scripts[0]

