import base64
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.config import settings
from app.worker.adapters.windows import winrm_client
from app.worker.adapters.windows.winrm_client import (
    POLICY_BLOCKED_ERROR_CODE,
    PowerShellExecutionPolicyError,
    WindowsPowerShellExecutor,
    build_powershell_file_command,
    is_poc_bypass_enabled,
    is_powershell_policy_error,
    open_winrm_session,
    parse_vss_writers,
    run_powershell,
)
from app.worker.orchestrator import classify_error_retryable, get_error_remediation


def _make_large_script(marker: str = "DISCOVERY_OK") -> str:
    """Create a high-entropy script large enough (>2500 chars even after gzip) to trigger chunked Base64 temp .ps1 execution."""
    import hashlib

    lines = [
        f"$v{i} = '{hashlib.sha256(f'{marker}-{i}'.encode()).hexdigest()}'"
        for i in range(120)
    ]
    lines.append(f"Write-Output '{marker}'")
    return "\n".join(lines)


class _FakeWinRMSession:
    def __init__(self, responses=None, fail_on_call=None):
        self.calls = []
        self._responses = list(responses or [])
        self._fail_on_call = fail_on_call

    def run_ps(self, script: str):
        call_idx = len(self.calls)
        self.calls.append(script)
        if self._fail_on_call is not None and call_idx == self._fail_on_call:
            raise RuntimeError("Simulated WinRM transport interruption during chunk upload")
        if self._responses:
            return self._responses.pop(0)
        return SimpleNamespace(status_code=0, std_out=b"OK\n", std_err=b"")


def test_strict_mode_is_default_and_never_uses_bypass_or_set_execution_policy(monkeypatch):
    monkeypatch.setattr(settings, "windows_powershell_policy_mode", "strict")
    monkeypatch.setattr(settings, "windows_powershell_poc_bypass_approved", False)

    assert is_poc_bypass_enabled() is False
    cmd = build_powershell_file_command("$s")
    assert cmd == "powershell.exe -NoLogo -NoProfile -NonInteractive -File $s"
    assert "-ExecutionPolicy" not in cmd
    assert "Bypass" not in cmd
    assert "Set-ExecutionPolicy" not in cmd


def test_poc_bypass_requires_both_mode_and_explicit_approval(monkeypatch):
    # Mode alone without explicit approval must NOT enable Bypass
    monkeypatch.setattr(settings, "windows_powershell_policy_mode", "poc_bypass")
    monkeypatch.setattr(settings, "windows_powershell_poc_bypass_approved", False)
    assert is_poc_bypass_enabled() is False
    assert "-ExecutionPolicy" not in build_powershell_file_command("$s")

    # Explicit approval + poc_bypass enables process-scoped Bypass only
    monkeypatch.setattr(settings, "windows_powershell_poc_bypass_approved", True)
    assert is_poc_bypass_enabled() is True
    cmd = build_powershell_file_command("$s")
    assert cmd == "powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $s"
    assert "Set-ExecutionPolicy" not in cmd


@pytest.mark.parametrize(
    "policy_name,stderr_text",
    [
        (
            "Restricted",
            "PSSecurityException: running scripts is disabled on this system. FullyQualifiedErrorId : UnauthorizedAccess",
        ),
        (
            "AllSigned",
            "PSSecurityException: File C:\\Users\\Admin\\AppData\\Local\\Temp\\p2v_abc.ps1 is not digitally signed. UnauthorizedAccess",
        ),
        (
            "GroupPolicy_MachinePolicy",
            "Windows PowerShell updated your execution policy unsuccessfully because it is overridden by MachinePolicy. PSSecurityException",
        ),
        (
            "AppLocker_WDAC",
            "Cannot invoke script under ConstrainedLanguage / AppLocker Application Control policy.",
        ),
        (
            "Korean_Restricted",
            "이 시스템에서 스크립트를 실행할 수 없으므로 p2v_test.ps1 파일을 로드할 수 없습니다. PSSecurityException",
        ),
    ],
)
def test_policy_blocks_classified_as_non_retryable_source_powershell_policy_blocked(policy_name, stderr_text):
    assert is_powershell_policy_error(stderr_text) is True

    fake_sess = _FakeWinRMSession(
        responses=[SimpleNamespace(status_code=1, std_out=b"", std_err=stderr_text.encode("utf-8"))]
    )
    executor = WindowsPowerShellExecutor(policy_mode="strict", poc_approved=False)

    with pytest.raises(PowerShellExecutionPolicyError) as exc_info:
        executor.execute(fake_sess, "Write-Output 'probe'")

    err_msg = str(exc_info.value)
    assert POLICY_BLOCKED_ERROR_CODE in err_msg
    assert classify_error_retryable(err_msg) is False
    assert "PowerShell" in get_error_remediation(err_msg)


def test_chunked_execution_replaces_bare_ampersand_propagates_exit_code_and_cleans_temp_files():
    large_script = _make_large_script("한글서버_OK")
    fake_sess = _FakeWinRMSession()
    executor = WindowsPowerShellExecutor(policy_mode="strict", poc_approved=False)

    rc, out, err = executor.execute(fake_sess, large_script)
    assert rc == 0
    assert out == "OK"
    assert err == ""

    exec_cmd = fake_sess.calls[-1]
    # Must NOT execute via bare `& $s`
    assert "& $s" not in exec_cmd
    # Must invoke powershell.exe with NoLogo, NoProfile, NonInteractive, -File $s
    assert "& powershell.exe -NoLogo -NoProfile -NonInteractive -File $s" in exec_cmd
    # Must never modify LocalMachine / CurrentUser execution policy
    assert "Set-ExecutionPolicy" not in exec_cmd
    # Must capture exact LASTEXITCODE and exit with it
    assert "$exitCode = if ($null -ne $LASTEXITCODE)" in exec_cmd
    assert "exit $exitCode" in exec_cmd
    # Must always delete temp .b64 and .ps1 in finally block
    assert "finally { Remove-Item -Force -ErrorAction SilentlyContinue $b,$s}" in exec_cmd

    # Verify uploaded Base64 chunks decode to UTF-8 BOM + original Korean script
    chunk_parts = []
    for c in fake_sess.calls[1:-1]:
        if "Add-Content" in c:
            chunk_parts.append(c.split("-Value '", 1)[1].split("'", 1)[0])
    decoded = base64.b64decode("".join(chunk_parts))
    assert decoded.startswith(b"\xef\xbb\xbf")
    assert "한글서버_OK" in decoded.decode("utf-8-sig")


def test_chunked_execution_cleans_temp_files_on_upload_failure():
    large_script = _make_large_script("FAIL_CLEANUP")
    fake_sess = _FakeWinRMSession(fail_on_call=2)
    executor = WindowsPowerShellExecutor(policy_mode="strict", poc_approved=False)

    with pytest.raises(RuntimeError, match="SOURCE_CONNECTION_FAILED"):
        executor.execute(fake_sess, large_script)

    # Last call after failure must be cleanup of .b64 and .ps1
    assert any("Remove-Item -Force -ErrorAction SilentlyContinue" in c and ".ps1" in c for c in fake_sess.calls)


def test_exact_non_zero_exit_code_propagation_and_korean_cp949_decoding():
    korean_hostname = "운영-윈도우-서버01"
    fake_sess = _FakeWinRMSession(
        responses=[
            SimpleNamespace(
                status_code=42,
                std_out=korean_hostname.encode("cp949"),
                std_err="일반 오류 메시지".encode("cp949"),
            )
        ]
    )
    rc, out, err = run_powershell(fake_sess, "exit 42", policy_mode="strict", poc_approved=False)
    assert rc == 42
    assert out == korean_hostname
    assert err == "일반 오류 메시지"


@pytest.mark.parametrize(
    "port,expected_scheme,username",
    [
        (5985, "http", r"MicrosoftAccount\ops@example.com"),
        (15985, "http", r".\Administrator"),
        (5986, "https", r"CORP\svc_p2v"),
    ],
)
def test_winrm_session_http_5985_ntlm_encryption_https_5986_and_account_types(monkeypatch, port, expected_scheme, username):
    captured = {}

    def _fake_create(endpoint, user, pwd, transport):
        captured.update({"endpoint": endpoint, "username": user, "password": pwd, "transport": transport})
        return SimpleNamespace(url=endpoint, protocol=MagicMock())

    monkeypatch.setattr(winrm_client, "_create_winrm_session", _fake_create)
    sess = open_winrm_session(
        {
            "address": "10.10.20.30",
            "port": port,
            "username": username,
            "decrypted_secret": "Secret!123",
            "auth_type": "winrm_ntlm",
        }
    )
    assert captured["endpoint"] == f"{expected_scheme}://10.10.20.30:{port}/wsman"
    assert captured["username"] == username
    assert captured["transport"] == "ntlm"
    assert sess._glidestack_meta["scheme"] == expected_scheme


def test_vss_writer_parser_and_replication_runner_uses_common_policy_builder(monkeypatch):
    sample_vss = """
Writer name: 'System Writer'
   Writer Id: {e8132975-6f93-4464-a53e-1050253ae220}
   State: [1] Stable
   Last error: No error
Writer name: 'NTDS'
   Writer Id: {b2014c9e-8711-4c5c-a5a9-3cf384484757}
   State: [1] Stable
   Last error: No error
"""
    writers = parse_vss_writers(sample_vss)
    assert len(writers) == 2
    assert writers[0]["name"] == "System Writer"
    assert writers[0]["state"] == "[1] Stable"

    # Verify detached Disk2vhd runner in replication.py uses build_powershell_file_command (no hardcoded Bypass)
    from pathlib import Path

    rep_text = (
        Path(__file__).resolve().parents[1] / "app" / "worker" / "adapters" / "windows" / "replication.py"
    ).read_text(encoding="utf-8")
    assert "build_powershell_file_command(" in rep_text
    assert "-ExecutionPolicy Bypass -File" not in rep_text


def test_async_disk2vhd_early_exit_at_starting_classifies_restricted_policy_block(monkeypatch):
    """Verify detached Disk2vhd runner exiting at state=starting on Restricted host raises SOURCE_POWERSHELL_POLICY_BLOCKED."""
    import json
    from app.worker.adapters.windows import replication as win_rep

    monkeypatch.setattr(settings, "windows_powershell_policy_mode", "strict")
    monkeypatch.setattr(settings, "windows_powershell_poc_bypass_approved", False)

    calls = []

    def _fake_run_ps(sess, script):
        calls.append(script)
        if "Win32_Process" in script:
            return 0, json.dumps({
                "mode": "async_launched",
                "pid": 16196,
                "status_file": r"C:\Temp\p2v_status.json",
                "script_file": r"C:\Temp\p2v_cap.ps1",
                "runner_file": r"C:\Temp\p2v_run.ps1",
                "target_dir": r"C:\P2VTemp",
                "target_path": r"C:\P2VTemp\000001.partial.vhdx",
                "stem_name": "000001.partial",
            }), ""
        if "Get-ExecutionPolicy" in script:
            return 0, "Restricted", ""
        if "Remove-Item" in script:
            return 0, "", ""
        # Poll response: process exited immediately at state=starting, size=0
        return 0, json.dumps({
            "alive": False,
            "disk2vhd_alive": False,
            "file_size_bytes": 0,
            "status": {"state": "starting", "bytes_written": 0},
        }), ""

    monkeypatch.setattr(win_rep, "run_powershell", _fake_run_ps)

    with pytest.raises(PowerShellExecutionPolicyError) as exc_info:
        win_rep._run_windows_capture_async_with_polling(
            conn_info={},
            session=MagicMock(),
            capture_ps="Write-Output 'test'",
            remote_target=r"C:\P2VTemp\000001.partial.vhdx",
            temp_dir=r"C:\P2VTemp",
            disk_size_bytes=10 * 1024 ** 3,
            poll_interval_sec=0,
        )

    msg = str(exc_info.value)
    assert POLICY_BLOCKED_ERROR_CODE in msg
    assert "Restricted" in msg
    assert classify_error_retryable(msg) is False

