"""Regression tests for Windows P2V Replication Engine (REP-001 through REP-007)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from app.worker.adapters.windows.replication import (
    evaluate_multi_metric_stall,
    filter_vss_events_for_job,
    normalize_disk2vhd_arguments,
    select_temp_storage_drive,
)


def test_rep001_argument_normalization_deduplicates_z_and_normalizes_paths():
    """REP-001: Duplicate Z: Z: C: and mixed-case drive paths are normalized cleanly."""
    args = normalize_disk2vhd_arguments(
        ["-c", "z:\\", "Z:", "c:\\", "-C", "C:"],
        r"D:\P2VTemp\000001.partial.vhdx",
    )
    assert args == ["-c", "Z:", "C:", r"D:\P2VTemp\000001.partial.vhdx"]

    with pytest.raises(ValueError):
        normalize_disk2vhd_arguments(["C:"], r"D:\P2VTemp\not_a_vhdx.raw")


def test_rep002_multi_metric_stall_does_not_false_positive_when_io_advances():
    """REP-002: File length unchanged (e.g. NTFS metadata / VHDX footer write),
    but ReadTransferCount / WriteOperationCount / CPU advances -> NOT stalled.
    """
    prev = {
        "file_length": 217123389952,
        "last_write_ticks": 1000,
        "read_bytes": 500_000_000,
        "write_bytes": 217_000_000_000,
        "read_ops": 10000,
        "write_ops": 50000,
        "cpu_ms": 120000.0,
    }
    curr_io_active = dict(prev, read_bytes=505_000_000, read_ops=10200)
    res = evaluate_multi_metric_stall(
        prev,
        curr_io_active,
        no_progress_sec=885,
        poll_interval_sec=15,
        stall_warning_sec=900,
        stall_timeout_sec=3600,
    )
    assert res["progressed"] is True
    assert res["no_progress_sec"] == 0
    assert res["stalled"] is False


def test_rep002_true_stall_triggers_warning_at_900s_and_timeout_at_3600s():
    """REP-002 / REP-003: Zero progress across ALL 7 metrics triggers warning at 900s and stall at 3600s."""
    snap = {
        "file_length": 217123389952,
        "last_write_ticks": 1000,
        "read_bytes": 500_000_000,
        "write_bytes": 217_000_000_000,
        "read_ops": 10000,
        "write_ops": 50000,
        "cpu_ms": 120000.0,
    }
    r_warn = evaluate_multi_metric_stall(
        snap, snap, no_progress_sec=885, poll_interval_sec=15, stall_warning_sec=900, stall_timeout_sec=3600
    )
    assert r_warn["warning"] is True
    assert r_warn["stalled"] is False

    r_stall = evaluate_multi_metric_stall(
        snap, snap, no_progress_sec=3585, poll_interval_sec=15, stall_warning_sec=900, stall_timeout_sec=3600
    )
    assert r_stall["stalled"] is True
    assert r_stall["reason"] == "stall_timeout"

    # Hard wall-clock cap prevents infinite CPU-only spin
    r_cap = evaluate_multi_metric_stall(
        snap, dict(snap, cpu_ms=999999.0), no_progress_sec=0, total_elapsed_sec=28800, max_job_timeout_sec=28800
    )
    assert r_cap["stalled"] is True
    assert r_cap["reason"] == "max_job_timeout_exceeded"


def test_rep004_temp_storage_prefers_different_physical_disk_non_source_drive():
    """REP-004: Capturing C: (Disk 0, 1490.8GB free) selects D: (Disk 1, 1812.5GB free) instead of C:."""
    drives = [
        {"letter": "C:", "disk_number": 0, "free_bytes": int(1490.8 * 1024 ** 3), "drive_type": 3, "drive_format": "NTFS"},
        {"letter": "D:", "disk_number": 1, "free_bytes": int(1812.5 * 1024 ** 3), "drive_type": 3, "drive_format": "NTFS"},
        {"letter": "Z:", "disk_number": 0, "free_bytes": 12 * 1024 ** 2, "drive_type": 3, "drive_format": "NTFS"},
    ]
    chosen_for_c = select_temp_storage_drive(
        drives, capture_drive_letters=["C:"], source_disk_number=0, needed_bytes=250 * 1024 ** 3, default_drive="C:"
    )
    assert chosen_for_c == "D:"

    # Capturing D: (Disk 1) selects C: (Disk 0)
    chosen_for_d = select_temp_storage_drive(
        drives, capture_drive_letters=["D:"], source_disk_number=1, needed_bytes=250 * 1024 ** 3, default_drive="C:"
    )
    assert chosen_for_d == "C:"


def test_rep005_vss_event_correlation_filters_historical_events():
    """REP-005: Historical VSS events before job start must be excluded; current job events keep EventID & HRESULT."""
    job_start = datetime(2026, 12, 23, 8, 0, 0, tzinfo=timezone.utc)
    events = [
        {
            "timestamp_utc": (job_start - timedelta(hours=5)).isoformat(),
            "event_id": 8193,
            "provider": "VSS",
            "message": "Old error hr = 0x80070006",
        },
        {
            "timestamp_utc": (job_start + timedelta(minutes=3)).isoformat(),
            "event_id": 12289,
            "provider": "VSS",
            "message": "Current job DoSnapshotSet hr = 0x80042306",
        },
    ]
    filtered = filter_vss_events_for_job(events, job_start)
    assert len(filtered) == 1
    assert filtered[0]["event_id"] == 12289
    assert filtered[0]["hresult"] == "0x80042306"
