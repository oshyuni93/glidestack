import base64
import gzip
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings

POLICY_BLOCKED_ERROR_CODE = "SOURCE_POWERSHELL_POLICY_BLOCKED"

_POLICY_ERROR_MARKERS = (
    "pssecurityexception",
    "unauthorizedaccess",
    "running scripts is disabled on this system",
    "cannot be loaded because running scripts is disabled",
    "is not digitally signed",
    "executionpolicy",
    "execution policy",
    "applocker",
    "constrainedlanguage",
    "application control policy",
    "wdac",
    "이 시스템에서 스크립트를 실행할 수 없으므로",
    "디지털 서명되지 않았습니다",
)


class PowerShellExecutionPolicyError(RuntimeError):
    """Non-retryable error raised when Windows PowerShell ExecutionPolicy / GPO / AppLocker / WDAC blocks execution."""

    error_code = POLICY_BLOCKED_ERROR_CODE

    def __init__(self, detail: str, exit_code: int = 1, stderr: str = ""):
        self.exit_code = int(exit_code)
        self.stderr = stderr
        msg = detail if POLICY_BLOCKED_ERROR_CODE in detail else f"{POLICY_BLOCKED_ERROR_CODE}: {detail}"
        super().__init__(msg)


def is_powershell_policy_error(stderr: str, stdout: str = "") -> bool:
    """Detect PSSecurityException / UnauthorizedAccess / AppLocker / WDAC / GPO script policy blocks."""
    combined = f"{stderr or ''}\n{stdout or ''}".lower()
    if not combined.strip():
        return False
    return any(marker in combined for marker in _POLICY_ERROR_MARKERS)


def is_poc_bypass_enabled(
    policy_mode: Optional[str] = None,
    poc_approved: Optional[bool] = None,
) -> bool:
    """
    Process-scoped `-ExecutionPolicy Bypass` is permitted ONLY when:
      1. `windows_powershell_policy_mode == 'poc_bypass'`, AND
      2. `windows_powershell_poc_bypass_approved is True`.
    In default production (`strict`) mode, returns False so organization ExecutionPolicy
    and signed scripts are strictly enforced without modifying MachinePolicy/UserPolicy/LocalMachine/CurrentUser.
    """
    mode = (policy_mode if policy_mode is not None else settings.windows_powershell_policy_mode or "strict").strip().lower()
    approved = bool(poc_approved if poc_approved is not None else settings.windows_powershell_poc_bypass_approved)
    return mode == "poc_bypass" and approved


def build_powershell_file_command(
    script_path_expr: str,
    *,
    policy_mode: Optional[str] = None,
    poc_approved: Optional[bool] = None,
) -> str:
    """
    Build a hardened `powershell.exe` command string for executing a `.ps1` file:
      - Always applies `-NoLogo -NoProfile -NonInteractive`
      - Production (`strict`): honors host ExecutionPolicy & signed scripts (no `-ExecutionPolicy Bypass`)
      - Approved PoC (`poc_bypass` + approved=True): applies process-scoped `-ExecutionPolicy Bypass`
      - Never mutates LocalMachine / CurrentUser / MachinePolicy / UserPolicy / AppLocker / WDAC.
    """
    parts = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive"]
    if is_poc_bypass_enabled(policy_mode=policy_mode, poc_approved=poc_approved):
        parts.extend(["-ExecutionPolicy", "Bypass"])
    parts.extend(["-File", script_path_expr])
    return " ".join(parts)


def _decode_winrm_bytes(raw: Optional[bytes]) -> str:
    """Decode WinRM stdout/stderr preserving UTF-8 and Korean CP949/EUC-KR fallback."""
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _create_winrm_session(endpoint: str, username: str, password: str, transport: str):
    import winrm

    # message_encryption='auto' ensures NTLM message encryption over HTTP 5985 while working seamlessly over HTTPS 5986
    return winrm.Session(
        endpoint,
        auth=(username, password),
        transport=transport,
        message_encryption="auto",
        server_cert_validation="ignore",
        read_timeout_sec=120,
        operation_timeout_sec=90,
    )


def open_winrm_session(connection_info: Dict[str, Any]):
    """
    Open a pywinrm Session over HTTPS (5986) or HTTP (5985 / port-forwarded *5985)
    for Agentless Windows operations, supporting LocalAccount, Domain, and MicrosoftAccount
    with NTLM message encryption and transparent HTTPS->HTTP fallback metadata.
    """
    address = connection_info.get("address")
    if not address:
        raise RuntimeError("SOURCE_CONNECTION_FAILED: Missing Windows source server address")

    port = int(connection_info.get("port", 5986))
    explicit_scheme = (connection_info.get("winrm_scheme") or "").strip().lower()
    if explicit_scheme in ("http", "https"):
        scheme = explicit_scheme
    elif port == 5985 or str(port).endswith("5985"):
        scheme = "http"
    else:
        scheme = "https"

    endpoint = f"{scheme}://{address}:{port}/wsman"
    username = connection_info.get("username") or "Administrator"
    password = connection_info.get("decrypted_secret") or ""
    auth_type = (connection_info.get("auth_type") or "winrm_ntlm").lower()

    transport = "ntlm"
    if "basic" in auth_type:
        transport = "basic"
    elif "credssp" in auth_type:
        transport = "credssp"
    elif "kerberos" in auth_type:
        transport = "kerberos"

    try:
        sess = _create_winrm_session(endpoint, username, password, transport)
        # Attach metadata so WindowsPowerShellExecutor can transparently fall back to HTTP if an HTTPS probe hits plain HTTP
        sess._glidestack_meta = {
            "address": address,
            "port": port,
            "scheme": scheme,
            "username": username,
            "password": password,
            "transport": transport,
        }
        return sess
    except Exception as exc:
        raise RuntimeError(
            f"SOURCE_CONNECTION_FAILED: WinRM session initialization failed for {address}:{port}: {exc}"
        ) from exc


def _prepare_winrm_ps_payload(script: str) -> Tuple[str, str]:
    """
    pywinrm's `run_ps` passes `-EncodedCommand <base64(utf16le)>` through WinRS/cmd.exe,
    which fails with 'The command line is too long.' above ~8191 characters (~2900 raw chars).
    Automatically wrap longer scripts in an in-memory GZip+Base64 loader (single round-trip),
    or signal chunked temp-file execution if even the compressed loader exceeds the limit.
    """
    if len(script) <= 2200:
        return "direct", script
    gz_b64 = base64.b64encode(gzip.compress(script.encode("utf-8"))).decode("ascii")
    loader = (
        f"$b=[Convert]::FromBase64String('{gz_b64}');"
        "$ms=New-Object IO.MemoryStream(,$b);"
        "$gz=New-Object IO.Compression.GZipStream($ms,[IO.Compression.CompressionMode]::Decompress);"
        "$sr=New-Object IO.StreamReader($gz,[Text.Encoding]::UTF8);"
        "Invoke-Expression $sr.ReadToEnd()"
    )
    if len(loader) <= 2500:
        return "gzip", loader
    return "chunked", script


class WindowsPowerShellExecutor:
    """
    Common Windows PowerShell Executor for Connection Test, Discovery, Precheck,
    VSS Snapshot, Disk Inventory, Replication, Agent Deployment, and Cleanup.

    Key guarantees:
      - Preserves Base64 chunked transfer & temp .ps1 creation for large scripts (with UTF-8 BOM for Korean Windows).
      - Replaces bare `& $s` with `powershell.exe -NoLogo -NoProfile -NonInteractive [-ExecutionPolicy Bypass] -File $s`.
      - Honors organization ExecutionPolicy & signed scripts in production (`strict` mode).
      - Allows process-scoped `-ExecutionPolicy Bypass` ONLY in explicitly approved PoC mode (`poc_bypass` + approved=True).
      - Never modifies LocalMachine, CurrentUser, MachinePolicy, UserPolicy, AppLocker, or WDAC.
      - Propagates exact PowerShell exit codes and always removes temp `.b64` / `.ps1` files on success or failure.
      - Classifies PSSecurityException / UnauthorizedAccess / AppLocker / WDAC as non-retryable `SOURCE_POWERSHELL_POLICY_BLOCKED`.
    """

    def __init__(
        self,
        *,
        policy_mode: Optional[str] = None,
        poc_approved: Optional[bool] = None,
        chunk_size: int = 1800,
    ):
        self.policy_mode = policy_mode
        self.poc_approved = poc_approved
        self.chunk_size = max(512, int(chunk_size))

    def _build_chunked_exec_wrapper(self, tmp_name: str) -> str:
        ps_invoke = build_powershell_file_command(
            "$s",
            policy_mode=self.policy_mode,
            poc_approved=self.poc_approved,
        )
        return (
            f"$b=Join-Path $env:TEMP '{tmp_name}.b64';"
            f"$s=Join-Path $env:TEMP '{tmp_name}.ps1';"
            "[IO.File]::WriteAllBytes($s,[Convert]::FromBase64String((Get-Content -Raw $b)));"
            "$exitCode=0;"
            "try {"
            f" & {ps_invoke};"
            " $exitCode = if ($null -ne $LASTEXITCODE) { [int]$LASTEXITCODE } else { 0 }"
            "} catch {"
            " Write-Error $_;"
            " $exitCode = if ($LASTEXITCODE -and [int]$LASTEXITCODE -ne 0) { [int]$LASTEXITCODE } else { 1 }"
            "} finally {"
            " Remove-Item -Force -ErrorAction SilentlyContinue $b,$s"
            "};"
            "exit $exitCode"
        )

    def _exec_on_session(self, session, script: str):
        mode, payload = _prepare_winrm_ps_payload(script)
        if mode in ("direct", "gzip"):
            return session.run_ps(payload)

        # Very large scripts: upload UTF-8 (with BOM for Korean Windows PS 5.1) Base64 in safe chunks
        tmp_name = f"p2v_{uuid.uuid4().hex[:10]}"
        raw_bytes = b"\xef\xbb\xbf" + script.encode("utf-8")
        b64_full = base64.b64encode(raw_bytes).decode("ascii")
        session.run_ps(f"$p=Join-Path $env:TEMP '{tmp_name}.b64'; Set-Content -Path $p -Value '' -NoNewline")
        try:
            for i in range(0, len(b64_full), self.chunk_size):
                chunk = b64_full[i : i + self.chunk_size]
                session.run_ps(f"$p=Join-Path $env:TEMP '{tmp_name}.b64'; Add-Content -Path $p -Value '{chunk}' -NoNewline")
            exec_cmd = self._build_chunked_exec_wrapper(tmp_name)
            return session.run_ps(exec_cmd)
        except Exception:
            try:
                session.run_ps(
                    f"Remove-Item -Force -ErrorAction SilentlyContinue "
                    f"(Join-Path $env:TEMP '{tmp_name}.b64'),(Join-Path $env:TEMP '{tmp_name}.ps1')"
                )
            except Exception:
                pass
            raise

    def execute(self, session, script: str) -> Tuple[int, str, str]:
        """Execute PowerShell over WinRM, returning (exit_code, stdout, stderr) or raising classified errors."""
        try:
            res = self._exec_on_session(session, script)
            rc = int(res.status_code)
            stdout = _decode_winrm_bytes(res.std_out)
            stderr = _decode_winrm_bytes(res.std_err)
        except Exception as exc:
            err_text = str(exc)
            meta = getattr(session, "_glidestack_meta", None)
            if (
                meta
                and meta.get("scheme") == "https"
                and ("WRONG_VERSION_NUMBER" in err_text.upper() or "SSLError" in err_text)
            ):
                http_endpoint = f"http://{meta['address']}:{meta['port']}/wsman"
                try:
                    fallback_sess = _create_winrm_session(
                        http_endpoint,
                        meta["username"],
                        meta["password"],
                        meta["transport"],
                    )
                    res = self._exec_on_session(fallback_sess, script)
                    session.url = fallback_sess.url
                    session.protocol = fallback_sess.protocol
                    meta["scheme"] = "http"
                    rc = int(res.status_code)
                    stdout = _decode_winrm_bytes(res.std_out)
                    stderr = _decode_winrm_bytes(res.std_err)
                except Exception as fb_exc:
                    raise RuntimeError(
                        f"SOURCE_CONNECTION_FAILED: WinRM PowerShell execution error (HTTPS SSL mismatch & HTTP fallback failed on {meta['address']}:{meta['port']}): {fb_exc}"
                    ) from fb_exc
            else:
                raise RuntimeError(f"SOURCE_CONNECTION_FAILED: WinRM PowerShell execution error: {exc}") from exc

        if rc != 0 and is_powershell_policy_error(stderr, stdout):
            mode_note = (
                "poc_bypass (approved)"
                if is_poc_bypass_enabled(self.policy_mode, self.poc_approved)
                else "strict (organization policy enforced)"
            )
            detail = stderr or stdout or "PSSecurityException / UnauthorizedAccess"
            raise PowerShellExecutionPolicyError(
                f"{POLICY_BLOCKED_ERROR_CODE}: Windows PowerShell script execution blocked by host policy "
                f"(rc={rc}, mode={mode_note}): {detail}",
                exit_code=rc,
                stderr=stderr,
            )

        return rc, stdout, stderr


_DEFAULT_EXECUTOR = WindowsPowerShellExecutor()


def _exec_ps_on_session(session, script: str):
    """Backwards-compatible wrapper delegating to common WindowsPowerShellExecutor."""
    return _DEFAULT_EXECUTOR._exec_on_session(session, script)


def run_powershell(
    session,
    script: str,
    *,
    policy_mode: Optional[str] = None,
    poc_approved: Optional[bool] = None,
) -> Tuple[int, str, str]:
    """Execute a PowerShell script over WinRM via the common WindowsPowerShellExecutor."""
    if policy_mode is None and poc_approved is None:
        return _DEFAULT_EXECUTOR.execute(session, script)
    return WindowsPowerShellExecutor(policy_mode=policy_mode, poc_approved=poc_approved).execute(session, script)


def parse_vss_writers(vss_output: str) -> List[Dict[str, str]]:
    """Parse `vssadmin list writers` text output into structured writer records."""
    writers: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for raw_line in (vss_output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_name = re.match(r"Writer name:\s*'(.+)'", line, re.IGNORECASE)
        if m_name:
            if current.get("name"):
                writers.append(current)
            current = {"name": m_name.group(1), "state": "Unknown", "last_error": "Unknown"}
            continue
        m_state = re.match(r"State:\s*(.+)", line, re.IGNORECASE)
        if m_state and current:
            current["state"] = m_state.group(1).strip()
            continue
        m_err = re.match(r"Last error:\s*(.+)", line, re.IGNORECASE)
        if m_err and current:
            current["last_error"] = m_err.group(1).strip()
    if current.get("name"):
        writers.append(current)
    return writers


def test_windows_winrm_connection(connection_info: Dict[str, Any], disk2vhd_path: str = r"C:\Tools\disk2vhd64.exe") -> Dict[str, Any]:
    """Verify WinRM reachability, Administrator rights, VSS service status, and Disk2vhd availability."""
    session = open_winrm_session(connection_info)
    script = f"""
$os = (Get-CimInstance Win32_OperatingSystem).Caption
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$vss = (Get-Service -Name VSS -ErrorAction SilentlyContinue).Status.ToString()
$d2v = Test-Path -Path '{disk2vhd_path}'
$ep = (Get-ExecutionPolicy).ToString()
[PSCustomObject]@{{
  os = $os
  identity = $env:USERNAME
  hostname = $env:COMPUTERNAME
  is_admin = [bool]$isAdmin
  vss_status = $vss
  disk2vhd_present = [bool]$d2v
  execution_policy = $ep
}} | ConvertTo-Json -Compress
"""
    rc, out, err = run_powershell(session, script)
    if rc != 0:
        raise RuntimeError(f"SOURCE_CONNECTION_FAILED: WinRM connectivity check failed: {err}")

    info = json.loads(out) if out else {}
    return {
        "reachable": True,
        "protocol": "WinRM",
        "identity": info.get("identity", connection_info.get("username", "")),
        "hostname": info.get("hostname", ""),
        "os_caption": info.get("os", ""),
        "privileged_ready": bool(info.get("is_admin", False)),
        "privilege_note": "Administrator verified" if info.get("is_admin") else "Requires Administrator role for VSS/Disk2vhd",
        "vss_service_status": info.get("vss_status", "Unknown"),
        "disk2vhd_present": bool(info.get("disk2vhd_present", False)),
        "execution_policy": info.get("execution_policy", "Unknown"),
    }
