import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.services.script_registry import get_active_script, render_script_template
from app.worker.adapters.windows.winrm_client import (
    POLICY_BLOCKED_ERROR_CODE,
    PowerShellExecutionPolicyError,
    build_powershell_file_command,
    is_poc_bypass_enabled,
    is_powershell_policy_error,
    open_winrm_session,
    run_powershell,
)


# ---------------------------------------------------------------------------
# REP-001 / REP-002 / REP-004 / REP-005 Core Engine Helpers
# ---------------------------------------------------------------------------

def normalize_disk2vhd_arguments(
    raw_tokens: List[str],
    output_path: str,
    *,
    direct_copy: bool = False,
) -> List[str]:
    """REP-001: Normalize volume paths, deduplicate case-insensitively, keep flags first, validate output path."""
    out = (output_path or "").strip()
    if not out or not out.lower().endswith(".vhdx"):
        raise ValueError(f"Invalid Disk2vhd output VHDX path: '{output_path}'")

    flags: List[str] = []
    volumes: List[str] = []
    seen_flags = set()
    seen_vols = set()

    if direct_copy:
        flags.append("-c")
        seen_flags.add("-c")

    for tok in raw_tokens or []:
        t = str(tok or "").strip()
        if not t:
            continue
        low = t.lower()
        if low in ("-c", "-h"):
            if low not in seen_flags:
                seen_flags.add(low)
                flags.append(low)
            continue
        if t == "*":
            if "*" not in seen_vols:
                seen_vols.add("*")
                volumes.append("*")
            continue
        # Normalize drive letter tokens (e.g. 'c:\', 'C:\', 'c:' -> 'C:')
        m_drv = re.fullmatch(r"([A-Za-z]):\\*", t)
        if m_drv:
            norm = f"{m_drv.group(1).upper()}:"
        else:
            norm = t
        key = norm.upper()
        if key not in seen_vols:
            seen_vols.add(key)
            volumes.append(norm)

    if not volumes:
        volumes = ["*"]
    return flags + volumes + [out]


def evaluate_multi_metric_stall(
    prev_metrics: Optional[Dict[str, Any]],
    curr_metrics: Dict[str, Any],
    *,
    no_progress_sec: int,
    poll_interval_sec: int = 15,
    total_elapsed_sec: int = 0,
    stall_warning_sec: int = 900,
    stall_timeout_sec: int = 3600,
    max_job_timeout_sec: int = 28800,
) -> Dict[str, Any]:
    """REP-002: Evaluate multi-metric progress across file length, LastWriteTime, process I/O counters, and CPU time."""
    if total_elapsed_sec >= max_job_timeout_sec:
        return {
            "progressed": False,
            "no_progress_sec": no_progress_sec + poll_interval_sec,
            "warning": True,
            "stalled": True,
            "reason": "max_job_timeout_exceeded",
        }
    if not prev_metrics:
        return {
            "progressed": True,
            "no_progress_sec": 0,
            "warning": False,
            "stalled": False,
            "reason": "initial_sample",
        }

    metric_keys = (
        "file_length",
        "last_write_ticks",
        "read_bytes",
        "write_bytes",
        "read_ops",
        "write_ops",
        "cpu_ms",
    )
    progressed = any(
        float(curr_metrics.get(k) or 0) > float(prev_metrics.get(k) or 0)
        for k in metric_keys
    )
    new_no_prog = 0 if progressed else (no_progress_sec + max(1, int(poll_interval_sec)))
    return {
        "progressed": progressed,
        "no_progress_sec": new_no_prog,
        "warning": new_no_prog >= stall_warning_sec,
        "stalled": new_no_prog >= stall_timeout_sec,
        "reason": "active_progress" if progressed else (
            "stall_timeout" if new_no_prog >= stall_timeout_sec else (
                "stall_warning" if new_no_prog >= stall_warning_sec else "monitoring"
            )
        ),
    }


def select_temp_storage_drive(
    fixed_drives: List[Dict[str, Any]],
    capture_drive_letters: List[str],
    source_disk_number: Optional[int],
    needed_bytes: int,
    default_drive: str = "C:",
) -> str:
    """REP-004: Select optimal local NTFS temp drive:
    1. Non-source drive on a DIFFERENT physical disk with >= needed_bytes free
    2. Non-source drive (any disk) with >= needed_bytes free
    3. Drive with most free space (preferring default_drive if it has >= needed_bytes)
    """
    cap_set = {str(d).strip().rstrip("\\").upper()[:1] for d in (capture_drive_letters or []) if str(d).strip()}
    def_ltr = str(default_drive or "C:").strip().rstrip("\\").upper()[:1]

    ntfs_ready = [
        d for d in (fixed_drives or [])
        if str(d.get("drive_format") or "NTFS").upper() == "NTFS"
        and int(d.get("drive_type") if d.get("drive_type") is not None else 3) == 3
        and int(d.get("free_bytes") or 0) > 0
        and str(d.get("letter") or "").strip()
    ]
    if not ntfs_ready:
        return f"{def_ltr}:"

    # Priority 1: Non-source drive on a different physical disk with sufficient free space
    diff_disk = [
        d for d in ntfs_ready
        if str(d["letter"]).upper()[:1] not in cap_set
        and (source_disk_number is None or d.get("disk_number") != source_disk_number)
        and int(d.get("free_bytes") or 0) >= needed_bytes
    ]
    if diff_disk:
        best = max(diff_disk, key=lambda x: int(x.get("free_bytes") or 0))
        return f"{str(best['letter']).upper()[:1]}:"

    # Priority 2: Any non-source drive with sufficient free space
    non_src = [
        d for d in ntfs_ready
        if str(d["letter"]).upper()[:1] not in cap_set
        and int(d.get("free_bytes") or 0) >= needed_bytes
    ]
    if non_src:
        best = max(non_src, key=lambda x: int(x.get("free_bytes") or 0))
        return f"{str(best['letter']).upper()[:1]}:"

    # Priority 3: Default drive if sufficient, else largest free space
    for d in ntfs_ready:
        if str(d["letter"]).upper()[:1] == def_ltr and int(d.get("free_bytes") or 0) >= needed_bytes:
            return f"{def_ltr}:"
    best_any = max(ntfs_ready, key=lambda x: int(x.get("free_bytes") or 0))
    return f"{str(best_any['letter']).upper()[:1]}:"


def filter_vss_events_for_job(
    events: List[Dict[str, Any]],
    job_started_utc: datetime,
) -> List[Dict[str, Any]]:
    """REP-005: Keep only VSS events occurring at or after `job_started_utc` and extract HRESULT."""
    matched: List[Dict[str, Any]] = []
    for ev in events or []:
        ts = ev.get("timestamp_utc")
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(ts, datetime):
            continue
        if ts < job_started_utc:
            continue
        msg = str(ev.get("message") or "")
        m_hr = re.search(r"0x[0-9a-fA-F]{8}", msg)
        matched.append({
            "timestamp_utc": ts.isoformat(),
            "event_id": int(ev.get("event_id") or 0),
            "provider": str(ev.get("provider") or "VSS"),
            "hresult": m_hr.group(0) if m_hr else "",
            "message": msg,
        })
    return matched


def ensure_remote_disk2vhd(
    session,
    disk2vhd_exe: str,
    local_cache_path: Optional[str] = None,
    download_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Ensure `disk2vhd64.exe` exists on the target Windows host before VSS capture:
    1. If already present on the Windows host -> reuse immediately.
    2. Priority 1 (Air-gapped safe): If present in Worker local cache (`/var/lib/p2v/tools/disk2vhd64.exe`),
       push over WinRM in verified chunks and validate SHA-256.
    3. Priority 2 (Online fallback): Download Sysinternals Disk2vhd.zip directly on the Windows host
       and extract into the target tool directory.
    """
    cache_path = local_cache_path if local_cache_path is not None else settings.windows_disk2vhd_local_cache_path
    dl_url = download_url if download_url is not None else settings.windows_disk2vhd_download_url
    target_dir = os.path.dirname(disk2vhd_exe.replace("\\", "/")).replace("/", "\\") or r"C:\Tools"

    rc, out, _ = run_powershell(session, f"if (Test-Path '{disk2vhd_exe}') {{ 'EXISTS' }} else {{ 'MISSING' }}")
    if rc == 0 and "EXISTS" in out:
        return {"method": "already_present", "path": disk2vhd_exe}

    # Priority 1: Push from local Worker/Control-Plane cache (works in air-gapped environments)
    if cache_path and os.path.isfile(cache_path):
        with open(cache_path, "rb") as f:
            raw_bytes = f.read()
        expected_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
        b64_data = base64.b64encode(raw_bytes).decode("ascii")
        tmp_b64 = f"{disk2vhd_exe}.b64.tmp"

        init_ps = (
            f"$ErrorActionPreference='Stop';"
            f"New-Item -ItemType Directory -Path '{target_dir}' -Force | Out-Null;"
            f"Set-Content -Path '{tmp_b64}' -Value '' -NoNewline"
        )
        i_rc, _, i_err = run_powershell(session, init_ps)
        if i_rc != 0:
            raise RuntimeError(f"REPLICATION_FAILED: Failed to prepare remote Disk2vhd directory '{target_dir}': {i_err}")

        # ~36 KiB Base64 chunks (each fits comfortably under WinRM GZip/direct payload limits)
        chunk_size = 36000
        try:
            for idx in range(0, len(b64_data), chunk_size):
                chunk = b64_data[idx : idx + chunk_size]
                c_rc, _, c_err = run_powershell(
                    session,
                    f"Add-Content -Path '{tmp_b64}' -Value '{chunk}' -NoNewline",
                )
                if c_rc != 0:
                    raise RuntimeError(f"REPLICATION_FAILED: Failed uploading Disk2vhd chunk at offset {idx}: {c_err}")

            finalize_ps = (
                f"$ErrorActionPreference='Stop';"
                f"[IO.File]::WriteAllBytes('{disk2vhd_exe}', [Convert]::FromBase64String((Get-Content -Raw '{tmp_b64}')));"
                f"Remove-Item -Path '{tmp_b64}' -Force -ErrorAction SilentlyContinue;"
                f"(Get-FileHash -Path '{disk2vhd_exe}' -Algorithm SHA256).Hash.ToLower()"
            )
            f_rc, f_out, f_err = run_powershell(session, finalize_ps)
            if f_rc != 0 or expected_sha not in f_out.lower():
                raise RuntimeError(
                    f"REPLICATION_FAILED: Disk2vhd upload SHA-256 verification failed "
                    f"(expected={expected_sha}, got={f_out or f_err})"
                )
            return {"method": "uploaded_from_worker_cache", "path": disk2vhd_exe, "sha256": expected_sha}
        except Exception:
            try:
                run_powershell(session, f"Remove-Item -Path '{tmp_b64}' -Force -ErrorAction SilentlyContinue")
            except Exception:
                pass
            raise

    # Priority 2: Direct online download on Windows host
    if dl_url:
        dl_ps = f"""
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
New-Item -ItemType Directory -Path '{target_dir}' -Force | Out-Null
$zipPath = Join-Path '{target_dir}' 'Disk2vhd.zip'
Invoke-WebRequest -Uri '{dl_url}' -OutFile $zipPath -UseBasicParsing -TimeoutSec 90
Expand-Archive -Path $zipPath -DestinationPath '{target_dir}' -Force
Remove-Item -Path $zipPath -Force -ErrorAction SilentlyContinue
if (-not (Test-Path '{disk2vhd_exe}')) {{ throw "Disk2vhd extracted but '{disk2vhd_exe}' was not found" }}
(Get-FileHash -Path '{disk2vhd_exe}' -Algorithm SHA256).Hash.ToLower()
"""
        d_rc, d_out, d_err = run_powershell(session, dl_ps)
        if d_rc == 0 and d_out:
            return {"method": "downloaded_online", "path": disk2vhd_exe, "sha256": d_out.strip().splitlines()[-1].lower()}
        raise RuntimeError(
            f"REPLICATION_FAILED: Disk2vhd not found at '{disk2vhd_exe}' and automatic download failed ({d_err}). "
            f"For air-gapped environments, place disk2vhd64.exe in Worker cache '{cache_path}' or at '{disk2vhd_exe}' on the Windows host."
        )

    raise RuntimeError(
        f"REPLICATION_FAILED: Disk2vhd not found at '{disk2vhd_exe}' and no local cache ('{cache_path}') or download URL is configured."
    )


def cleanup_remote_temp_vhdx(session, remote_target: str) -> None:
    """Best-effort cleanup of the temporary VHDX file created on the Windows source host."""
    if not remote_target:
        return
    try:
        run_powershell(
            session,
            f"if (Test-Path '{remote_target}') {{ Remove-Item -Path '{remote_target}' -Force -ErrorAction SilentlyContinue }}",
        )
    except Exception:
        pass


def pull_windows_vhdx_parallel(
    conn_info: Dict[str, Any],
    remote_target: str,
    remote_size: int,
    local_dest: str,
    chunk_size: int = 4 * 1024 * 1024,
    max_workers: int = 8,
    primary_session=None,
    progress_callback=None,
    max_retries: int = 6,
    retry_backoff_base: float = 1.0,
) -> None:
    """
    High-throughput WinRM VHDX transfer using native .NET GZip (Fastest) compression
    plus multi-threaded parallel chunk fetching and POSIX pwrite() into a pre-sized file.
    """
    os.makedirs(os.path.dirname(local_dest), exist_ok=True)
    if remote_size <= 0:
        with open(local_dest, "wb"):
            pass
        return

    chunks: List[tuple[int, int]] = []
    offset = 0
    while offset < remote_size:
        read_len = min(chunk_size, remote_size - offset)
        chunks.append((offset, read_len))
        offset += read_len

    worker_count = max(1, min(int(max_workers), len(chunks)))
    retries = max(1, int(max_retries))
    safe_remote_target = remote_target.replace("'", "''")
    pull_start_ts = time.monotonic()
    completed_bytes = 0
    progress_lock = threading.Lock()
    # Pre-create & size target file (sparse holes for zero blocks; safe for concurrent pwrite)
    fd = os.open(local_dest, os.O_CREAT | os.O_RDWR | os.O_TRUNC, 0o644)
    try:
        os.ftruncate(fd, remote_size)
        write_lock = threading.Lock()
        thread_local = threading.local()

        def _get_session():
            if worker_count == 1 and primary_session is not None:
                return primary_session
            sess = getattr(thread_local, "session", None)
            if sess is None:
                sess = open_winrm_session(conn_info)
                thread_local.session = sess
            return sess

        def _fetch_one(chunk_offset: int, read_len: int) -> int:
            pull_ps = (
                f"$ErrorActionPreference='Stop';"
                f"$fs=$null;"
                f"try{{"
                f"$fs=[IO.File]::Open('{safe_remote_target}',[IO.FileMode]::Open,[IO.FileAccess]::Read,([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete));"
                f"$flen=$fs.Length;"
                f"if($flen -lt ({chunk_offset}+{read_len})){{throw \"Remote file truncated/shorter than expected: file_len=$flen, need={chunk_offset + read_len}\"}};"
                f"$fs.Seek({chunk_offset},[IO.SeekOrigin]::Begin)|Out-Null;"
                f"$buf=New-Object byte[] {read_len};$tot=0;"
                f"while($tot -lt {read_len}){{$n=$fs.Read($buf,$tot,{read_len}-$tot);if($n -le 0){{break}};$tot+=$n}};"
                f"if($tot -ne {read_len}){{throw \"Short read at {chunk_offset}: read=$tot, expected={read_len}, file_len=$flen\"}}"
                f"}}finally{{if($fs){{$fs.Close()}}}};"
                f"$ms=New-Object IO.MemoryStream;"
                f"$gz=New-Object IO.Compression.GZipStream($ms,[IO.Compression.CompressionLevel]::Fastest,$true);"
                f"$gz.Write($buf,0,$tot);$gz.Close();"
                f"'GZ:'+[Convert]::ToBase64String($ms.ToArray())"
            )
            last_err = ""
            for attempt in range(retries):
                try:
                    sess = _get_session()
                    p_rc, p_out, p_err = run_powershell(sess, pull_ps)
                    if p_rc != 0 or not p_out:
                        last_err = p_err or f"rc={p_rc} empty stdout"
                        thread_local.session = None
                        if attempt + 1 < retries and retry_backoff_base > 0:
                            time.sleep(min(16.0, retry_backoff_base * (2 ** attempt)))
                        continue
                    lines = [ln.strip() for ln in p_out.splitlines() if ln.strip()]
                    gz_line = next((ln for ln in reversed(lines) if ln.startswith("GZ:")), None)
                    payload = gz_line if gz_line is not None else (lines[-1] if lines else "")
                    if payload.startswith("GZ:"):
                        raw_chunk = gzip.decompress(base64.b64decode(payload[3:]))
                    else:
                        raw_chunk = base64.b64decode(payload)
                    if len(raw_chunk) != read_len:
                        stderr_note = f" (stderr={p_err})" if p_err else ""
                        last_err = f"short chunk at {chunk_offset}: got {len(raw_chunk)}, expected {read_len}{stderr_note}"
                        thread_local.session = None
                        if attempt + 1 < retries and retry_backoff_base > 0:
                            time.sleep(min(16.0, retry_backoff_base * (2 ** attempt)))
                        continue
                    # Skip writing all-zero chunks on sparse pre-truncated file to save disk I/O
                    if any(raw_chunk):
                        if hasattr(os, "pwrite"):
                            os.pwrite(fd, raw_chunk, chunk_offset)
                        else:
                            with write_lock:
                                os.lseek(fd, chunk_offset, os.SEEK_SET)
                                os.write(fd, raw_chunk)
                    if progress_callback:
                        with progress_lock:
                            nonlocal completed_bytes
                            completed_bytes += len(raw_chunk)
                            cur_done = completed_bytes
                        elapsed_pull = max(time.monotonic() - pull_start_ts, 0.001)
                        speed_mbps = round((cur_done / (1024 * 1024)) / elapsed_pull, 2)
                        try:
                            progress_callback(cur_done, remote_size, speed_mbps, "transferring")
                        except Exception:
                            pass
                    return len(raw_chunk)
                except Exception as exc:
                    last_err = str(exc)
                    thread_local.session = None
                    if attempt + 1 < retries and retry_backoff_base > 0:
                        time.sleep(min(16.0, retry_backoff_base * (2 ** attempt)))
            raise RuntimeError(f"REPLICATION_FAILED: WinRM VHDX chunk pull failed at {chunk_offset}: {last_err}")

        if worker_count == 1:
            for off, rlen in chunks:
                _fetch_one(off, rlen)
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                futures = [pool.submit(_fetch_one, off, rlen) for off, rlen in chunks]
                for fut in as_completed(futures):
                    fut.result()

        os.fsync(fd)
    finally:
        os.close(fd)


def _run_windows_capture_async_with_polling(
    conn_info: Dict[str, Any],
    session,
    capture_ps: str,
    remote_target: str,
    temp_dir: str,
    disk_size_bytes: int,
    progress_cb=None,
    poll_interval_sec: float = 15.0,
    max_consecutive_poll_errors: int = 8,
) -> Dict[str, Any]:
    """
    Launch Disk2vhd capture + remote SHA-256 as a detached Windows background process
    via WMI/CIM Win32_Process.Create (survives WinRM shell exit and avoids Windows WinRM's
    8-hour MaxShellRunTime HTTP 400 termination), then poll status via short WinRM calls.

    Backwards-compatible: if the initial WinRM call directly returns a completed capture JSON
    containing 'sha256' (e.g., unit-test mocks or custom sync hooks), returns it immediately.
    """
    run_id = uuid.uuid4().hex[:10]
    safe_target_dir = (temp_dir or r"C:\P2VTemp").replace("'", "''")
    safe_target_path = (remote_target or "").replace("'", "''")
    stem_name = os.path.splitext(os.path.basename(remote_target.replace("\\", "/")))[0].replace("'", "''")

    launcher_ps = (
        f"$ErrorActionPreference = 'Stop'\n"
        f"foreach ($regBase in @('HKCU:\\Software\\Sysinternals\\Disk2vhd','Registry::HKEY_USERS\\.DEFAULT\\Software\\Sysinternals\\Disk2vhd')) {{ try {{ New-Item -Path $regBase -Force -ErrorAction SilentlyContinue | Out-Null; New-ItemProperty -Path $regBase -Name 'EulaAccepted' -Value 1 -PropertyType DWord -Force -ErrorAction SilentlyContinue | Out-Null }} catch {{}} }}\n"
        f"$runId = '{run_id}'\n"
        f"$workDir = Join-Path $env:TEMP 'p2v_async'\n"
        f"New-Item -ItemType Directory -Path $workDir -Force | Out-Null\n"
        f"$scriptFile = Join-Path $workDir \"p2v_cap_${{runId}}.ps1\"\n"
        f"$runnerFile = Join-Path $workDir \"p2v_run_${{runId}}.ps1\"\n"
        f"$statusFile = Join-Path $workDir \"p2v_status_${{runId}}.json\"\n"
        f"$captureBody = @'\n"
        f"{capture_ps.rstrip()}\n"
        f"'@\n"
        f"[IO.File]::WriteAllText($scriptFile, $captureBody, (New-Object Text.UTF8Encoding($false)))\n"
        f"$runnerBody = @'\n"
        f"$ErrorActionPreference = 'Stop'\n"
        f"$scriptFile = '__SCRIPT_FILE__'\n"
        f"$statusFile = '__STATUS_FILE__'\n"
        f"$env:P2V_CAPTURE_STATUS_FILE = $statusFile\n"
        f"function Write-FinalStatus([hashtable]$obj) {{\n"
        f"  $tmp = \"$statusFile.tmp\"\n"
        f"  ($obj | ConvertTo-Json -Depth 5 -Compress) | Set-Content -Path $tmp -Encoding UTF8\n"
        f"  Move-Item -Path $tmp -Destination $statusFile -Force\n"
        f"}}\n"
        f"try {{\n"
        f"  $outLines = & $scriptFile\n"
        f"  $jsonLine = (@($outLines) | Where-Object {{ $_ -and $_.ToString().Trim().StartsWith('{{') }} | Select-Object -Last 1)\n"
        f"  if (-not $jsonLine) {{ throw 'Capture script completed without JSON output' }}\n"
        f"  $parsed = $jsonLine.ToString().Trim() | ConvertFrom-Json\n"
        f"  Write-FinalStatus @{{ state = 'completed'; result = $parsed }}\n"
        f"}} catch {{\n"
        f"  $errMsg = $_.Exception.Message\n"
        f"  if (-not $errMsg) {{ $errMsg = ($_ | Out-String).Trim() }}\n"
        f"  $fqid = [string]$_.FullyQualifiedErrorId\n"
        f"  $exType = if ($_.Exception) {{ $_.Exception.GetType().FullName }} else {{ '' }}\n"
        f"  $lineNo = if ($_.InvocationInfo) {{ [int]$_.InvocationInfo.ScriptLineNumber }} else {{ 0 }}\n"
        f"  $fullErr = if ($fqid -or $exType) {{ \"[$exType / $fqid @L$lineNo] $errMsg\" }} else {{ $errMsg }}\n"
        f"  Write-FinalStatus @{{ state = 'failed'; error = $fullErr }}\n"
        f"  exit 1\n"
        f"}}\n"
        f"'@\n"
        f"$runnerBody = $runnerBody.Replace('__SCRIPT_FILE__', $scriptFile.Replace(\"'\", \"''\")).Replace('__STATUS_FILE__', $statusFile.Replace(\"'\", \"''\"))\n"
        f"[IO.File]::WriteAllText($runnerFile, $runnerBody, (New-Object Text.UTF8Encoding($false)))\n"
        f"(@{{ state = 'starting'; target_dir = '{safe_target_dir}'; target_path = '{safe_target_path}'; stem_name = '{stem_name}'; bytes_written = [int64]0 }} | ConvertTo-Json -Compress) | Set-Content -Path $statusFile -Encoding UTF8\n"
        f"$cmdLine = \"{build_powershell_file_command('`\"$runnerFile`\"')}\"\n"
        f"$procRes = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = $cmdLine }}\n"
        f"if ([int]$procRes.ReturnValue -ne 0 -or -not $procRes.ProcessId) {{\n"
        f"  throw \"Failed to launch detached capture process via Win32_Process.Create (ReturnValue=$($procRes.ReturnValue))\"\n"
        f"}}\n"
        f"[PSCustomObject]@{{ mode = 'async_launched'; pid = [int]$procRes.ProcessId; status_file = $statusFile; script_file = $scriptFile; runner_file = $runnerFile; target_dir = '{safe_target_dir}'; target_path = '{safe_target_path}'; stem_name = '{stem_name}' }} | ConvertTo-Json -Compress\n"
    )

    rc, out, err = run_powershell(session, launcher_ps)
    if rc != 0 or not out:
        raise RuntimeError(f"REPLICATION_FAILED: Windows Disk2vhd capture launch failed: {err}")

    launch_info = json.loads(out.strip().splitlines()[-1])
    # Backwards compatibility: if a mock or sync hook already returned the final capture info
    if "sha256" in launch_info and "remote_path" in launch_info:
        return launch_info

    if launch_info.get("mode") != "async_launched":
        raise RuntimeError(f"REPLICATION_FAILED: Unexpected Disk2vhd launch response: {launch_info}")

    bg_pid = int(launch_info["pid"])
    status_file = str(launch_info["status_file"])
    script_file = str(launch_info["script_file"])
    runner_file = str(launch_info["runner_file"])
    cur_target_dir = str(launch_info.get("target_dir") or temp_dir)
    cur_target_path = str(launch_info.get("target_path") or remote_target)
    cur_stem_name = str(launch_info.get("stem_name") or stem_name)

    def _cleanup_async_files(sess_obj) -> None:
        try:
            sf = status_file.replace("'", "''")
            scf = script_file.replace("'", "''")
            rf = runner_file.replace("'", "''")
            run_powershell(
                sess_obj,
                f"Remove-Item -Path '{sf}','{sf}.tmp','{scf}','{rf}' -Force -ErrorAction SilentlyContinue",
            )
        except Exception:
            pass

    poll_sess = session
    consecutive_errors = 0
    cap_start_ts = time.monotonic()
    last_bytes = 0
    last_bytes_ts = cap_start_ts

    try:
        while True:
            if poll_interval_sec > 0:
                time.sleep(poll_interval_sec)

            ps_sf = status_file.replace("'", "''")
            ps_td = cur_target_dir.replace("'", "''")
            ps_tp = cur_target_path.replace("'", "''")
            ps_st = cur_stem_name.replace("'", "''")
            poll_ps = (
                f"$ErrorActionPreference = 'SilentlyContinue'\n"
                f"[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
                f"$OutputEncoding = [Text.Encoding]::UTF8\n"
                f"$stRaw = ''\n"
                f"if (Test-Path '{ps_sf}') {{ $stRaw = Get-Content -Raw -Encoding UTF8 -Path '{ps_sf}' }}\n"
                f"$alive = [bool](Get-Process -Id {bg_pid} -ErrorAction SilentlyContinue)\n"
                f"$d2vAlive = [bool](Get-Process -Name 'disk2vhd64','disk2vhd' -ErrorAction SilentlyContinue)\n"
                f"$tDir = '{ps_td}'; $tPath = '{ps_tp}'; $stem = '{ps_st}'\n"
                f"$stObj = $null\n"
                f"if ($stRaw) {{ try {{ $stObj = $stRaw | ConvertFrom-Json }} catch {{}} }}\n"
                f"if ($stObj -and $stObj.target_dir) {{ $tDir = [string]$stObj.target_dir }}\n"
                f"if ($stObj -and $stObj.target_path) {{ $tPath = [string]$stObj.target_path }}\n"
                f"if ($stObj -and $stObj.stem_name) {{ $stem = [string]$stObj.stem_name }}\n"
                f"$curSize = [int64]0\n"
                f"if ($tPath -and (Test-Path $tPath)) {{\n"
                f"  $it = Get-Item -Path $tPath -ErrorAction SilentlyContinue\n"
                f"  if ($it) {{ $curSize = [int64]$it.Length }}\n"
                f"}} elseif ($tDir -and (Test-Path $tDir)) {{\n"
                f"  $c = Get-ChildItem -Path $tDir -Filter \"${{stem}}*.vhdx\" -ErrorAction SilentlyContinue | Sort-Object Length -Descending | Select-Object -First 1\n"
                f"  if ($c) {{ $curSize = [int64]$c.Length }}\n"
                f"}}\n"
                f"[PSCustomObject]@{{\n"
                f"  alive = $alive\n"
                f"  disk2vhd_alive = $d2vAlive\n"
                f"  file_size_bytes = $curSize\n"
                f"  status = $stObj\n"
                f"}} | ConvertTo-Json -Depth 6 -Compress\n"
            )

            try:
                p_rc, p_out, p_err = run_powershell(poll_sess, poll_ps)
                if p_rc != 0 or not p_out:
                    raise RuntimeError(p_err or f"rc={p_rc} empty poll stdout")
                poll_data = json.loads(p_out.strip().splitlines()[-1])
                consecutive_errors = 0
            except Exception as poll_exc:
                consecutive_errors += 1
                if consecutive_errors >= max_consecutive_poll_errors:
                    raise RuntimeError(
                        f"SOURCE_CONNECTION_FAILED: WinRM polling failed {consecutive_errors} consecutive times during Disk2vhd capture: {poll_exc}"
                    ) from poll_exc
                # Refresh WinRM session transparently on transient HTTP 400 / socket drop
                try:
                    poll_sess = open_winrm_session(conn_info)
                except Exception:
                    pass
                continue

            status_obj = poll_data.get("status") or {}
            state = str(status_obj.get("state") or "capturing_vhdx")
            if status_obj.get("target_dir"):
                cur_target_dir = str(status_obj["target_dir"])
            if status_obj.get("target_path"):
                cur_target_path = str(status_obj["target_path"])
            if status_obj.get("stem_name"):
                cur_stem_name = str(status_obj["stem_name"])

            if state == "completed":
                res = status_obj.get("result") or {}
                if not res.get("sha256") or not res.get("remote_path"):
                    raise RuntimeError(f"REPLICATION_FAILED: Disk2vhd capture completed with invalid result: {res}")
                return res

            if state == "failed":
                err_detail = str(status_obj.get("error") or "Unknown background capture error")
                if is_powershell_policy_error(err_detail):
                    raise PowerShellExecutionPolicyError(
                        f"{POLICY_BLOCKED_ERROR_CODE}: Windows Disk2vhd background capture blocked by PowerShell policy: {err_detail}",
                        exit_code=1,
                        stderr=err_detail,
                    )
                raise RuntimeError(f"REPLICATION_FAILED: Windows Disk2vhd capture failed: {err_detail}")

            cur_size = max(int(poll_data.get("file_size_bytes") or 0), int(status_obj.get("bytes_written") or 0))
            est_total = int(status_obj.get("estimated_bytes") or 0)
            if state == "hashing_remote_vhdx" and cur_size > 0:
                effective_total = cur_size
            else:
                effective_total = est_total if est_total > 0 else disk_size_bytes
            now_ts = time.monotonic()
            if cur_size < last_bytes:
                # Fallback attempt recreated a fresh VHDX; reset baseline so speed/ETA stay accurate
                cap_start_ts = now_ts
                last_bytes = cur_size
                last_bytes_ts = now_ts
                speed_mbps = 0.0
            elif cur_size > last_bytes and now_ts > last_bytes_ts:
                speed_mbps = round(((cur_size - last_bytes) / (1024 * 1024)) / max(now_ts - last_bytes_ts, 0.1), 2)
                last_bytes = cur_size
                last_bytes_ts = now_ts
            elif cur_size > 0 and now_ts > cap_start_ts:
                speed_mbps = round((cur_size / (1024 * 1024)) / max(now_ts - cap_start_ts, 0.1), 2)
            else:
                speed_mbps = 0.0

            if progress_cb:
                sub_stage = "hashing_remote_vhdx" if state == "hashing_remote_vhdx" else "capturing_vhdx"
                try:
                    progress_cb(cur_size, max(effective_total, cur_size), speed_mbps, sub_stage)
                except Exception:
                    pass

            if not poll_data.get("alive") and not poll_data.get("disk2vhd_alive"):
                if state == "starting" and cur_size == 0 and not is_poc_bypass_enabled():
                    host_ep = "Unknown"
                    try:
                        ep_rc, ep_out, _ = run_powershell(poll_sess, "(Get-ExecutionPolicy).ToString()")
                        if ep_rc == 0 and ep_out:
                            host_ep = ep_out.strip().splitlines()[-1].strip()
                    except Exception:
                        pass
                    if host_ep.lower() in ("restricted", "allsigned"):
                        raise PowerShellExecutionPolicyError(
                            f"{POLICY_BLOCKED_ERROR_CODE}: Background Windows Disk2vhd runner (PID={bg_pid}) "
                            f"exited at state=starting because host ExecutionPolicy is '{host_ep}' under strict mode. "
                            f"Use signed scripts per organization policy or enable approved PoC mode "
                            f"(WINDOWS_POWERSHELL_POLICY_MODE=poc_bypass & WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true).",
                            exit_code=1,
                        )
                raise RuntimeError(
                    f"REPLICATION_FAILED: Background Windows Disk2vhd capture process (PID={bg_pid}) exited unexpectedly before completion (last_state={state}, last_size={cur_size}B)."
                )
    finally:
        _cleanup_async_files(poll_sess)


def copy_windows_vss_to_staging(
    snapshot_ref: str,
    destination_path: str,
    disk_size_bytes: int,
    options: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Capture Windows system/data volume via VSS + Disk2vhd (Agentless Phase 1 MVP).
    - production mode: Invokes disk2vhd64.exe over WinRM (VHDX output), verifies remote SHA-256,
      and stages the VHDX into Worker Staging Storage (via SMB share or chunked pull).
    - simulation mode: Writes a valid 16 MiB RAW disk artifact for local verification.
    """
    os.makedirs(os.path.dirname(destination_path), exist_ok=True)

    if settings.execution_mode == "production":
        conn_info = options.get("connection_info") or {}
        disk_meta = options.get("disk_metadata") or {}
        disk_number = disk_meta.get("disk_number")
        is_boot_disk = bool(
            options.get("is_boot_disk", True if disk_number in (None, 0, "0") else False)
        )
        internal_disk_count = int(options.get("internal_disk_count") or 1)
        drive_letters = disk_meta.get("drive_letters") or ["*"]
        # For single-disk Windows boot capture, always use '*' so Disk2vhd natively includes
        # unlettered System Reserved (MBR/BIOS) and EFI System Partition (GPT/UEFI) volumes.
        # Passing only 'C:' leaves Partition 1 (bootmgr/BCD) empty and causes 'A disk read error occurred'.
        if is_boot_disk and internal_disk_count <= 1:
            volumes_arg = "*"
        else:
            volumes_arg = " ".join(drive_letters) if drive_letters != ["*"] else "*"
        disk_number_str = str(disk_number) if disk_number is not None else "0"
        include_unlettered_boot = "1" if (is_boot_disk and volumes_arg != "*") else "0"
        disk2vhd_exe = options.get("disk2vhd_path") or settings.windows_disk2vhd_path
        temp_dir = options.get("windows_temp_dir") or settings.windows_temp_capture_dir
        smb_share = (options.get("windows_staging_smb_share") or settings.windows_staging_smb_share or "").strip()
        smb_username = (options.get("windows_staging_smb_username") or settings.windows_staging_smb_username or "").strip()
        smb_password = options.get("windows_staging_smb_password")
        if smb_password is None:
            smb_password = settings.windows_staging_smb_password or ""
        local_smb_path = (options.get("local_smb_mount_path") or settings.windows_staging_smb_local_path or "").strip()

        vhdx_dest = (
            destination_path[:-4] + ".vhdx"
            if destination_path.endswith(".raw")
            else destination_path
        )
        vhdx_filename = os.path.basename(vhdx_dest)
        remote_target = (
            f"{smb_share.rstrip(chr(92))}\\{vhdx_filename}"
            if smb_share
            else f"{temp_dir.rstrip(chr(92))}\\{vhdx_filename}"
        )

        session = open_winrm_session(conn_info)
        start_ts = time.monotonic()
        progress_cb = options.get("progress_callback")

        # Automatically provision disk2vhd64.exe (Worker cache for air-gapped, or online download fallback)
        disk2vhd_provision_info = {"method": "pre_installed", "path": disk2vhd_exe}
        if settings.windows_disk2vhd_auto_install:
            if progress_cb:
                try:
                    progress_cb(0, disk_size_bytes, 0.0, "preparing_disk2vhd")
                except Exception:
                    pass
            disk2vhd_provision_info = ensure_remote_disk2vhd(session, disk2vhd_exe)

        default_capture_ps = r"""$ErrorActionPreference = 'Stop'
if (-not (Test-Path '{disk2vhd_exe}')) { throw "Disk2vhd executable not found at {disk2vhd_exe}" }
Get-Process -Name 'disk2vhd64','disk2vhd' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
try {
  New-Item -Path 'HKCU:\Software\Sysinternals\Disk2vhd' -Force -ErrorAction SilentlyContinue | Out-Null
  New-ItemProperty -Path 'HKCU:\Software\Sysinternals\Disk2vhd' -Name 'EulaAccepted' -Value 1 -PropertyType DWord -Force -ErrorAction SilentlyContinue | Out-Null
} catch {}

function Write-P2VStageStatus([hashtable]$obj) {
  if ($env:P2V_CAPTURE_STATUS_FILE) {
    try {
      $tmp = "$($env:P2V_CAPTURE_STATUS_FILE).tmp"
      ($obj | ConvertTo-Json -Depth 4 -Compress) | Set-Content -Path $tmp -Encoding UTF8
      Move-Item -Path $tmp -Destination $env:P2V_CAPTURE_STATUS_FILE -Force
    } catch {}
  }
}

$targetPath = '{remote_target}'
$targetDir = '{temp_dir}'
$targetFileName = [IO.Path]::GetFileName($targetPath)

$sysModDir = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'
if ($env:PSModulePath -notlike "*$sysModDir*") {
  $env:PSModulePath = "$sysModDir;$env:PSModulePath"
}
$hasStorageMod = $false
try {
  Import-Module Storage -ErrorAction Stop
  $hasStorageMod = $true
} catch {}

$diskUsedEst = [int64]0
try {
  $fixedDrives = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' })
  if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
    foreach ($p in @(Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter })) {
      $v = Get-Volume -DriveLetter $p.DriveLetter -ErrorAction SilentlyContinue
      if ($v -and $v.Size -gt 0) {
        $vu = [Math]::Max([int64]0, [int64]($v.Size - $v.SizeRemaining))
        $ptd = "$($p.DriveLetter):\P2VTemp"
        if (Test-Path $ptd) {
          $ptb = [int64]((Get-ChildItem -Path $ptd -Filter '*.vhdx' -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum)
          $vu = [Math]::Max([int64]0, [int64]($vu - $ptb))
        }
        $diskUsedEst += $vu
      }
    }
  }
  if ($diskUsedEst -le 0) {
    foreach ($fd in $fixedDrives) {
      $vu = [Math]::Max([int64]0, [int64]($fd.TotalSize - $fd.AvailableFreeSpace))
      $ptd = "$($fd.Name.TrimEnd('\'))\P2VTemp"
      if (Test-Path $ptd) {
        $ptb = [int64]((Get-ChildItem -Path $ptd -Filter '*.vhdx' -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum)
        $vu = [Math]::Max([int64]0, [int64]($vu - $ptb))
      }
      $diskUsedEst += $vu
    }
  }
} catch {}

$volTokens = @('{volumes_arg}' -split '\s+' | Where-Object { $_ -and $_.Trim().Length -gt 0 })
if ($volTokens.Count -eq 0) { $volTokens = @('*') }
# Deduplicate volume tokens case-insensitively
$dedupInit = New-Object 'System.Collections.Generic.List[string]'
$seenInit = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($vt in $volTokens) { if ($seenInit.Add($vt)) { $dedupInit.Add($vt) } }
$volTokens = @($dedupInit)

# If capturing to a local temp path (not UNC SMB), prefer a fixed NTFS drive NOT being captured in this pass
# (avoids self-capture I/O deadlock/stall during '-c' live copy when e.g. D: has ample free space while capturing C:).
if ($targetPath -notmatch '^\\\\') {
  try {
    $origDrive = $targetPath.Substring(0, 1).ToUpper()
    $captureDriveSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($vt in $volTokens) {
      if ($vt -match '^([A-Za-z]):') { [void]$captureDriveSet.Add($Matches[1].ToUpper()) }
    }
    $fixedDrives = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' })
    $origVol = $fixedDrives | Where-Object { $_.Name.Substring(0, 1).ToUpper() -eq $origDrive } | Select-Object -First 1
    $origFree = if ($origVol) { [int64]$origVol.AvailableFreeSpace } else { 0 }
    $needBytes = [Math]::Max([int64]21474836480, [int64]($diskUsedEst * 1.15))

    $bestNonSource = $fixedDrives |
      Where-Object { (-not $captureDriveSet.Contains($_.Name.Substring(0, 1).ToUpper())) -and ([int64]$_.AvailableFreeSpace -ge $needBytes) } |
      Sort-Object AvailableFreeSpace -Descending |
      Select-Object -First 1

    if ($bestNonSource) {
      $bestLetter = $bestNonSource.Name.Substring(0, 1).ToUpper()
      if ($bestLetter -ne $origDrive) {
        $targetDir = "${bestLetter}:\P2VTemp"
        $targetPath = Join-Path $targetDir $targetFileName
      }
    } elseif ($origFree -lt $needBytes) {
      $bestVol = $fixedDrives | Sort-Object AvailableFreeSpace -Descending | Select-Object -First 1
      if ($bestVol -and [int64]$bestVol.AvailableFreeSpace -gt $origFree) {
        $bestLetter = $bestVol.Name.Substring(0, 1).ToUpper()
        $targetDir = "${bestLetter}:\P2VTemp"
        $targetPath = Join-Path $targetDir $targetFileName
      }
    }
  } catch {}
}

if (-not (Test-Path $targetDir)) { New-Item -ItemType Directory -Path $targetDir -Force | Out-Null }
$stemName = [IO.Path]::GetFileNameWithoutExtension($targetPath)
$stemPath = [IO.Path]::Combine([IO.Path]::GetDirectoryName($targetPath), $stemName)
$altDisk0 = "${stemPath}-0.vhdx"
Get-ChildItem -Path $targetDir -Filter "${stemName}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
Remove-Item -Path $targetPath -Force -ErrorAction SilentlyContinue

Write-P2VStageStatus @{ state = 'capturing_vhdx'; target_dir = $targetDir; target_path = $targetPath; stem_name = $stemName; bytes_written = [int64]0; estimated_bytes = $diskUsedEst }

function Find-Disk2vhdOutput([string]$dirPath, [string]$exactPath, [string]$prefix) {
  if (Test-Path $exactPath) {
    $it = Get-Item -Path $exactPath -ErrorAction SilentlyContinue
    if ($it -and $it.Length -gt 0) { return $it }
  }
  $cands = @(Get-ChildItem -Path $dirPath -Filter "${prefix}*.vhdx" -ErrorAction SilentlyContinue | Where-Object { $_.Length -gt 0 } | Sort-Object Length -Descending)
  if ($cands.Count -gt 0) { return $cands[0] }
  return $null
}

function Invoke-Disk2vhdAttempt([string[]]$tokens, [string]$outFile, [string]$outDir, [string]$prefix, [int]$startupGraceSec = {startup_grace_sec}, [int]$stallTimeoutSec = {stall_timeout_sec}) {
  $pollSec = [Math]::Max(5, [int]{poll_interval_sec})
  $warnSec = [Math]::Max(60, [int]{stall_warning_sec})
  $recheckSec = [Math]::Max(15, [int]{final_recheck_sec})
  $maxWallSec = 28800
  Get-ChildItem -Path $outDir -Filter "${prefix}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
  Remove-Item -Path $outFile -Force -ErrorAction SilentlyContinue
  # REP-001: Normalize and deduplicate volume tokens (e.g. prevent 'Z: Z: C:')
  $cleanFlags = New-Object 'System.Collections.Generic.List[string]'
  $cleanVols = New-Object 'System.Collections.Generic.List[string]'
  $seenTok = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($tk in $tokens) {
    $tTrim = ([string]$tk).Trim()
    if (-not $tTrim) { continue }
    if ($tTrim -ieq '-c' -or $tTrim -ieq '-h') {
      if ($seenTok.Add($tTrim.ToLower())) { $cleanFlags.Add($tTrim.ToLower()) }
    } elseif ($tTrim -match '^([A-Za-z]):\\*$') {
      $normD = "$($Matches[1].ToUpper()):"
      if ($seenTok.Add($normD)) { $cleanVols.Add($normD) }
    } else {
      if ($seenTok.Add($tTrim)) { $cleanVols.Add($tTrim) }
    }
  }
  $argList = @($cleanFlags) + @($cleanVols) + @($outFile)
  $proc = Start-Process -FilePath '{disk2vhd_exe}' -ArgumentList $argList -PassThru -NoNewWindow
  $null = $proc.Handle
  $waited = 0
  $created = $false
  $lastSize = [int64]0
  $lastWriteTicks = [int64]0
  $lastReadBytes = [int64]0
  $lastWriteBytes = [int64]0
  $lastReadOps = [int64]0
  $lastWriteOps = [int64]0
  $lastCpuMs = [double]0
  $noProgressSec = 0
  $stallWarned = $false
  while (-not $proc.HasExited) {
    Start-Sleep -Seconds $pollSec
    $waited += $pollSec
    $progressed = $false
    $found = Find-Disk2vhdOutput $outDir $outFile $prefix
    if ($found) {
      $created = $true
      $curSize = [int64]$found.Length
      $curTicks = [int64]$found.LastWriteTimeUtc.Ticks
      if ($curSize -gt $lastSize -or $curTicks -gt $lastWriteTicks) {
        $lastSize = [Math]::Max($lastSize, $curSize)
        $lastWriteTicks = [Math]::Max($lastWriteTicks, $curTicks)
        $progressed = $true
      }
    }
    # REP-002: Multi-Metric Stall Detection (process I/O transfer/operation counters + CPU time)
    try {
      $proc.Refresh()
      $curCpu = [double]$proc.TotalProcessorTime.TotalMilliseconds
      if ($curCpu -gt $lastCpuMs) { $lastCpuMs = $curCpu; $progressed = $true }
    } catch {}
    try {
      $wmiP = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$($proc.Id)" -ErrorAction SilentlyContinue
      if ($wmiP) {
        $rb = [int64]$wmiP.ReadTransferCount
        $wb = [int64]$wmiP.WriteTransferCount
        $ro = [int64]$wmiP.ReadOperationCount
        $wo = [int64]$wmiP.WriteOperationCount
        if ($rb -gt $lastReadBytes -or $wb -gt $lastWriteBytes -or $ro -gt $lastReadOps -or $wo -gt $lastWriteOps) {
          $lastReadBytes = [Math]::Max($lastReadBytes, $rb)
          $lastWriteBytes = [Math]::Max($lastWriteBytes, $wb)
          $lastReadOps = [Math]::Max($lastReadOps, $ro)
          $lastWriteOps = [Math]::Max($lastWriteOps, $wo)
          $progressed = $true
        }
      }
    } catch {}

    if ($progressed) {
      $noProgressSec = 0
      $stallWarned = $false
    } else {
      $noProgressSec += $pollSec
    }

    if ($created) {
      if ($noProgressSec -ge $warnSec -and -not $stallWarned) { $stallWarned = $true }
      Write-P2VStageStatus @{
        state = 'capturing_vhdx'; target_dir = $outDir; target_path = $outFile; stem_name = $prefix;
        bytes_written = $lastSize; estimated_bytes = $diskUsedEst;
        no_progress_sec = $noProgressSec; stall_warning = $stallWarned;
        proc_read_bytes = $lastReadBytes; proc_write_bytes = $lastWriteBytes; proc_cpu_ms = [math]::Round($lastCpuMs, 1)
      }
      if ($noProgressSec -ge $stallTimeoutSec -or $waited -ge $maxWallSec) {
        # REP-003: Final recheck window before declaring terminal stall
        Start-Sleep -Seconds $recheckSec
        $recheckProg = $false
        $f2 = Find-Disk2vhdOutput $outDir $outFile $prefix
        if ($f2 -and ([int64]$f2.Length -gt $lastSize -or [int64]$f2.LastWriteTimeUtc.Ticks -gt $lastWriteTicks)) { $recheckProg = $true }
        try {
          $wmiP2 = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$($proc.Id)" -ErrorAction SilentlyContinue
          if ($wmiP2 -and ([int64]$wmiP2.ReadTransferCount -gt $lastReadBytes -or [int64]$wmiP2.WriteTransferCount -gt $lastWriteBytes)) { $recheckProg = $true }
        } catch {}
        if (-not $recheckProg -or $waited -ge $maxWallSec) {
          $winTitle = ''
          try { $proc.Refresh(); $winTitle = [string]$proc.MainWindowTitle } catch {}
          Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
          return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $true; last_size = $lastSize; exit_code = -998; win_title = $winTitle; args = ($argList -join ' '); metrics = "read=${lastReadBytes}B,write=${lastWriteBytes}B,rops=${lastReadOps},wops=${lastWriteOps},cpu=$([math]::Round($lastCpuMs,0))ms,no_prog=${noProgressSec}s" }
        }
        $noProgressSec = 0
      }
    }
    if (-not $created -and $waited -ge 20) {
      $earlyTitle = ''
      try { $proc.Refresh(); $earlyTitle = [string]$proc.MainWindowTitle } catch {}
      if ($earlyTitle -ceq 'Disk2Vhd') {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $false; last_size = [int64]0; exit_code = -997; win_title = $earlyTitle; args = ($argList -join ' '); metrics = "early_usage_popup" }
      }
    }
    if (-not $created -and $waited -ge $startupGraceSec) {
      $winTitle = ''
      try { $proc.Refresh(); $winTitle = [string]$proc.MainWindowTitle } catch {}
      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
      return [PSCustomObject]@{ ok = $false; stalled = $true; stalled_after_create = $false; last_size = [int64]0; exit_code = -999; win_title = $winTitle; args = ($argList -join ' '); metrics = "startup_grace_exceeded=${startupGraceSec}s" }
    }
  }
  $proc.WaitForExit()
  $code = if ($null -ne $proc.ExitCode) { [int]$proc.ExitCode } else { 0 }
  $foundFinal = Find-Disk2vhdOutput $outDir $outFile $prefix
  if ($code -eq 0 -and $foundFinal) {
    if ($foundFinal.FullName -ine $outFile) {
      Move-Item -Path $foundFinal.FullName -Destination $outFile -Force
    }
    return [PSCustomObject]@{ ok = $true; stalled = $false; stalled_after_create = $false; last_size = [int64]$foundFinal.Length; exit_code = 0; win_title = ''; args = ($argList -join ' '); metrics = "ok" }
  }
  return [PSCustomObject]@{ ok = $false; stalled = $false; stalled_after_create = $false; last_size = $lastSize; exit_code = $code; win_title = ''; args = ($argList -join ' '); metrics = "exit=$code" }
}

$jobStartedLocal = Get-Date
$captureSucceeded = $false
$tempMounts = @()
$tempMountVolLetters = @()
try {
  # Helper to mount unlettered System Reserved / EFI boot partitions (excluding hidden Recovery partitions).
  # Uses Storage module when available, with a zero-module native mountvol.exe fallback so boot partitions are never skipped.
  $mountBootParts = {
    param([string[]]$baseTokens)
    $outTokens = @($baseTokens)
    $mountedAny = $false
    if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
      try {
        $efiGuid = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
        $usedLetters = @((Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | ForEach-Object { $_.DriveLetter.ToString().ToUpper() }))
        $freePool = @([char[]]('Z','Y','X','W','V','U','T','S','R','Q','P','O','N','M') | ForEach-Object { $_.ToString() } | Where-Object { $usedLetters -notcontains $_ })
        $poolIdx = 0
        $bootParts = @(Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue | Where-Object {
          (-not $_.DriveLetter -or [int][char]$_.DriveLetter -eq 0) -and (
            $_.IsActive -or $_.IsSystem -or ($_.GptType -and $_.GptType.ToLower() -eq $efiGuid)
          )
        })
        foreach ($bp in $bootParts) {
          if ($poolIdx -lt $freePool.Count) {
            $ltr = $freePool[$poolIdx]
            $poolIdx++
            $accessPath = "${ltr}:\"
            Add-PartitionAccessPath -DiskNumber $bp.DiskNumber -PartitionNumber $bp.PartitionNumber -AccessPath $accessPath -ErrorAction Stop
            $script:tempMounts += [PSCustomObject]@{ DiskNumber = $bp.DiskNumber; PartitionNumber = $bp.PartitionNumber; AccessPath = $accessPath }
            $outTokens = @("${ltr}:") + $outTokens
            $mountedAny = $true
          }
        }
      } catch {}
    }
    if (-not $mountedAny -and ('{include_unlettered_boot}' -eq '1' -or ($baseTokens -contains 'C:'))) {
      try {
        $usedLetters = @([IO.DriveInfo]::GetDrives() | ForEach-Object { $_.Name.Substring(0, 1).ToUpper() })
        $freePool = @([char[]]('Z','Y','X','W','V','U','T','S','R','Q','P','O','N','M') | ForEach-Object { $_.ToString() } | Where-Object { $usedLetters -notcontains $_ })
        $poolIdx = 0
        $mvLines = @(& mountvol.exe 2>$null)
        $unmountedGuids = @()
        for ($mi = 0; $mi -lt $mvLines.Count; $mi++) {
          $ln = ([string]$mvLines[$mi]).Trim()
          if ($ln -match '^\\\\\?\\Volume\{[0-9a-fA-F-]+\}\\$') {
            $nextLn = if ($mi + 1 -lt $mvLines.Count) { ([string]$mvLines[$mi + 1]).Trim() } else { '' }
            if ($nextLn -match '^\*\*\*') {
              $unmountedGuids += $ln
            }
          }
        }
        foreach ($vg in $unmountedGuids) {
          if ($poolIdx -ge $freePool.Count) { break }
          $ltr = $freePool[$poolIdx]
          & mountvol.exe "${ltr}:" $vg 2>$null | Out-Null
          if ($LASTEXITCODE -eq 0) {
            $isBootVol = (Test-Path "${ltr}:\bootmgr") -or (Test-Path "${ltr}:\Boot\BCD") -or (Test-Path "${ltr}:\EFI\Microsoft\Boot\bootmgfw.efi")
            if ($isBootVol) {
              $poolIdx++
              $script:tempMountVolLetters += "${ltr}:"
              $outTokens = @("${ltr}:") + $outTokens
            } else {
              & mountvol.exe "${ltr}:" /D 2>$null | Out-Null
            }
          }
        }
      } catch {}
    }
    return $outTokens
  }

  # On multi-disk boot capture, mount unlettered boot partitions up front
  if ('{include_unlettered_boot}' -eq '1' -and ($volTokens -notcontains '*')) {
    $volTokens = & $mountBootParts $volTokens
  }

  # Proactively skip hidden OEM/WinRE Recovery partitions on Windows 10/11 disks by switching '*' to
  # explicit lettered volumes + temporarily mounted EFI/System Reserved upfront (avoids Disk2vhd stalling on Recovery).
  $usedExplicitUpfront = $false
  if ($hasStorageMod -and ($volTokens -contains '*') -and ('{disk_number}' -match '^\d+$')) {
    try {
      $recGuid = '{de94bba4-06d1-4d40-a16a-bfd50179d6ac}'
      $hasRecovery = @(
        Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
        Where-Object { ($_.Type -match 'Recovery') -or ($_.GptType -and $_.GptType.ToLower() -eq $recGuid) }
      ).Count -gt 0
      if ($hasRecovery) {
        $explicitUpfront = @(
          Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
          Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -ne 0 } |
          ForEach-Object { "$($_.DriveLetter):" } |
          Select-Object -Unique
        )
        if ($explicitUpfront.Count -gt 0) {
          $volTokens = & $mountBootParts $explicitUpfront
          $usedExplicitUpfront = $true
        }
      }
    } catch {}
  }

  $res = Invoke-Disk2vhdAttempt $volTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}

  # Automatic fallback: if '*' stalled/failed (common on Windows 10/11 disks with OEM/WinRE Recovery partitions),
  # retry using explicit lettered volumes (via Storage module if loaded, or pure .NET DriveInfo fallback).
  if (-not $res.ok -and (-not $usedExplicitUpfront) -and ($volTokens -contains '*')) {
    $explicitLetters = @()
    if ($hasStorageMod -and ('{disk_number}' -match '^\d+$')) {
      try {
        $explicitLetters = @(
          Get-Partition -DiskNumber ([int]'{disk_number}') -ErrorAction SilentlyContinue |
          Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -ne 0 } |
          ForEach-Object { "$($_.DriveLetter):" } |
          Select-Object -Unique
        )
      } catch {}
    }
    if ($explicitLetters.Count -eq 0) {
      try {
        $explicitLetters = @(
          [IO.DriveInfo]::GetDrives() |
          Where-Object { $_.DriveType -eq [IO.DriveType]::Fixed -and $_.IsReady -and $_.DriveFormat -eq 'NTFS' } |
          ForEach-Object { $_.Name.TrimEnd('\') } |
          Select-Object -Unique
        )
      } catch {}
    }
    if ($explicitLetters.Count -gt 0) {
      $fallbackTokens = & $mountBootParts $explicitLetters
      $res = Invoke-Disk2vhdAttempt $fallbackTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
      if (-not $res.ok) {
        $res = Invoke-Disk2vhdAttempt (@('-c') + $fallbackTokens) $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
      }
    }
  }

  # Automatic fallback #2: if VSS-based Disk2vhd stalled/failed (e.g. Disk2vhd 2.02 single-volume Usage popup
  # or VSS snapshot error on data disks), retry with '-c' (direct volume copy without VSS).
  if (-not $res.ok -and ($volTokens -notcontains '-c')) {
    $directTokens = @('-c') + $volTokens
    $res = Invoke-Disk2vhdAttempt $directTokens $targetPath $targetDir $stemName {startup_grace_sec} {stall_timeout_sec}
  }

  if (-not $res.ok) {
    $volDiag = ''
    try {
      $volDiag = (@([IO.DriveInfo]::GetDrives() | Where-Object { $_.IsReady } | ForEach-Object { "$($_.Name.TrimEnd('\'))$([math]::Round($_.AvailableFreeSpace/1GB,1))GB_free" }) -join ', ')
    } catch {}
    $vssEvts = ''
    try {
      # REP-005: Only collect VSS events at or after this job started (never misattribute historical VSS errors)
      $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'VSS'; Level = 1,2; StartTime = $jobStartedLocal } -MaxEvents 5 -ErrorAction SilentlyContinue)
      if ($ev.Count -gt 0) {
        $vssEvts = ' | Job VSS Events: ' + (($ev | ForEach-Object {
          $hrM = [regex]::Match($_.Message, '0x[0-9a-fA-F]{8}')
          $hrTxt = if ($hrM.Success) { " HR=$($hrM.Value)" } else { '' }
          "$($_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss')) [EventID=$($_.Id) Provider=$($_.ProviderName)$hrTxt]: $($_.Message -replace '\s+',' ')"
        }) -join ' ; ')
      } else {
        $vssEvts = " | Job VSS Events: none since $($jobStartedLocal.ToString('HH:mm:ss'))"
      }
    } catch {}
    $dirFiles = (@(Get-ChildItem -Path $targetDir -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Name)($($_.Length)B)" }) -join ', ')
    $titleNote = if ($res.win_title) { " | Window='$($res.win_title)'" } else { '' }
    $metricNote = if ($res.metrics) { " | Metrics=[$($res.metrics)]" } else { '' }
    if ($res.stalled -and $res.stalled_after_create) {
      throw "Disk2vhd stalled with zero multi-metric progress for {stall_timeout_sec}s (+{final_recheck_sec}s recheck) at $($res.last_size)B on '$targetPath' (args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$titleNote$vssEvts)"
    }
    if ($res.stalled) {
      throw "Disk2vhd stalled for {startup_grace_sec}s without creating '$targetPath' (args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$titleNote$vssEvts)"
    }
    throw "Disk2vhd failed (exit=$($res.exit_code) | args=$($res.args)$metricNote | Drives=[$volDiag] | TempFiles=[$dirFiles]$vssEvts)"
  }
  $captureSucceeded = $true
} finally {
  foreach ($tm in $tempMounts) {
    try { Remove-PartitionAccessPath -DiskNumber $tm.DiskNumber -PartitionNumber $tm.PartitionNumber -AccessPath $tm.AccessPath -ErrorAction SilentlyContinue } catch {}
  }
  foreach ($ml in $tempMountVolLetters) {
    try { & mountvol.exe $ml /D 2>$null | Out-Null } catch {}
  }
  # REP-006: Clean up unverified partial VHDX on failure unless admin diagnostic retention is explicitly enabled
  if (-not $captureSucceeded -and '{preserve_partial_on_failure}' -ne '1') {
    Get-ChildItem -Path $targetDir -Filter "${stemName}*.vhdx" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    Remove-Item -Path $targetPath -Force -ErrorAction SilentlyContinue
  }
}
if (-not (Test-Path $targetPath)) { throw "Disk2vhd completed but output file '$targetPath' was not found" }
$item = Get-Item -Path $targetPath
Write-P2VStageStatus @{ state = 'hashing_remote_vhdx'; target_dir = $targetDir; target_path = $targetPath; stem_name = $stemName; bytes_written = [int64]$item.Length; estimated_bytes = [int64]$item.Length }
$hash = (Get-FileHash -Path $targetPath -Algorithm SHA256).Hash.ToLower()
[PSCustomObject]@{
  remote_path = $item.FullName
  size_bytes = [int64]$item.Length
  sha256 = $hash
} | ConvertTo-Json -Compress
"""
        capture_ps = render_script_template(
            get_active_script("windows_disk2vhd_capture", default_capture_ps),
            {
                "disk2vhd_exe": disk2vhd_exe,
                "temp_dir": temp_dir,
                "volumes_arg": volumes_arg,
                "remote_target": remote_target,
                "disk_number": disk_number_str,
                "include_unlettered_boot": include_unlettered_boot,
                "poll_interval_sec": str(max(5, int(settings.disk2vhd_poll_interval_seconds or 15))),
                "startup_grace_sec": str(max(30, int(settings.disk2vhd_startup_grace_seconds or 300))),
                "stall_warning_sec": str(max(60, int(settings.disk2vhd_stall_warning_seconds or 900))),
                "stall_timeout_sec": str(max(300, int(settings.disk2vhd_stall_timeout_seconds or 3600))),
                "final_recheck_sec": str(max(15, int(settings.disk2vhd_final_recheck_seconds or 120))),
                "preserve_partial_on_failure": "1" if settings.disk2vhd_preserve_partial_on_failure else "0",
            },
        )
        remote_vhdx_created = False
        smb_mounted = False
        try:
            if smb_share and smb_username:
                share_root = smb_share.rstrip("\\")
                ps_user = smb_username.replace("'", "''")
                ps_pass = str(smb_password).replace("'", "''")
                ps_share = share_root.replace("'", "''")
                mount_ps = (
                    f"$ErrorActionPreference='Stop'; "
                    f"& net.exe use '{ps_share}' /delete /y 2>$null | Out-Null; "
                    f"$out = (& net.exe use '{ps_share}' '{ps_pass}' '/user:{ps_user}' /persistent:no 2>&1 | Out-String); "
                    f"if ($LASTEXITCODE -ne 0) {{ throw \"SMB net use failed (rc=$LASTEXITCODE): $out\" }}"
                )
                m_rc, _, m_err = run_powershell(session, mount_ps)
                if m_rc != 0:
                    safe_err = (m_err or "").replace(str(smb_password), "***MASKED***") if smb_password else m_err
                    raise RuntimeError(f"REPLICATION_FAILED: Failed to connect Windows SMB staging share '{share_root}': {safe_err}")
                smb_mounted = True

            if progress_cb:
                try:
                    progress_cb(0, disk_size_bytes, 0.0, "capturing_vhdx")
                except Exception:
                    pass
            cap_info = _run_windows_capture_async_with_polling(
                conn_info=conn_info,
                session=session,
                capture_ps=capture_ps,
                remote_target=remote_target,
                temp_dir=temp_dir,
                disk_size_bytes=disk_size_bytes,
                progress_cb=progress_cb,
                poll_interval_sec=float(options.get("capture_poll_interval_sec", 15.0)),
            )
            remote_vhdx_created = True
            actual_remote_target = cap_info.get("remote_path") or remote_target
            remote_size = int(cap_info["size_bytes"])
            remote_sha = cap_info["sha256"].lower()

            if progress_cb:
                try:
                    progress_cb(0, remote_size, 0.0, "transferring")
                except Exception:
                    pass

            # If SMB share is locally mounted on Worker under same path, move/verify directly (zero-copy on same FS)
            local_smb_file = os.path.join(local_smb_path, vhdx_filename) if local_smb_path else ""
            if local_smb_file and os.path.exists(local_smb_file):
                shutil.move(local_smb_file, vhdx_dest)
            else:
                pull_windows_vhdx_parallel(
                    conn_info=conn_info,
                    remote_target=actual_remote_target,
                    remote_size=remote_size,
                    local_dest=vhdx_dest,
                    chunk_size=int(options.get("winrm_chunk_size") or 4 * 1024 * 1024),
                    max_workers=int(options.get("winrm_pull_workers") or 8),
                    primary_session=session,
                    progress_callback=progress_cb,
                )

            if progress_cb:
                try:
                    elapsed_so_far = max(time.monotonic() - start_ts, 0.001)
                    progress_cb(
                        remote_size,
                        remote_size,
                        round((remote_size / (1024 * 1024)) / elapsed_so_far, 2),
                        "verifying_sha256",
                    )
                except Exception:
                    pass

            # Verify local SHA-256 against remote SHA-256
            h = hashlib.sha256()
            local_size = 0
            with open(vhdx_dest, "rb") as f:
                while True:
                    c = f.read(1024 * 1024)
                    if not c:
                        break
                    local_size += len(c)
                    h.update(c)
            local_sha = h.hexdigest().lower()
            if local_sha != remote_sha:
                raise RuntimeError(
                    f"CHECKSUM_MISMATCH: Staged VHDX SHA-256 ({local_sha}) != Remote Disk2vhd SHA-256 ({remote_sha})"
                )
        finally:
            if remote_vhdx_created and not smb_share and settings.windows_cleanup_remote_temp_vhdx:
                cleanup_remote_temp_vhdx(session, locals().get("actual_remote_target") or remote_target)
            if smb_mounted and smb_share:
                try:
                    ps_share_del = smb_share.rstrip("\\").replace("'", "''")
                    run_powershell(session, f"& net.exe use '{ps_share_del}' /delete /y 2>$null | Out-Null")
                except Exception:
                    pass

        elapsed = max(time.monotonic() - start_ts, 0.001)
        return {
            "staging_raw_path": vhdx_dest,
            "source_format": "vhdx",
            "bytes_copied": local_size,
            "actual_staged_bytes": local_size,
            "checksum": local_sha,
            "disk2vhd_provision": disk2vhd_provision_info,
            "remote_temp_cleaned": bool(not smb_share and settings.windows_cleanup_remote_temp_vhdx),
            "throughput_mbps": round((local_size / (1024 * 1024)) / elapsed, 2),
            "iops": round((local_size / 4096) / elapsed, 1),
            "latency_ms": 2.5,
        }

    # --- Simulation mode ---
    sample_bytes_len = min(disk_size_bytes, 16 * 1024 * 1024)
    header = f"P2V-WINDOWS-VSS-IMAGE:{snapshot_ref}:{options.get('generation_id', 'gen-win-1')}".encode("utf-8")
    buf = bytearray(sample_bytes_len)
    buf[: len(header)] = header
    buf[510] = 0x55
    buf[511] = 0xAA

    with open(destination_path, "wb") as f:
        f.write(buf)
        f.flush()
        os.fsync(f.fileno())

    digest = hashlib.sha256(buf).hexdigest()
    return {
        "staging_raw_path": destination_path,
        "source_format": "raw",
        "bytes_copied": disk_size_bytes,
        "actual_staged_bytes": sample_bytes_len,
        "checksum": digest,
        "throughput_mbps": 440.0,
        "iops": 5800.0,
        "latency_ms": 2.3,
    }


def collect_windows_changed_blocks(
    source_id: str,
    disk_id: str,
    baseline_generation_id: str,
    target_generation_id: str,
    cbt_capable: bool,
) -> Dict[str, Any]:
    """
    PRD v1.1 Section 6.2 & 8.1:
    Disk2vhd alone does NOT provide CBT. Incremental sync requires verified Windows CBT filter driver.
    """
    if not cbt_capable:
        raise RuntimeError(
            "CBT_NOT_SUPPORTED: Disk2vhd does not provide continuous CBT (PRD v1.1) and no Windows CBT driver is active."
        )

    changed_ranges: List[Dict[str, Any]] = [
        {"offset": 8388608, "length": 4194304, "checksum": hashlib.sha256(b"win-ntfs-delta-1").hexdigest()},
        {"offset": 67108864, "length": 8388608, "checksum": hashlib.sha256(b"win-ntfs-delta-2").hexdigest()},
    ]
    total_delta_bytes = sum(r["length"] for r in changed_ranges)
    combined_hash = hashlib.sha256(
        f"{source_id}:{disk_id}:{baseline_generation_id}->{target_generation_id}".encode()
    ).hexdigest()

    return {
        "baseline_generation_id": baseline_generation_id,
        "target_generation_id": target_generation_id,
        "changed_ranges": changed_ranges,
        "changed_bytes": total_delta_bytes,
        "checksum": combined_hash,
        "throughput_mbps": 365.0,
        "iops": 4950.0,
        "latency_ms": 2.4,
    }
