import base64
import gzip
import hashlib
import json
import os
import ssl
import struct
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

GRPC_CONTENT_TYPE = "application/grpc+json"


def encode_grpc_frame(payload_obj: Dict[str, Any], compress_gzip: bool = False) -> bytes:
    """Encode a dict into a standard 5-byte length-prefixed gRPC frame."""
    raw = json.dumps(payload_obj).encode("utf-8")
    flag = 0
    if compress_gzip:
        raw = gzip.compress(raw)
        flag = 1
    return struct.pack(">BI", flag, len(raw)) + raw


def decode_grpc_frames(raw_bytes: bytes) -> Iterator[Dict[str, Any]]:
    """Yield decoded JSON dicts from a sequence of 5-byte length-prefixed gRPC frames."""
    idx = 0
    total = len(raw_bytes)
    while idx + 5 <= total:
        flag, length = struct.unpack(">BI", raw_bytes[idx : idx + 5])
        idx += 5
        if idx + length > total:
            raise RuntimeError("GRPC_STREAM_TRUNCATED: Incomplete gRPC length-prefixed frame received.")
        body = raw_bytes[idx : idx + length]
        idx += length
        if flag == 1:
            body = gzip.decompress(body)
        if body:
            yield json.loads(body.decode("utf-8"))


class AgentGrpcClient:
    """
    Python Worker gRPC Wire Client for communicating with the Native Go Source Agent
    (p2v.agent.v1.AgentControlService & p2v.replication.v1.ReplicationService).
    Uses standard 5-byte length-prefixed gRPC framing over HTTP/HTTPS with zero extra pip deps.
    """

    def __init__(
        self,
        endpoint: str,
        auth_token: str = "",
        tls_enabled: bool = False,
        verify_ssl: bool = False,
        ca_cert_path: str = "",
        timeout: int = 30,
    ):
        cleaned = endpoint.strip()
        if cleaned.startswith(("http://", "https://")):
            self.base_url = cleaned.rstrip("/")
        else:
            scheme = "https" if tls_enabled else "http"
            self.base_url = f"{scheme}://{cleaned.rstrip('/')}"
        self.auth_token = auth_token
        self.tls_enabled = tls_enabled
        self.verify_ssl = verify_ssl
        self.ca_cert_path = ca_cert_path
        self.timeout = timeout

    def _ssl_context(self) -> Optional[ssl.SSLContext]:
        if not self.base_url.startswith("https://"):
            return None
        if self.verify_ssl:
            ctx = ssl.create_default_context()
            if self.ca_cert_path and os.path.exists(self.ca_cert_path):
                ctx.load_verify_locations(self.ca_cert_path)
            return ctx
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": GRPC_CONTENT_TYPE,
            "Accept": GRPC_CONTENT_TYPE,
        }
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
            headers["X-Agent-Token"] = self.auth_token
        return headers

    def _unary_call(self, rpc_path: str, payload: Dict[str, Any], timeout: Optional[int] = None) -> Dict[str, Any]:
        url = f"{self.base_url}{rpc_path}"
        body = encode_grpc_frame(payload, compress_gzip=False)
        req = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=self._ssl_context()) as resp:
                grpc_status = resp.headers.get("Grpc-Status", "0")
                grpc_msg = resp.headers.get("Grpc-Message", "")
                raw = resp.read()
                if grpc_status != "0":
                    raise RuntimeError(f"AGENT_GRPC_ERROR (code={grpc_status}): {grpc_msg}")
                frames = list(decode_grpc_frames(raw))
                return frames[0] if frames else {}
        except urllib.error.URLError as exc:
            raise RuntimeError(f"AGENT_CONNECTION_FAILED: Cannot reach Go Agent at {url}: {exc}") from exc

    # --- p2v.agent.v1.AgentControlService ---

    def health_check(self, requester_id: str = "p2v-worker") -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/HealthCheck",
            {"requester_id": requester_id},
            timeout=10,
        )

    def discover_host(self, include_external_disks: bool = False) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/DiscoverHost",
            {"include_external_disks": include_external_disks},
        )

    def probe_cbt(self, preferred_backend: str = "auto") -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/ProbeCBT",
            {"preferred_backend": preferred_backend},
        )

    def create_snapshot(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._unary_call("/p2v.agent.v1.AgentControlService/CreateSnapshot", payload)

    def verify_snapshot(self, snapshot_ref: str) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/VerifySnapshot",
            {"snapshot_ref": snapshot_ref},
        )

    def delete_snapshot(self, snapshot_ref: str, replication_verified: bool = True) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/DeleteSnapshot",
            {"snapshot_ref": snapshot_ref, "replication_verified": replication_verified},
        )

    def get_changed_blocks(
        self,
        disk_id: str,
        baseline_generation_id: str,
        target_generation_id: str,
        device_path: str = "",
        cbt_backend: str = "auto",
        block_size_bytes: int = 4 * 1024 * 1024,
    ) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/GetChangedBlocks",
            {
                "disk_id": disk_id,
                "device_path": device_path,
                "baseline_generation_id": baseline_generation_id,
                "target_generation_id": target_generation_id,
                "cbt_backend": cbt_backend,
                "block_size_bytes": block_size_bytes,
            },
        )

    def stream_blocks_to_file(
        self,
        session_id: str,
        job_id: str,
        disk_id: str,
        snapshot_ref: str,
        generation_id: str,
        extents: List[Dict[str, Any]],
        destination_path: str,
        compress_gzip: bool = True,
        block_size_bytes: int = 4 * 1024 * 1024,
    ) -> Dict[str, Any]:
        """
        Server-streaming gRPC RPC (`StreamBlocks`):
        Reads length-prefixed BlockChunk frames, verifies per-chunk SHA-256,
        patches the exact byte offset in `destination_path`, flushes & fsyncs.
        """
        url = f"{self.base_url}/p2v.agent.v1.AgentControlService/StreamBlocks"
        req_payload = {
            "session_id": session_id,
            "job_id": job_id,
            "disk_id": disk_id,
            "snapshot_ref": snapshot_ref,
            "generation_id": generation_id,
            "block_size_bytes": block_size_bytes,
            "compress_gzip": compress_gzip,
            "extents": extents,
        }
        body = encode_grpc_frame(req_payload, compress_gzip=False)
        req = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")

        os.makedirs(os.path.dirname(destination_path) or ".", exist_ok=True)
        open_mode = "r+b" if os.path.exists(destination_path) else "wb"
        start_ts = time.monotonic()
        chunks_received = 0
        bytes_patched = 0
        patched_ranges: List[Dict[str, Any]] = []
        combined_sha = hashlib.sha256()

        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout, 120), context=self._ssl_context()) as resp:
                grpc_status = resp.headers.get("Grpc-Status", "0")
                grpc_msg = resp.headers.get("Grpc-Message", "")
                if grpc_status != "0":
                    raise RuntimeError(f"AGENT_GRPC_ERROR (code={grpc_status}): {grpc_msg}")

                with open(destination_path, open_mode) as out_f:
                    while True:
                        hdr = resp.read(5)
                        if not hdr:
                            break
                        if len(hdr) < 5:
                            raise RuntimeError("GRPC_STREAM_TRUNCATED: Partial 5-byte gRPC frame header.")
                        flag, length = struct.unpack(">BI", hdr)
                        frame_bytes = b""
                        while len(frame_bytes) < length:
                            part = resp.read(length - len(frame_bytes))
                            if not part:
                                raise RuntimeError("GRPC_STREAM_TRUNCATED: Unexpected EOF in gRPC frame payload.")
                            frame_bytes += part
                        if flag == 1:
                            frame_bytes = gzip.decompress(frame_bytes)
                        chunk = json.loads(frame_bytes.decode("utf-8"))
                        raw_data = base64.b64decode(chunk.get("data_b64", ""))
                        expected_sha = (chunk.get("checksum") or "").lower()
                        actual_sha = hashlib.sha256(raw_data).hexdigest().lower()
                        if expected_sha and actual_sha != expected_sha:
                            raise RuntimeError(
                                f"CHECKSUM_MISMATCH: Streamed block at offset {chunk.get('offset')} "
                                f"checksum {actual_sha} != {expected_sha}"
                            )
                        offset = int(chunk.get("offset", 0))
                        out_f.seek(offset)
                        out_f.write(raw_data)
                        combined_sha.update(actual_sha.encode("utf-8"))
                        bytes_patched += len(raw_data)
                        chunks_received += 1
                        patched_ranges.append(
                            {
                                "offset": offset,
                                "length": len(raw_data),
                                "checksum": actual_sha,
                            }
                        )
                    out_f.flush()
                    os.fsync(out_f.fileno())
        except urllib.error.URLError as exc:
            raise RuntimeError(f"AGENT_CONNECTION_FAILED: StreamBlocks failed at {url}: {exc}") from exc

        elapsed = max(time.monotonic() - start_ts, 0.001)
        throughput_mbps = round((bytes_patched / (1024 * 1024)) / elapsed, 2)
        return {
            "session_id": session_id,
            "destination_path": destination_path,
            "chunks_received": chunks_received,
            "bytes_patched": bytes_patched,
            "patched_ranges": patched_ranges,
            "checksum": combined_sha.hexdigest(),
            "throughput_mbps": throughput_mbps,
            "elapsed_ms": int(elapsed * 1000),
        }

    def quiesce_host(self, job_id: str, command: str = "") -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/QuiesceHost",
            {"job_id": job_id, "command": command},
        )

    def fence_host(self, job_id: str, action: str = "ISOLATE_NIC") -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/FenceHost",
            {"job_id": job_id, "action": action},
        )

    def execute_script(
        self,
        execution_id: str,
        script_key: str,
        interpreter: str,
        content: str,
        timeout_seconds: int = 60,
    ) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/ExecuteScript",
            {
                "execution_id": execution_id,
                "script_key": script_key,
                "interpreter": interpreter,
                "content": content,
                "timeout_seconds": timeout_seconds,
            },
            timeout=max(self.timeout, timeout_seconds + 15),
        )

    def control_agent(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.agent.v1.AgentControlService/ControlAgent",
            payload,
            timeout=max(self.timeout, 60),
        )

    # --- Phase 3 Forward-Compatible p2v.replication.v1.ReplicationService ---

    def start_replication(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self._unary_call("/p2v.replication.v1.ReplicationService/StartReplication", request)

    def get_replication_status(self, session_id: str) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.replication.v1.ReplicationService/GetStatus",
            {"session_id": session_id},
        )

    def verify_replication(self, session_id: str) -> Dict[str, Any]:
        return self._unary_call(
            "/p2v.replication.v1.ReplicationService/Verify",
            {"session_id": session_id},
        )
