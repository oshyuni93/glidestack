import base64
import gzip
import re
import uuid
from typing import Any, Dict, List, Tuple


def _create_winrm_session(endpoint: str, username: str, password: str, transport: str):
    import winrm

    return winrm.Session(
        endpoint,
        auth=(username, password),
        transport=transport,
        server_cert_validation="ignore",
        read_timeout_sec=120,
        operation_timeout_sec=90,
    )


def open_winrm_session(connection_info: Dict[str, Any]):
    """
    Open a pywinrm Session over HTTPS (5986) or HTTP (5985 / port-forwarded *5985)
    for Agentless Windows operations, with automatic HTTPS->HTTP fallback metadata
    when a plain-HTTP WinRM listener is exposed behind a custom NAT port.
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
        # Attach metadata so run_powershell can transparently fall back to HTTP if an HTTPS probe hits plain HTTP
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


def _exec_ps_on_session(session, script: str):
    mode, payload = _prepare_winrm_ps_payload(script)
    if mode in ("direct", "gzip"):
        return session.run_ps(payload)

    # Very large scripts: upload UTF-8 Base64 in safe chunks to a temp .ps1 file, execute, and delete
    tmp_name = f"p2v_{uuid.uuid4().hex[:10]}"
    b64_full = base64.b64encode(script.encode("utf-8")).decode("ascii")
    chunk_size = 1800
    session.run_ps(f"$p=Join-Path $env:TEMP '{tmp_name}.b64'; Set-Content -Path $p -Value '' -NoNewline")
    try:
        for i in range(0, len(b64_full), chunk_size):
            chunk = b64_full[i : i + chunk_size]
            session.run_ps(f"$p=Join-Path $env:TEMP '{tmp_name}.b64'; Add-Content -Path $p -Value '{chunk}' -NoNewline")
        exec_cmd = (
            f"$b=Join-Path $env:TEMP '{tmp_name}.b64';"
            f"$s=Join-Path $env:TEMP '{tmp_name}.ps1';"
            "[IO.File]::WriteAllBytes($s,[Convert]::FromBase64String((Get-Content -Raw $b)));"
            "try { & $s } finally { Remove-Item -Force -ErrorAction SilentlyContinue $b,$s }"
        )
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


def run_powershell(session, script: str) -> Tuple[int, str, str]:
    """Execute a PowerShell script over WinRM and return (status_code, stdout, stderr)."""
    try:
        res = _exec_ps_on_session(session, script)
        stdout = (res.std_out or b"").decode("utf-8", errors="ignore").strip()
        stderr = (res.std_err or b"").decode("utf-8", errors="ignore").strip()
        return int(res.status_code), stdout, stderr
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
                res = _exec_ps_on_session(fallback_sess, script)
                # Mutate existing session protocol/url so subsequent calls in this flow reuse HTTP
                session.url = fallback_sess.url
                session.protocol = fallback_sess.protocol
                meta["scheme"] = "http"
                stdout = (res.std_out or b"").decode("utf-8", errors="ignore").strip()
                stderr = (res.std_err or b"").decode("utf-8", errors="ignore").strip()
                return int(res.status_code), stdout, stderr
            except Exception as fb_exc:
                raise RuntimeError(
                    f"SOURCE_CONNECTION_FAILED: WinRM PowerShell execution error (HTTPS SSL mismatch & HTTP fallback failed on {meta['address']}:{meta['port']}): {fb_exc}"
                ) from fb_exc
        raise RuntimeError(f"SOURCE_CONNECTION_FAILED: WinRM PowerShell execution error: {exc}") from exc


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
[PSCustomObject]@{{
  os = $os
  identity = $env:USERNAME
  is_admin = [bool]$isAdmin
  vss_status = $vss
  disk2vhd_present = [bool]$d2v
}} | ConvertTo-Json -Compress
"""
    rc, out, err = run_powershell(session, script)
    if rc != 0:
        raise RuntimeError(f"SOURCE_CONNECTION_FAILED: WinRM connectivity check failed: {err}")
    import json

    info = json.loads(out) if out else {}
    return {
        "reachable": True,
        "protocol": "WinRM",
        "identity": info.get("identity", connection_info.get("username", "")),
        "os_caption": info.get("os", ""),
        "privileged_ready": bool(info.get("is_admin", False)),
        "privilege_note": "Administrator verified" if info.get("is_admin") else "Requires Administrator role for VSS/Disk2vhd",
        "vss_service_status": info.get("vss_status", "Unknown"),
        "disk2vhd_present": bool(info.get("disk2vhd_present", False)),
    }
