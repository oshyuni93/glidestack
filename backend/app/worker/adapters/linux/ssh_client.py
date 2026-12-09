import io
import shlex
from typing import Any, Dict, Optional, Tuple


def _normalize_pem_text(secret_text: str) -> str:
    cleaned = (secret_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    return f"{cleaned}\n" if cleaned else ""


def _load_private_key(secret_text: str):
    import paramiko

    normalized = _normalize_pem_text(secret_text)
    if not normalized or "PRIVATE KEY" not in normalized:
        raise RuntimeError(
            "SOURCE_AUTH_FAILED: SSH Private Key (.pem) 형식이 올바르지 않습니다 (BEGIN ... PRIVATE KEY 필요)."
        )

    key_classes = [paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey]
    last_err: Optional[Exception] = None
    for cls in key_classes:
        try:
            return cls.from_private_key(io.StringIO(normalized))
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"SOURCE_AUTH_FAILED: Unable to parse SSH private key ({last_err})")


def open_ssh_client(connection_info: Dict[str, Any], timeout: int = 15):
    """
    Open a Paramiko SSHClient using either SSH Private Key or Password.
    Supports Agentless Linux Discovery, Snapshot, and Streaming Copy.
    """
    import paramiko

    address = connection_info.get("address")
    if not address:
        raise RuntimeError("SOURCE_CONNECTION_FAILED: Missing source server address")

    port = int(connection_info.get("port", 22))
    username = connection_info.get("username") or "root"
    secret = connection_info.get("decrypted_secret") or ""
    auth_type = (connection_info.get("auth_type") or "").lower()

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    connect_kwargs: Dict[str, Any] = {
        "hostname": address,
        "port": port,
        "username": username,
        "timeout": timeout,
        "banner_timeout": timeout,
        "auth_timeout": timeout,
        "allow_agent": False,
        "look_for_keys": False,
    }

    if auth_type == "ssh_key":
        connect_kwargs["pkey"] = _load_private_key(secret)
    elif auth_type in ("ssh_password", "password"):
        connect_kwargs["password"] = secret
    elif "PRIVATE KEY" in secret:
        connect_kwargs["pkey"] = _load_private_key(secret)
    else:
        connect_kwargs["password"] = secret

    try:
        ssh.connect(**connect_kwargs)
        return ssh
    except Exception as exc:
        raise RuntimeError(
            f"SOURCE_CONNECTION_FAILED: SSH connection to {username}@{address}:{port} failed: {exc}"
        ) from exc


def run_ssh_command(
    ssh,
    command: str,
    timeout: int = 30,
    sudo: bool = False,
) -> Tuple[int, str, str]:
    """Execute a command over an open SSH session and return (exit_code, stdout, stderr)."""
    effective_cmd = command
    if sudo:
        effective_cmd = f"if [ $(id -u) -eq 0 ]; then sh -c {shlex.quote(command)}; else sudo -n sh -c {shlex.quote(command)}; fi"

    _, stdout, stderr = ssh.exec_command(effective_cmd, timeout=timeout)
    out_text = stdout.read().decode("utf-8", errors="ignore").strip()
    err_text = stderr.read().decode("utf-8", errors="ignore").strip()
    exit_code = stdout.channel.recv_exit_status()
    return exit_code, out_text, err_text


def test_linux_ssh_connection(connection_info: Dict[str, Any]) -> Dict[str, Any]:
    """Verify SSH connectivity, user identity, root/sudo capability, and LVM tool availability."""
    ssh = open_ssh_client(connection_info, timeout=10)
    try:
        rc_id, whoami, _ = run_ssh_command(ssh, "id -u && whoami", timeout=10)
        rc_sudo, _, sudo_err = run_ssh_command(ssh, "id -u", timeout=10, sudo=True)
        rc_lvm, lvm_ver, _ = run_ssh_command(ssh, "lvs --version 2>/dev/null | head -n 1 || true", timeout=10)
        rc_fsf, fsf_path, _ = run_ssh_command(ssh, "command -v fsfreeze || true", timeout=10)
        return {
            "reachable": rc_id == 0,
            "protocol": "SSH",
            "identity": whoami.splitlines()[-1] if whoami else connection_info.get("username", ""),
            "privileged_ready": rc_sudo == 0,
            "privilege_note": "root/passwordless sudo verified" if rc_sudo == 0 else f"sudo check failed: {sudo_err}",
            "lvm_available": bool(lvm_ver.strip()) and rc_lvm == 0,
            "fsfreeze_available": bool(fsf_path.strip()) and rc_fsf == 0,
        }
    finally:
        ssh.close()
