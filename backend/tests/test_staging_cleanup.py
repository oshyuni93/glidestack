from pathlib import Path

from app.services.worker_lease import (
    cleanup_job_staging_directory,
    cleanup_orphan_staging_directories,
    get_staging_directory_used_bytes,
)


def test_cleanup_job_staging_directory_removes_both_job_and_quarantine(tmp_path):
    staging = tmp_path / "staging"
    job_dir = staging / "job-abc123"
    q_dir = staging / "quarantine" / "job-abc123"
    other_dir = staging / "job-keep99"
    job_dir.mkdir(parents=True)
    q_dir.mkdir(parents=True)
    other_dir.mkdir(parents=True)

    (job_dir / "disk0.vhdx").write_bytes(b"A" * 1024)
    (q_dir / "corrupt.qcow2").write_bytes(b"B" * 2048)
    (other_dir / "disk0.raw").write_bytes(b"C" * 512)

    freed = cleanup_job_staging_directory("job-abc123", root_path=str(staging))
    assert freed == 3072
    assert not job_dir.exists()
    assert not q_dir.exists()
    assert other_dir.exists()
    assert get_staging_directory_used_bytes(str(staging)) == 512


def test_cleanup_orphan_staging_directories_preserves_active_and_reclaims_orphans(tmp_path):
    staging = tmp_path / "staging"
    active_job = staging / "job-active1"
    orphan_job = staging / "job-orphan1"
    orphan_img = staging / "img-orphan2"
    active_q = staging / "quarantine" / "job-active1"
    orphan_q = staging / "quarantine" / "job-deleted9"
    uploads = staging / "uploads"
    keep_upload = uploads / "active.ova"
    orphan_upload = uploads / "abandoned.vhdx"
    custom_dir = staging / "custom-data"

    for d in (active_job, orphan_job, orphan_img, active_q, orphan_q, uploads, custom_dir):
        d.mkdir(parents=True, exist_ok=True)

    (active_job / "live.raw").write_bytes(b"1" * 1000)
    (orphan_job / "stale.vhdx").write_bytes(b"2" * 4096)
    (orphan_img / "old.qcow2").write_bytes(b"3" * 2048)
    (active_q / "retry.tmp").write_bytes(b"4" * 500)
    (orphan_q / "corrupt.vhdx").write_bytes(b"5" * 8192)
    keep_upload.write_bytes(b"6" * 300)
    orphan_upload.write_bytes(b"7" * 1024)
    (custom_dir / "keep.txt").write_bytes(b"8" * 100)

    res = cleanup_orphan_staging_directories(
        protected_job_ids={"job-active1"},
        protected_upload_paths={str(keep_upload)},
        root_path=str(staging),
    )

    assert res["freed_bytes"] == 4096 + 2048 + 8192 + 1024
    cleaned_paths = {item["path"] for item in res["cleaned_orphans"]}
    assert cleaned_paths == {
        "job-orphan1",
        "img-orphan2",
        "quarantine/job-deleted9",
        "uploads/abandoned.vhdx",
    }
    assert active_job.exists()
    assert active_q.exists()
    assert keep_upload.exists()
    assert custom_dir.exists()
    assert not orphan_job.exists()
    assert not orphan_img.exists()
    assert not orphan_q.exists()
    assert not orphan_upload.exists()
    assert get_staging_directory_used_bytes(str(staging)) == 1000 + 500 + 300 + 100
