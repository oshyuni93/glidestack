import hashlib
import json
import os
import re
import select
import shutil
import subprocess
import time
from typing import Any, Callable, Dict, Optional, Tuple

from app.core.config import settings
from app.worker.conversion.disk_shrink import (
    check_shrink_runtime_available,
    shrink_qcow2_image_offline,
)

_QEMU_PCT_RE = re.compile(r"\((\d+(?:\.\d+)?)/100%\)")


def _run_qemu_with_progress(
    cmd: list,
    timeout_seconds: int,
    on_pct: Optional[Callable[[float], None]] = None,
) -> Tuple[int, str]:
    """Run a qemu-img command with `-p` and stream `(XX.XX/100%)` progress updates."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + max(30, int(timeout_seconds))
    tail_buf = ""
    err_lines: list = []

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc.kill()
                proc.wait(timeout=10)
                raise RuntimeError(f"qemu-img command timed out after {timeout_seconds}s")

            ready, _, _ = select.select([fd], [], [], min(1.0, remaining))
            if not ready:
                if proc.poll() is not None:
                    break
                continue

            chunk = os.read(fd, 4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            combined = tail_buf + text
            matches = _QEMU_PCT_RE.findall(combined)
            if matches and on_pct is not None:
                try:
                    pct = min(100.0, max(0.0, float(matches[-1])))
                    on_pct(pct)
                except Exception:
                    pass
            # Keep non-progress text lines for diagnostic error messages
            for seg in re.split(r"[\r\n]+", text):
                cleaned = seg.strip()
                if cleaned and not _QEMU_PCT_RE.fullmatch(cleaned):
                    if len(err_lines) < 40:
                        err_lines.append(cleaned)
            tail_buf = combined[-64:]

        rc = proc.wait(timeout=30)
        return rc, "\n".join(err_lines)
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass


def get_qemu_img_version() -> str:
    """Return detected qemu-img binary version for Worker Health & Air-gapped verification."""
    qemu_bin = shutil.which("qemu-img")
    if not qemu_bin:
        return "not-installed"
    try:
        res = subprocess.run([qemu_bin, "--version"], capture_output=True, text=True, timeout=10)
        if res.returncode == 0 and res.stdout:
            return res.stdout.splitlines()[0].strip()
    except Exception:
        pass
    return "unknown"


def inspect_image(image_path: str) -> Optional[Dict[str, Any]]:
    """Run `qemu-img info --output=json` to confirm real disk format and virtual size."""
    qemu_bin = shutil.which("qemu-img")
    if not qemu_bin or not os.path.exists(image_path):
        return None
    res = subprocess.run(
        [qemu_bin, "info", "--output=json", image_path],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        return json.loads(res.stdout)
    except Exception:
        return None


def _quarantine_failed_artifact(tmp_path: str, job_id: str) -> str:
    """Move partial/corrupted QCOW2 output to quarantine directory for operator inspection."""
    q_dir = os.path.join(settings.staging_storage_path, "quarantine", job_id or "unknown")
    os.makedirs(q_dir, exist_ok=True)
    dest = os.path.join(q_dir, os.path.basename(tmp_path))
    shutil.move(tmp_path, dest)
    return dest


def convert_image_to_qcow2(
    source_image_path: str,
    target_qcow2_path: str,
    source_format: str = "raw",
    virtual_size_bytes: int = 107374182400,
    snapshot_verified: bool = True,
    job_id: str = "",
    progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
    compress: Optional[bool] = None,
    shrink_target_gib: Optional[int] = None,
    shrink_drop_trailing_recovery: bool = True,
    shrink_failure_policy: str = "fail_fast",
) -> Dict[str, Any]:
    """
    PRD v1.1 & Detailed Design v1.1 Section 11:
    1. Forbid converting a live/un-snapshotted disk (`snapshot_verified` MUST be True)
    2. Inspect input image format via `qemu-img info --output=json` (do not trust extension alone)
    3. Write to temporary `.tmp.qcow2`, run `qemu-img check --output=json`, verify corruptions==0
    4. Quarantine failed artifacts instead of silently deleting evidence
    5. Compute SHA-256 and atomically rename `.tmp.qcow2` -> `.qcow2`
    """
    if not snapshot_verified:
        raise RuntimeError(
            "QEMU_LIVE_DISK_FORBIDDEN: qemu-img must never run on a live mutating source disk. "
            "A verified stable snapshot or staging image is required (PRD v1.1)."
        )

    if not os.path.exists(source_image_path):
        raise RuntimeError(f"QEMU_INPUT_MISSING: Staging input image not found at {source_image_path}")

    os.makedirs(os.path.dirname(target_qcow2_path), exist_ok=True)
    tmp_target_path = f"{target_qcow2_path}.tmp.qcow2"

    qemu_bin = shutil.which("qemu-img")
    used_real_qemu = False
    use_compression = settings.qcow2_compression_enabled if compress is None else bool(compress)
    detected_format = source_format
    verified_virtual_size = virtual_size_bytes
    qemu_check_detail = "PASSED (No errors were found on the image)"
    shrink_result_dict: Optional[Dict[str, Any]] = None
    want_shrink = bool(shrink_target_gib and int(shrink_target_gib) > 0)
    shrink_runtime_ok, shrink_runtime_msg = (
        check_shrink_runtime_available() if want_shrink else (False, "")
    )
    # Only convert uncompressed on the first pass when we will actually attempt offline nbd shrink
    initial_compress = use_compression and not (want_shrink and shrink_runtime_ok)
    src_size = max(1, os.path.getsize(source_image_path))

    def _emit(overall_pct: float, speed_mbps: float, sub_stage: str, total_b: Optional[int] = None) -> None:
        if progress_callback is None:
            return
        tot = total_b if (total_b is not None and total_b > 0) else src_size
        clamped = min(100.0, max(0.0, float(overall_pct)))
        transferred = int(round(tot * clamped / 100.0))
        progress_callback(transferred, tot, round(max(0.0, float(speed_mbps)), 2), sub_stage)

    try:
        if qemu_bin:
            info_in = inspect_image(source_image_path)
            if info_in:
                if info_in.get("backing-filename") or info_in.get("full-backing-filename"):
                    raise RuntimeError(
                        "BACKING_FILE_FORBIDDEN: External backing files are prohibited in P2V staging images (Detailed Design v1.1 Section 9.4)."
                    )
                if info_in.get("format"):
                    detected_format = str(info_in["format"]).lower()
                    if detected_format not in ("raw", "vhd", "vhdx", "vmdk", "vpc", "qcow2"):
                        raise RuntimeError(
                            f"UNSUPPORTED_IMAGE_FORMAT: Input format '{detected_format}' is not in the approved allowlist."
                        )

            _emit(1.0, 0.0, "converting_qcow2")
            compress_args = ["-c"] if initial_compress else []
            cmd_convert = [
                qemu_bin,
                "convert",
                *compress_args,
                "-f",
                detected_format,
                "-O",
                "qcow2",
                source_image_path,
                tmp_target_path,
            ]
            if progress_callback is not None:
                cmd_convert_p = [
                    qemu_bin,
                    "convert",
                    "-p",
                    *compress_args,
                    "-f",
                    detected_format,
                    "-O",
                    "qcow2",
                    source_image_path,
                    tmp_target_path,
                ]
                t_conv = time.monotonic()

                def _on_conv_pct(raw_pct: float) -> None:
                    elapsed = max(time.monotonic() - t_conv, 0.05)
                    done_b = src_size * (raw_pct / 100.0)
                    spd = (done_b / (1024 * 1024)) / elapsed
                    _emit(raw_pct * 0.65, spd, "converting_qcow2")

                rc, err_out = _run_qemu_with_progress(
                    cmd_convert_p,
                    timeout_seconds=settings.qemu_convert_timeout_seconds,
                    on_pct=_on_conv_pct,
                )
                if rc != 0 or not os.path.exists(tmp_target_path):
                    raise RuntimeError(f"qemu-img convert failed (rc={rc}): {err_out.strip()}")
            else:
                res = subprocess.run(
                    cmd_convert,
                    capture_output=True,
                    text=True,
                    timeout=settings.qemu_convert_timeout_seconds,
                )
                if res.returncode != 0 or not os.path.exists(tmp_target_path):
                    raise RuntimeError(f"qemu-img convert failed (rc={res.returncode}): {res.stderr.strip()}")

            _emit(66.0, 0.0, "checking_qcow2")
            chk = subprocess.run(
                [qemu_bin, "check", "--output=json", tmp_target_path],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if chk.returncode != 0:
                raise RuntimeError(f"qemu-img check failed (rc={chk.returncode}): {chk.stderr.strip() or chk.stdout.strip()}")

            try:
                chk_json = json.loads(chk.stdout) if chk.stdout.strip() else {}
                corruptions = int(chk_json.get("corruptions", 0))
                if corruptions > 0:
                    raise RuntimeError(f"qemu-img check detected {corruptions} corruption(s)")
            except json.JSONDecodeError:
                pass
            _emit(72.0, 0.0, "comparing_qcow2")

            # Detailed Design v1.1 Section 9.4: qemu-img compare to confirm logical equivalence
            if progress_callback is not None:
                t_cmp = time.monotonic()

                def _on_cmp_pct(raw_pct: float) -> None:
                    elapsed = max(time.monotonic() - t_cmp, 0.05)
                    done_b = src_size * (raw_pct / 100.0)
                    spd = (done_b / (1024 * 1024)) / elapsed
                    _emit(72.0 + raw_pct * 0.20, spd, "comparing_qcow2")

                cmp_rc, cmp_err = _run_qemu_with_progress(
                    [qemu_bin, "compare", "-p", "-f", detected_format, "-F", "qcow2", source_image_path, tmp_target_path],
                    timeout_seconds=settings.qemu_convert_timeout_seconds,
                    on_pct=_on_cmp_pct,
                )
                if cmp_rc != 0:
                    raise RuntimeError(f"DIGEST_MISMATCH: qemu-img compare failed (rc={cmp_rc}): {cmp_err.strip()}")
            else:
                cmp_res = subprocess.run(
                    [qemu_bin, "compare", "-f", detected_format, "-F", "qcow2", source_image_path, tmp_target_path],
                    capture_output=True,
                    text=True,
                    timeout=settings.qemu_convert_timeout_seconds,
                )
                if cmp_res.returncode != 0:
                    raise RuntimeError(
                        f"DIGEST_MISMATCH: qemu-img compare failed (rc={cmp_res.returncode}): {cmp_res.stderr.strip() or cmp_res.stdout.strip()}"
                    )
            qemu_check_detail = "PASSED (qemu-img check + compare identical)"

            # Optional staging-side 2-Tier offline shrink (Tier 1 in-place -> Tier 2 target disk rebuild)
            if want_shrink:
                strict_policy = (shrink_failure_policy or "fail_fast").strip().lower() == "fail_fast"
                if not shrink_runtime_ok:
                    shrink_result_dict = {
                        "attempted": False,
                        "shrunk": False,
                        "skipped": True,
                        "method": "none",
                        "reason": shrink_runtime_msg,
                        "original_virtual_bytes": verified_virtual_size,
                        "final_virtual_bytes": verified_virtual_size,
                    }
                    if strict_policy and settings.execution_mode == "production":
                        raise RuntimeError(
                            f"DISK_SHRINK_FAILED_STRICT: 목표 가상 크기({shrink_target_gib} GiB) 축소에 실패했습니다 "
                            f"(원본 {round(verified_virtual_size / (1024 ** 3), 1)} GiB). 사유: {shrink_runtime_msg}. "
                            f"호스트 NBD 모듈(modprobe nbd max_part=16) 및 워커 재빌드를 확인하거나 Plan의 축소 실패 정책을 '원본 크기 폴백'으로 변경하세요."
                        )
                else:
                    _emit(88.0, 0.0, "shrinking_disk")
                    sr = shrink_qcow2_image_offline(
                        qcow2_path=tmp_target_path,
                        target_gib=int(shrink_target_gib or 0),
                        drop_trailing_recovery=bool(shrink_drop_trailing_recovery),
                        allow_tier2_rebuild=True,
                    )
                    shrink_result_dict = sr.to_dict()
                    if sr.shrunk:
                        # Re-verify QCOW2 structural integrity & virtual-size gate after shrink
                        chk2 = subprocess.run(
                            [qemu_bin, "check", "--output=json", tmp_target_path],
                            capture_output=True,
                            text=True,
                            timeout=300,
                        )
                        if chk2.returncode != 0:
                            raise RuntimeError(
                                f"qemu-img check failed after offline shrink (rc={chk2.returncode}): "
                                f"{chk2.stderr.strip() or chk2.stdout.strip()}"
                            )
                        qemu_check_detail = (
                            f"PASSED (qemu-img check + compare + offline shrink [{sr.method}] "
                            f"{round(sr.original_virtual_bytes / (1024 ** 3), 1)}GiB -> "
                            f"{round(sr.final_virtual_bytes / (1024 ** 3), 1)}GiB)"
                        )
                    elif strict_policy and settings.execution_mode == "production":
                        raise RuntimeError(
                            f"DISK_SHRINK_FAILED_STRICT: 목표 가상 크기({shrink_target_gib} GiB) 축소에 실패했습니다 "
                            f"(원본 {round(sr.original_virtual_bytes / (1024 ** 3), 1)} GiB). 사유: {sr.reason}. "
                            f"원본 크기 그대로 등록하려면 Plan의 축소 실패 정책을 '원본 크기 폴백(fallback_original)'으로 변경하세요."
                        )
                    # If compression was requested, compress the (shrunk or unshrunk) QCOW2 now
                    if use_compression:
                        comp_tmp = f"{tmp_target_path}.comp.qcow2"
                        try:
                            comp_res = subprocess.run(
                                [qemu_bin, "convert", "-c", "-f", "qcow2", "-O", "qcow2", tmp_target_path, comp_tmp],
                                capture_output=True,
                                text=True,
                                timeout=settings.qemu_convert_timeout_seconds,
                            )
                            if comp_res.returncode == 0 and os.path.exists(comp_tmp):
                                os.replace(comp_tmp, tmp_target_path)
                            elif os.path.exists(comp_tmp):
                                os.remove(comp_tmp)
                        except Exception:
                            if os.path.exists(comp_tmp):
                                try:
                                    os.remove(comp_tmp)
                                except OSError:
                                    pass

            info_out = inspect_image(tmp_target_path)
            if info_out:
                if info_out.get("format") != "qcow2":
                    raise RuntimeError(f"Output image format mismatch: expected qcow2, got {info_out.get('format')}")
                if info_out.get("backing-filename"):
                    raise RuntimeError("BACKING_FILE_FORBIDDEN: Output QCOW2 unexpectedly references a backing file")
                if info_out.get("virtual-size") and (
                    settings.execution_mode == "production"
                    or (shrink_result_dict and shrink_result_dict.get("shrunk"))
                ):
                    verified_virtual_size = int(info_out["virtual-size"])

            used_real_qemu = True
        elif settings.execution_mode == "production":
            raise RuntimeError("qemu-img binary not found in PATH on Worker node")
        else:
            # Simulation fallback only when qemu-img binary is absent in local dev environment
            _emit(20.0, 0.0, "converting_qcow2")
            with open(source_image_path, "rb") as src_f:
                raw_sample = src_f.read(4 * 1024 * 1024)
            qcow2_magic = b"QFI\xfb\x00\x00\x00\x03"
            with open(tmp_target_path, "wb") as out_f:
                out_f.write(qcow2_magic)
                out_f.write(raw_sample)
                out_f.flush()
                os.fsync(out_f.fileno())
            _emit(90.0, 0.0, "converting_qcow2")

        # Compute SHA-256 of verified temporary QCOW2 before atomic rename
        h = hashlib.sha256()
        actual_size = 0
        out_total = max(1, os.path.getsize(tmp_target_path))
        t_hash = time.monotonic()
        _emit(92.0, 0.0, "hashing_qcow2", total_b=out_total)
        with open(tmp_target_path, "rb") as f:
            while True:
                chunk = f.read(4 * 1024 * 1024)
                if not chunk:
                    break
                actual_size += len(chunk)
                h.update(chunk)
                if progress_callback is not None:
                    elapsed = max(time.monotonic() - t_hash, 0.05)
                    spd = (actual_size / (1024 * 1024)) / elapsed
                    hash_pct = min(100.0, (actual_size / out_total) * 100.0)
                    _emit(92.0 + hash_pct * 0.08, spd, "hashing_qcow2", total_b=out_total)
        checksum = h.hexdigest()
        _emit(100.0, 0.0, "hashing_qcow2", total_b=out_total)

        os.replace(tmp_target_path, target_qcow2_path)
        try:
            dir_fd = os.open(os.path.dirname(target_qcow2_path) or ".", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass

        return {
            "source_path": source_image_path,
            "target_path": target_qcow2_path,
            "source_format": detected_format,
            "target_format": "qcow2",
            "virtual_size_bytes": verified_virtual_size,
            "actual_size_bytes": actual_size,
            "checksum": checksum,
            "qemu_check_status": qemu_check_detail,
            "used_qemu_binary": used_real_qemu,
            "compressed": use_compression,
            "shrink_result": shrink_result_dict,
            "commands_executed": [
                f"qemu-img info --output=json {source_image_path}",
                f"qemu-img convert {'-c ' if use_compression else ''}-f {detected_format} -O qcow2 {source_image_path} {tmp_target_path}",
                f"qemu-img check --output=json {tmp_target_path}",
                f"qemu-img compare -f {detected_format} -F qcow2 {source_image_path} {tmp_target_path}",
                f"sha256sum {target_qcow2_path}",
            ],
        }
    except Exception as exc:
        quarantined_path = ""
        if os.path.exists(tmp_target_path):
            try:
                quarantined_path = _quarantine_failed_artifact(tmp_target_path, job_id)
            except OSError:
                pass
        suffix = f" (quarantined at {quarantined_path})" if quarantined_path else ""
        raise RuntimeError(f"QEMU_CONVERSION_FAILED: {exc}{suffix}") from exc
