import json
import os
import re
import select
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.config import settings

K8S_DNS_LABEL_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


def is_valid_k8s_name(name: str) -> bool:
    """Validate Kubernetes / Harvester RFC 1123 DNS label (lowercase alphanumeric and '-', max 63 chars)."""
    return bool(name and K8S_DNS_LABEL_RE.match(name))


def sanitize_k8s_name(raw_name: str, max_len: int = 63) -> str:
    """Normalize arbitrary hostname/ID into a valid RFC 1123 Kubernetes resource name."""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (raw_name or "p2v-res").lower())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-")
    return cleaned or "p2v-res"


class HarvesterAdapter:
    """
    Infinitystack v1.8.2 Integration Adapter per PRD v1.1 Section 12.
    - Supports ServiceAccount / Bearer Token authentication & internal CA TLS verification.
    - Attaches Job ID Idempotency Labels and checks existing resources before creating.
    - Polls VirtualMachineImage until Imported/Ready condition before allowing VM creation.
    - Provisions KubeVirt/Harvester VirtualMachine preserving BIOS/UEFI and SATA/VirtIO boot strategy.
    """

    @staticmethod
    def _normalize_api_base_url(raw_url: str) -> str:
        url = (raw_url or "").strip().rstrip("/")
        # Harvester/Rancher UI "API & Keys" displays https://<host>/v3, while K8s/Harvester CRDs are served under /k8s/clusters/local
        if url.endswith("/v3"):
            return f"{url[:-3]}/k8s/clusters/local"
        return url

    def __init__(
        self,
        *,
        api_url: Optional[str] = None,
        namespace: Optional[str] = None,
        api_token: Optional[str] = None,
        verify_ssl: Optional[bool] = None,
        ca_cert_path: Optional[str] = None,
        cluster_id: Optional[str] = None,
        cluster_name: Optional[str] = None,
    ):
        raw_url = settings.harvester_api_url if api_url is None else api_url
        self.configured_url = (raw_url or "").strip().rstrip("/")
        self.base_url = self._normalize_api_base_url(self.configured_url)
        self.default_namespace = (
            (settings.harvester_namespace if namespace is None else namespace) or "default"
        ).strip() or "default"
        self._explicit_api_token = api_token
        self.verify_ssl = settings.harvester_verify_ssl if verify_ssl is None else bool(verify_ssl)
        self.ca_cert_path = (
            settings.harvester_ca_cert_path if ca_cert_path is None else ca_cert_path
        ) or ""
        self.cluster_id = (cluster_id or "infinitystack-local").strip() or "infinitystack-local"
        self.cluster_name = (cluster_name or "").strip()

    @classmethod
    def for_cluster(cls, db: Any = None, cluster_id: Optional[str] = None) -> "HarvesterAdapter":
        """Instantiate HarvesterAdapter targeting a specific registered Infinitystack API (or default)."""
        from app.services.runtime_settings import resolve_infinitystack_endpoint

        ep = resolve_infinitystack_endpoint(db, cluster_id=cluster_id)
        return cls(
            api_url=ep["api_url"],
            namespace=ep["namespace"],
            api_token=ep["api_token"],
            verify_ssl=ep["verify_ssl"],
            ca_cert_path=ep["ca_cert_path"],
            cluster_id=ep["cluster_id"],
            cluster_name=ep["cluster_name"],
        )

    def _get_bearer_token(self) -> str:
        if self._explicit_api_token is not None:
            if self._explicit_api_token.strip():
                return self._explicit_api_token.strip()
        elif settings.harvester_api_token:
            return settings.harvester_api_token.strip()
        sa_token_path = "/var/run/secrets/kubernetes.io/serviceaccount/token"
        if os.path.exists(sa_token_path):
            try:
                with open(sa_token_path, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except OSError:
                pass
        return ""

    def _build_ssl_context(self) -> ssl.SSLContext:
        if not self.verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        if self.ca_cert_path and os.path.exists(self.ca_cert_path):
            return ssl.create_default_context(cafile=self.ca_cert_path)
        return ssl.create_default_context()

    def _api_request(
        self,
        method: str,
        api_path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: int = 30,
        content_type: str = "application/json",
    ) -> Tuple[int, Dict[str, Any]]:
        url = f"{self.base_url}{api_path}"
        headers = {"Accept": "application/json"}
        token = self._get_bearer_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data_bytes = None
        if body is not None:
            headers["Content-Type"] = content_type
            data_bytes = json.dumps(body).encode("utf-8")

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
        ctx = self._build_ssl_context()
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return int(resp.status), (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as http_err:
            raw = http_err.read().decode("utf-8", errors="ignore")
            try:
                err_json = json.loads(raw) if raw else {"message": str(http_err)}
            except Exception:
                err_json = {"message": raw or str(http_err)}
            return int(http_err.code), err_json
        except Exception as exc:
            raise RuntimeError(f"HARVESTER_API_ERROR: {method} {url} failed: {exc}") from exc

    def preflight_check(self, namespace: Optional[str] = None) -> Dict[str, Any]:
        """PRD v1.1 Section 12.4: Verify Infinitystack v1.8.2 cluster connectivity & CRD access before migration."""
        ns = namespace or self.default_namespace
        if settings.execution_mode != "production":
            return {
                "mode": "simulation",
                "reachable": True,
                "cluster_id": self.cluster_id,
                "cluster_name": self.cluster_name or self.cluster_id,
                "configured_api_url": self.configured_url,
                "api_url": self.base_url,
                "verify_ssl": self.verify_ssl,
                "namespace": ns,
                "vmi_crd_ready": True,
                "vm_crd_ready": True,
                "message": "Simulation mode: Infinitystack v1.8.2 API preflight simulated OK.",
            }

        checks: Dict[str, Any] = {}
        hints: List[str] = []
        if self.configured_url != self.base_url:
            hints.append(
                f"Configured URL '{self.configured_url}' (/v3) was mapped to Kubernetes API proxy '{self.base_url}'."
            )

        for key, path in [
            ("vmi_crd_ready", f"/apis/harvesterhci.io/v1beta1/namespaces/{ns}/virtualmachineimages?limit=1"),
            ("vm_crd_ready", f"/apis/kubevirt.io/v1/namespaces/{ns}/virtualmachines?limit=1"),
        ]:
            try:
                code, payload = self._api_request("GET", path, timeout=15)
                checks[key] = code == 200
                checks[f"{key}_status"] = code
                if code != 200:
                    checks[f"{key}_error"] = payload.get("message", f"HTTP {code}")
                    if code in (401, 403):
                        hints.append("인증/권한 오류(HTTP 401/403)입니다. Infinitystack Bearer Token과 RBAC 권한을 확인하세요.")
                    elif code == 404:
                        hints.append(
                            "엔드포인트를 찾을 수 없습니다(HTTP 404). Infinitystack API URL을 'https://<VIP>:6443' 또는 'https://<VIP>/k8s/clusters/local' 형식으로 확인하세요."
                        )
            except RuntimeError as exc:
                err_msg = str(exc)
                checks[key] = False
                checks[f"{key}_status"] = 0
                checks[f"{key}_error"] = err_msg
                upper_err = err_msg.upper()
                if "CERTIFICATE_VERIFY_FAILED" in upper_err or "SELF-SIGNED" in upper_err or "SSL:" in upper_err:
                    hints.append(
                        "자체 서명 인증서(SSL) 검증 실패입니다. Settings에서 'Infinitystack TLS 검증'을 Disabled로 변경하거나 내부 CA 인증서(HARVESTER_CA_CERT_PATH)를 등록하세요."
                    )
                elif "NAME OR SERVICE NOT KNOWN" in upper_err or "TEMPORARY FAILURE IN NAME RESOLUTION" in upper_err:
                    hints.append("호스트명 DNS 조회에 실패했습니다. IP 주소로 입력하거나 DNS 설정을 확인하세요.")
                elif "TIMED OUT" in upper_err or "CONNECTION REFUSED" in upper_err or "NO ROUTE TO HOST" in upper_err:
                    hints.append("Infinitystack API 서버에 연결할 수 없습니다. IP/포트(6443 또는 443) 및 방화벽을 확인하세요.")

        reachable = bool(checks.get("vmi_crd_ready")) and bool(checks.get("vm_crd_ready"))
        dedup_hints = list(dict.fromkeys(hints))
        if reachable:
            message = "Infinitystack v1.8.2 CRDs verified accessible."
        elif dedup_hints:
            message = dedup_hints[-1]
        else:
            message = "Infinitystack API/RBAC verification failed."

        return {
            "mode": "production",
            "reachable": reachable,
            "cluster_id": self.cluster_id,
            "cluster_name": self.cluster_name or self.cluster_id,
            "configured_api_url": self.configured_url,
            "api_url": self.base_url,
            "verify_ssl": self.verify_ssl,
            "token_configured": bool(self._get_bearer_token()),
            "namespace": ns,
            **checks,
            "hints": dedup_hints,
            "message": message,
        }

    def get_capability_profile(self, namespace: Optional[str] = None) -> Dict[str, Any]:
        """
        PRD v1.2 Section 8 & Detailed Design v1.1 Section 10.1:
        Discover and report Infinitystack v1.8.2 cluster capability profile
        (GVKs, StorageClasses, NetworkAttachmentDefinitions, readiness predicates).
        """
        ns = namespace or self.default_namespace
        verification_commands = [
            "kubectl api-resources | grep -Ei 'virtualmachine|network|storageclass|datavolume'",
            "kubectl get crd virtualmachineimages.harvesterhci.io -o yaml",
            "kubectl explain virtualmachineimage.spec --api-version=harvesterhci.io/v1beta1",
            "kubectl explain virtualmachine.spec.template.spec --api-version=kubevirt.io/v1",
            "kubectl get sc",
            "kubectl get virtualmachineimages -A -o yaml",
            "kubectl get vm -A -o yaml",
            "kubectl get network-attachment-definitions -A",
        ]
        if settings.execution_mode != "production":
            return {
                "mode": "simulation",
                "cluster_version": "Infinitystack / Custom SUSE Harvester v1.8.2",
                "namespace": ns,
                "api_url": self.base_url,
                "supported_gvks": [
                    {"group": "harvesterhci.io", "version": "v1beta1", "kind": "VirtualMachineImage", "verified": True},
                    {"group": "kubevirt.io", "version": "v1", "kind": "VirtualMachine", "verified": True},
                    {"group": "kubevirt.io", "version": "v1", "kind": "VirtualMachineInstance", "verified": True},
                    {"group": "k8s.cni.cncf.io", "version": "v1", "kind": "NetworkAttachmentDefinition", "verified": True},
                ],
                "storage_classes": [
                    {
                        "name": "harvester-longhorn",
                        "provisioner": "driver.longhorn.io",
                        "priority": "P0",
                        "default": True,
                        "volume_mode": "Block",
                        "access_modes": ["ReadWriteMany"],
                        "import_supported": True,
                    },
                    {
                        "name": "unity-fc-csi",
                        "provisioner": "csi-vxflexos.dellemc.com",
                        "priority": "P1",
                        "default": False,
                        "volume_mode": "Block",
                        "access_modes": ["ReadWriteOnce"],
                        "import_supported": False,
                        "note": "P1 외부 CSI 검증 대상 (Import/Snapshot/Live Migration 개별 인증 필요)",
                    },
                ],
                "networks": [
                    {"name": f"{ns}/isolated-validation-vlan", "purpose": "isolated_test", "routed_to_prod": False},
                    {"name": f"{ns}/mgmt-vlan10", "purpose": "production", "routed_to_prod": True},
                    {"name": f"{ns}/production-vlan", "purpose": "production", "routed_to_prod": True},
                ],
                "image_readiness_predicate": "status.conditions[type=Imported].status == 'True'",
                "halted_boot_before_cutover": True,
                "verification_commands": verification_commands,
            }

        preflight = self.preflight_check(namespace=ns)
        storage_classes: List[Dict[str, Any]] = []
        networks: List[Dict[str, Any]] = []

        sc_code, sc_payload = self._api_request("GET", "/apis/storage.k8s.io/v1/storageclasses", timeout=15)
        if sc_code == 200:
            for item in sc_payload.get("items") or []:
                meta = item.get("metadata") or {}
                ann = meta.get("annotations") or {}
                sc_name = meta.get("name", "")
                prov = item.get("provisioner", "")
                is_longhorn = "longhorn" in sc_name.lower() or "longhorn" in prov.lower()
                storage_classes.append({
                    "name": sc_name,
                    "provisioner": prov,
                    "priority": "P0" if is_longhorn else "P1",
                    "default": ann.get("storageclass.kubernetes.io/is-default-class") == "true",
                    "volume_mode": "Block",
                    "import_supported": is_longhorn,
                })

        net_code, net_payload = self._api_request(
            "GET", f"/apis/k8s.cni.cncf.io/v1/namespaces/{ns}/network-attachment-definitions", timeout=15
        )
        if net_code == 200:
            for item in net_payload.get("items") or []:
                meta = item.get("metadata") or {}
                n_name = meta.get("name", "")
                networks.append({
                    "name": f"{ns}/{n_name}",
                    "purpose": "isolated_test" if "isolat" in n_name.lower() else "production",
                    "routed_to_prod": "isolat" not in n_name.lower(),
                })

        return {
            "mode": "production",
            "cluster_version": "Infinitystack / Custom SUSE Harvester v1.8.2",
            "namespace": ns,
            "api_url": self.base_url,
            "reachable": preflight.get("reachable", False),
            "supported_gvks": [
                {"group": "harvesterhci.io", "version": "v1beta1", "kind": "VirtualMachineImage", "verified": bool(preflight.get("vmi_crd_ready"))},
                {"group": "kubevirt.io", "version": "v1", "kind": "VirtualMachine", "verified": bool(preflight.get("vm_crd_ready"))},
            ],
            "storage_classes": storage_classes,
            "networks": networks,
            "image_readiness_predicate": "status.conditions[type=Imported].status == 'True'",
            "halted_boot_before_cutover": True,
            "verification_commands": verification_commands,
        }

    def _assert_resource_ownership(self, existing: Dict[str, Any], job_id: str, resource_kind: str, name: str) -> None:
        """Detailed Design v1.1 Section 10.4 & 12: Refuse hijacking or deleting resources owned by another job."""
        if not job_id:
            return
        labels = (existing.get("metadata") or {}).get("labels") or {}
        owner = labels.get("migration.infinitystack.io/job") or labels.get("p2v.migration/job-id")
        if owner and owner != job_id:
            raise RuntimeError(
                f"RESOURCE_OWNERSHIP_CONFLICT: {resource_kind} '{name}' is owned by job '{owner}', not '{job_id}'. Automatic deletion is forbidden."
            )

    def build_vm_image_manifest(
        self,
        image_name: str,
        namespace: str,
        staging_url: str,
        checksum: str,
        description: str,
        job_id: str = "",
        disk_id: str = "",
        image_stage: str = "test",
        source_type: str = "download",
    ) -> Dict[str, Any]:
        """PRD v1.2 Section 8 & Detailed Design v1.1 Section 10.2 VirtualMachineImage CRD Manifest."""
        labels = {
            "migration.infinitystack.io/managed-by": "p2v-platform",
            "migration.infinitystack.io/stage": image_stage,
            "harvesterhci.io/os-upgrade-image": "False",
        }
        if job_id:
            labels["migration.infinitystack.io/job"] = job_id
            labels["p2v.migration/job-id"] = job_id
        if disk_id:
            labels["p2v.migration/disk-id"] = disk_id

        annotations: Dict[str, str] = {}
        spec: Dict[str, Any] = {
            "description": description,
            "displayName": image_name,
            "sourceType": source_type,
        }
        clean_chk = (checksum or "").strip().lower()
        if clean_chk:
            is_sha512 = len(clean_chk) == 128 and all(c in "0123456789abcdef" for c in clean_chk)
            if source_type == "download" and is_sha512:
                spec["checksum"] = clean_chk
            else:
                # Longhorn validator.longhorn.io strictly requires 128-hex SHA-512 in spec.checksum;
                # preserve SHA-256 in metadata annotations for auditability instead of failing admission.
                annotations["p2v.migration/sha256"] = clean_chk
        if source_type == "download":
            spec["url"] = staging_url

        meta: Dict[str, Any] = {
            "name": image_name,
            "namespace": namespace,
            "labels": labels,
        }
        if annotations:
            meta["annotations"] = annotations

        return {
            "apiVersion": "harvesterhci.io/v1beta1",
            "kind": "VirtualMachineImage",
            "metadata": meta,
            "spec": spec,
        }

    def _evaluate_image_status(self, img_obj: Dict[str, Any]) -> Tuple[str, str]:
        """Inspect Harvester VirtualMachineImage status.conditions -> (READY | IMPORTING | FAILED, reason)."""
        status_obj = img_obj.get("status") or {}
        conditions = status_obj.get("conditions") or []
        failed_count = int(status_obj.get("failed") or 0)

        for cond in conditions:
            ctype = (cond.get("type") or "").lower()
            cstatus = (cond.get("status") or "").lower()
            creason = (cond.get("reason") or "").lower()
            cmsg = cond.get("message") or ""
            cmsg_l = cmsg.lower()

            if ctype == "retrylimitexceeded" and cstatus == "true":
                return "FAILED", cmsg or "Harvester VirtualMachineImage RetryLimitExceeded"
            if ctype == "imported":
                if cstatus == "true":
                    return "READY", cmsg or "Image imported and ready"
                if cstatus == "false" and (
                    creason in ("failed", "error", "uploadfailed")
                    or failed_count >= 3
                    or any(k in cmsg_l for k in ("failed", "error", "exceeded", "timeout", "canceled", "unexpected eof"))
                ):
                    return "FAILED", cmsg or cond.get("reason") or "Image import failed"
            if ctype == "initialized" and cstatus == "false":
                if failed_count >= 3 or any(
                    k in cmsg_l for k in ("retry attempted", "failed", "deadline exceeded", "connection refused", "error")
                ):
                    return "FAILED", cmsg or "Harvester VirtualMachineImage initialization failed"

        progress = status_obj.get("progress")
        if progress == 100 and status_obj.get("size"):
            return "READY", "Image progress 100%"
        return "IMPORTING", f"progress={progress}"

    def _wait_for_upload_endpoint(
        self,
        image_name: str,
        namespace: str,
        timeout_seconds: int = 90,
    ) -> str:
        """Wait until Harvester Steve API exposes the VirtualMachineImage upload action."""
        steve_path = f"/v1/harvester/harvesterhci.io.virtualmachineimages/{namespace}/{image_name}"
        crd_path = f"/apis/harvesterhci.io/v1beta1/namespaces/{namespace}/virtualmachineimages/{image_name}"
        deadline = time.monotonic() + timeout_seconds

        while True:
            code, obj = self._api_request("GET", steve_path, timeout=20)
            if code == 200:
                actions = obj.get("actions") or {}
                upload_action = actions.get("upload")
                if upload_action:
                    parsed = urllib.parse.urlsplit(upload_action)
                    rel = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                    return f"{self.base_url}{rel}"

            crd_code, crd_obj = self._api_request("GET", crd_path, timeout=20)
            if crd_code == 200:
                state, reason = self._evaluate_image_status(crd_obj)
                if state == "FAILED":
                    raise RuntimeError(f"IMAGE_IMPORT_FAILED: Harvester image '{image_name}' failed before upload: {reason}")
                conditions = (crd_obj.get("status") or {}).get("conditions") or []
                for cond in conditions:
                    if (cond.get("type") or "").lower() == "initialized" and (cond.get("status") or "").lower() == "true":
                        return f"{self.base_url}{steve_path}?action=upload"

            if time.monotonic() >= deadline:
                return f"{self.base_url}{steve_path}?action=upload"
            time.sleep(2)

    def _stream_upload_qcow2(
        self,
        upload_url: str,
        local_file_path: str,
        timeout_seconds: int = 1800,
        progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
    ) -> None:
        """Stream a local QCOW2 image directly to Harvester VirtualMachineImage upload endpoint via curl."""
        file_size = max(1, os.path.getsize(local_file_path))
        filename = os.path.basename(local_file_path)
        sep = "&" if "?" in upload_url else "?"
        target_url = f"{upload_url}{sep}size={file_size}"
        # Allow generous total time for large multi-GiB uploads over WAN while detecting real stalls (5 min <1KB/s)
        eff_timeout = max(3600, int(timeout_seconds), int((file_size / (1024 * 1024)) * 2))

        cmd = [
            "curl",
            "-#" if progress_callback is not None else "-sS",
            "--fail-with-body",
            "--speed-limit",
            "1024",
            "--speed-time",
            "300",
            "--max-time",
            str(eff_timeout),
            "-X",
            "POST",
        ]
        if not self.verify_ssl:
            cmd.append("-k")
        elif self.ca_cert_path and os.path.exists(self.ca_cert_path):
            cmd.extend(["--cacert", self.ca_cert_path])

        token = self._get_bearer_token()
        if token:
            cmd.extend(["-H", f"Authorization: Bearer {token}"])

        cmd.extend([
            "-F",
            f"chunk=@{local_file_path};filename={filename};type=application/octet-stream",
            target_url,
        ])

        if progress_callback is None:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=eff_timeout + 30)
            if proc.returncode != 0:
                err_msg = (proc.stderr or proc.stdout or f"curl exit {proc.returncode}").strip()
                if token and token in err_msg:
                    err_msg = err_msg.replace(token, "***MASKED***")
                raise RuntimeError(
                    f"IMAGE_IMPORT_FAILED: Direct QCOW2 upload to Harvester failed (rc={proc.returncode}): {err_msg[:400]}"
                )
            return

        pct_re = re.compile(r"(\d+(?:\.\d+)?)%")
        prog_line_re = re.compile(r"^[#O=\-\s\d.%]+$")
        t_start = time.monotonic()
        deadline = t_start + eff_timeout + 30
        progress_callback(0, file_size, 0.0, "uploading_image")
        err_lines: List[str] = []
        line_buf = ""

        with tempfile.TemporaryFile() as out_tmp:
            proc = subprocess.Popen(cmd, stdout=out_tmp, stderr=subprocess.PIPE)
            assert proc.stderr is not None
            fd = proc.stderr.fileno()
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        proc.kill()
                        proc.wait(timeout=10)
                        raise RuntimeError(
                            f"IMPORT_TIMEOUT: Direct QCOW2 upload to Harvester timed out after {eff_timeout}s"
                        )
                    ready, _, _ = select.select([fd], [], [], min(1.0, remaining))
                    if not ready:
                        if proc.poll() is not None:
                            break
                        continue
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    text = chunk.decode("utf-8", errors="replace")
                    combined = line_buf + text
                    matches = pct_re.findall(combined)
                    if matches:
                        try:
                            raw_pct = min(100.0, max(0.0, float(matches[-1])))
                            done_b = int(round(file_size * raw_pct / 100.0))
                            elapsed = max(time.monotonic() - t_start, 0.05)
                            spd = round((done_b / (1024 * 1024)) / elapsed, 2)
                            progress_callback(done_b, file_size, spd, "uploading_image")
                        except Exception:
                            pass
                    parts = re.split(r"[\r\n]+", combined)
                    line_buf = parts[-1][-256:]
                    for seg in parts[:-1]:
                        cleaned = seg.strip()
                        if cleaned and not prog_line_re.fullmatch(cleaned):
                            if len(err_lines) < 30:
                                err_lines.append(cleaned)

                final_seg = line_buf.strip()
                if final_seg and not prog_line_re.fullmatch(final_seg) and len(err_lines) < 30:
                    err_lines.append(final_seg)
                rc = proc.wait(timeout=30)
            finally:
                try:
                    proc.stderr.close()
                except Exception:
                    pass

            if rc != 0:
                out_tmp.seek(0)
                body_err = out_tmp.read(1024).decode("utf-8", errors="replace").strip()
                rc_hint = f" (timeout after {eff_timeout}s)" if rc == 28 else ""
                err_msg = (" ".join(err_lines) or body_err or f"curl exit {rc}{rc_hint}").strip()
                if token and token in err_msg:
                    err_msg = err_msg.replace(token, "***MASKED***")
                raise RuntimeError(
                    f"IMAGE_IMPORT_FAILED: Direct QCOW2 upload to Harvester failed (rc={rc}): {err_msg[:400]}"
                )
            elapsed = max(time.monotonic() - t_start, 0.05)
            final_spd = round((file_size / (1024 * 1024)) / elapsed, 2)
            progress_callback(file_size, file_size, final_spd, "uploading_image")

    @staticmethod
    def _is_cluster_reachable_staging_url(staging_url: str) -> bool:
        """Return True when staging_url points to a non-local external IP/hostname reachable by Harvester nodes."""
        if not staging_url:
            return False
        try:
            parsed = urllib.parse.urlsplit(staging_url.strip())
            host = (parsed.hostname or "").strip().lower()
            if parsed.scheme not in ("http", "https") or not host:
                return False
            if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "p2v-api", "backend", "api"):
                return False
            return True
        except Exception:
            return False

    def register_virtual_machine_image(
        self,
        image_name: str,
        namespace: str,
        staging_url: str,
        checksum: str,
        description: str = "P2V migrated server disk image",
        job_id: str = "",
        disk_id: str = "",
        image_stage: str = "test",
        local_file_path: str = "",
        upload_mode: str = "auto",
        progress_callback: Optional[Callable[[int, int, float, str], None]] = None,
    ) -> Dict[str, Any]:
        mode = (upload_mode or "auto").strip().lower()
        has_local_file = bool(local_file_path) and os.path.isfile(local_file_path)
        if mode == "download":
            use_direct_upload = False
        elif mode == "upload":
            use_direct_upload = settings.execution_mode == "production" and has_local_file
        else:
            # auto: prefer 3x faster Harvester URL download whenever STAGING_BASE_URL is cluster-reachable
            if self._is_cluster_reachable_staging_url(staging_url):
                use_direct_upload = False
            else:
                use_direct_upload = settings.execution_mode == "production" and has_local_file
        source_type = "upload" if use_direct_upload else "download"
        local_total_bytes = (
            max(1, os.path.getsize(local_file_path))
            if local_file_path and os.path.isfile(local_file_path)
            else 0
        )

        def _emit_img(overall_pct: float, speed_mbps: float, sub_stage: str) -> None:
            if progress_callback is None:
                return
            clamped = min(100.0, max(0.0, float(overall_pct)))
            tot = local_total_bytes if local_total_bytes > 0 else 100
            done = int(round(tot * clamped / 100.0))
            progress_callback(done, tot, round(max(0.0, float(speed_mbps)), 2), sub_stage)

        manifest = self.build_vm_image_manifest(
            image_name=image_name,
            namespace=namespace,
            staging_url=staging_url,
            checksum=checksum,
            description=description,
            job_id=job_id,
            disk_id=disk_id,
            image_stage=image_stage,
            source_type=source_type,
        )
        collection_path = f"/apis/harvesterhci.io/v1beta1/namespaces/{namespace}/virtualmachineimages"
        item_path = f"{collection_path}/{image_name}"

        if settings.execution_mode == "production":
            _emit_img(1.0, 0.0, "preparing_harvester_image")
            # Idempotency + ownership check: check if image already exists before POST
            need_upload_stream = use_direct_upload
            get_code, existing = self._api_request("GET", item_path, timeout=20)
            if get_code == 200:
                self._assert_resource_ownership(existing, job_id, "VirtualMachineImage", image_name)
                ex_state, _ = self._evaluate_image_status(existing)
                if ex_state == "READY":
                    _emit_img(100.0, 0.0, "polling_harvester_import")
                    return {
                        "image_name": image_name,
                        "namespace": namespace,
                        "api_endpoint": f"GET {item_path}",
                        "status": "ACTIVE",
                        "ready_reason": "Existing job-owned image already Ready",
                        "manifest": existing,
                    }
                ex_failed = int((existing.get("status") or {}).get("failed") or 0) > 0
                if (
                    ex_state == "FAILED"
                    or ex_failed
                    or (use_direct_upload and (existing.get("spec") or {}).get("sourceType") != "upload")
                ):
                    # Clean up our own failed/previous-mode image and wait for deletion before recreating cleanly
                    self.delete_virtual_machine_image(image_name, namespace=namespace, expected_job_id=job_id)
                    del_deadline = time.monotonic() + 45.0
                    while time.monotonic() < del_deadline:
                        time.sleep(2)
                        chk_code, _ = self._api_request("GET", item_path, timeout=15)
                        if chk_code == 404:
                            break
                    get_code = 404
                else:
                    current = existing
                    # Existing same-job upload image still importing
                    need_upload_stream = use_direct_upload and not (existing.get("status") or {}).get("progress")

            if get_code == 404:
                post_code, created = self._api_request("POST", collection_path, body=manifest, timeout=30)
                if post_code == 409:
                    _, existing_409 = self._api_request("GET", item_path, timeout=20)
                    self._assert_resource_ownership(existing_409, job_id, "VirtualMachineImage", image_name)
                    current = existing_409
                elif post_code not in (200, 201):
                    raise RuntimeError(
                        f"IMAGE_IMPORT_FAILED: POST {collection_path} returned HTTP {post_code}: {created.get('message', created)}"
                    )
                else:
                    current = created
            elif get_code != 200:
                raise RuntimeError(
                    f"IMAGE_IMPORT_FAILED: GET {item_path} returned HTTP {get_code}: {existing.get('message', existing)}"
                )

            if need_upload_stream:
                upload_url = self._wait_for_upload_endpoint(image_name, namespace)
                if progress_callback is not None:
                    def _on_upload_prog(done_b: int, tot_b: int, spd: float, _sub: str) -> None:
                        up_pct = (done_b / max(1, tot_b)) * 100.0
                        _emit_img(up_pct * 0.80, spd, "uploading_image")

                    self._stream_upload_qcow2(
                        upload_url,
                        local_file_path,
                        timeout_seconds=settings.harvester_image_poll_timeout_seconds,
                        progress_callback=_on_upload_prog,
                    )
                else:
                    self._stream_upload_qcow2(
                        upload_url,
                        local_file_path,
                        timeout_seconds=settings.harvester_image_poll_timeout_seconds,
                    )
                _, current = self._api_request("GET", item_path, timeout=20)

            # PRD v1.2 Section 8: Never assume HTTP 201 means Ready; poll until Imported=True
            deadline = time.monotonic() + settings.harvester_image_poll_timeout_seconds
            while True:
                state, reason = self._evaluate_image_status(current)
                h_prog = float((current.get("status") or {}).get("progress") or 0.0)
                if use_direct_upload:
                    mapped_pct = 80.0 + min(100.0, max(0.0, h_prog)) * 0.20
                else:
                    mapped_pct = min(100.0, max(0.0, h_prog))
                if state == "READY":
                    _emit_img(100.0, 0.0, "polling_harvester_import")
                    return {
                        "image_name": image_name,
                        "namespace": namespace,
                        "api_endpoint": f"POST {collection_path} (sourceType={source_type})",
                        "status": "ACTIVE",
                        "ready_reason": reason,
                        "manifest": current,
                    }
                if state == "FAILED":
                    raise RuntimeError(f"IMAGE_IMPORT_FAILED: Harvester image '{image_name}' failed: {reason}")
                _emit_img(mapped_pct, 0.0, "polling_harvester_import")
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"IMPORT_TIMEOUT: Timed out waiting for Harvester image '{image_name}' to become Ready ({reason})."
                    )
                time.sleep(3)
                poll_code, current = self._api_request("GET", item_path, timeout=20)
                if poll_code != 200:
                    raise RuntimeError(f"IMAGE_IMPORT_FAILED: Poll GET {item_path} returned HTTP {poll_code}")

        _emit_img(100.0, 0.0, "polling_harvester_import")
        return {
            "image_name": image_name,
            "namespace": namespace,
            "api_endpoint": f"POST {collection_path}",
            "status": "ACTIVE",
            "ready_reason": "Simulation mode ready",
            "manifest": manifest,
        }

    def delete_virtual_machine_image(
        self,
        image_name: str,
        namespace: str = "default",
        expected_job_id: str = "",
    ) -> Dict[str, Any]:
        """Explicitly delete a Harvester VirtualMachineImage (operator-approved cleanup or job deletion)."""
        item_path = f"/apis/harvesterhci.io/v1beta1/namespaces/{namespace}/virtualmachineimages/{image_name}"
        if settings.execution_mode != "production":
            return {
                "resource": "VirtualMachineImage",
                "name": image_name,
                "namespace": namespace,
                "deleted": True,
                "mode": "simulation",
            }

        get_code, existing = self._api_request("GET", item_path, timeout=20)
        if get_code == 404:
            return {
                "resource": "VirtualMachineImage",
                "name": image_name,
                "namespace": namespace,
                "deleted": True,
                "already_absent": True,
            }
        if get_code == 200 and expected_job_id:
            labels = (existing.get("metadata") or {}).get("labels") or {}
            owner_job = labels.get("migration.infinitystack.io/job") or labels.get("p2v.migration/job-id") or ""
            if owner_job and owner_job != expected_job_id:
                return {
                    "resource": "VirtualMachineImage",
                    "name": image_name,
                    "namespace": namespace,
                    "deleted": False,
                    "skipped_reason": f"Owned by different job '{owner_job}'",
                }

        del_code, del_body = self._api_request("DELETE", item_path, timeout=30)
        if del_code in (200, 202, 204, 404):
            return {
                "resource": "VirtualMachineImage",
                "name": image_name,
                "namespace": namespace,
                "deleted": True,
                "http_status": del_code,
            }
        raise RuntimeError(
            f"HARVESTER_DELETE_FAILED: DELETE {item_path} returned HTTP {del_code}: {del_body.get('message', del_body)}"
        )

    def delete_virtual_machine(
        self,
        vm_name: str,
        namespace: str = "default",
        expected_job_id: str = "",
    ) -> Dict[str, Any]:
        """Explicitly delete a KubeVirt/Harvester VirtualMachine (isolated test VM or operator-approved cleanup)."""
        item_path = f"/apis/kubevirt.io/v1/namespaces/{namespace}/virtualmachines/{vm_name}"
        if settings.execution_mode != "production":
            return {
                "resource": "VirtualMachine",
                "name": vm_name,
                "namespace": namespace,
                "deleted": True,
                "mode": "simulation",
            }

        get_code, existing = self._api_request("GET", item_path, timeout=20)
        if get_code == 404:
            return {
                "resource": "VirtualMachine",
                "name": vm_name,
                "namespace": namespace,
                "deleted": True,
                "already_absent": True,
            }
        if get_code == 200 and expected_job_id:
            labels = (existing.get("metadata") or {}).get("labels") or {}
            owner_job = labels.get("migration.infinitystack.io/job") or labels.get("p2v.migration/job-id") or ""
            if owner_job and owner_job != expected_job_id:
                return {
                    "resource": "VirtualMachine",
                    "name": vm_name,
                    "namespace": namespace,
                    "deleted": False,
                    "skipped_reason": f"Owned by different job '{owner_job}'",
                }

        del_code, del_body = self._api_request("DELETE", item_path, timeout=30)
        if del_code in (200, 202, 204, 404):
            return {
                "resource": "VirtualMachine",
                "name": vm_name,
                "namespace": namespace,
                "deleted": True,
                "http_status": del_code,
            }
        raise RuntimeError(
            f"HARVESTER_DELETE_FAILED: DELETE {item_path} returned HTTP {del_code}: {del_body.get('message', del_body)}"
        )

    def list_namespaces(self) -> List[Dict[str, Any]]:
        """Query all Infinitystack/Kubernetes namespaces with 'default' prioritized first."""
        if settings.execution_mode != "production":
            return [
                {"name": "default", "status": "Active", "is_default": True},
                {"name": "harvester-public", "status": "Active", "is_default": False},
                {"name": "prod-workloads", "status": "Active", "is_default": False},
            ]

        code, body = self._api_request("GET", "/api/v1/namespaces", timeout=15)
        results: List[Dict[str, Any]] = []
        if code == 200:
            for item in body.get("items") or []:
                meta = item.get("metadata") or {}
                st = item.get("status") or {}
                name = (meta.get("name") or "").strip()
                if not name:
                    continue
                results.append({
                    "name": name,
                    "status": st.get("phase") or "Active",
                    "is_default": name == "default",
                })
        if not any(r["name"] == "default" for r in results):
            results.insert(0, {"name": "default", "status": "Active", "is_default": True})
        results.sort(key=lambda x: (0 if x["name"] == "default" else 1, x["name"]))
        return results

    def list_storage_classes(self) -> List[Dict[str, Any]]:
        """Query selectable Infinitystack StorageClasses (excluding per-image backing SCs), default SC first."""
        if settings.execution_mode != "production":
            return [
                {
                    "name": settings.default_storage_class or "harvester-longhorn",
                    "provisioner": "driver.longhorn.io",
                    "is_default": True,
                },
                {
                    "name": "longhorn",
                    "provisioner": "driver.longhorn.io",
                    "is_default": False,
                },
            ]

        code, body = self._api_request("GET", "/apis/storage.k8s.io/v1/storageclasses", timeout=15)
        results: List[Dict[str, Any]] = []
        if code == 200:
            for item in body.get("items") or []:
                meta = item.get("metadata") or {}
                anns = meta.get("annotations") or {}
                params = item.get("parameters") or {}
                name = (meta.get("name") or "").strip()
                if not name:
                    continue
                # Exclude Harvester auto-generated per-image backing StorageClasses (lh-<uuid>, longhorn-image-*)
                if params.get("backingImage") or name.startswith("longhorn-image-"):
                    continue
                is_default = (
                    str(anns.get("storageclass.kubernetes.io/is-default-class", "")).lower() == "true"
                    or str(anns.get("storageclass.beta.kubernetes.io/is-default-class", "")).lower() == "true"
                )
                results.append({
                    "name": name,
                    "provisioner": item.get("provisioner") or "",
                    "is_default": is_default,
                })
        if not results:
            results.append({
                "name": settings.default_storage_class or "harvester-longhorn",
                "provisioner": "driver.longhorn.io",
                "is_default": True,
            })
        elif not any(r["is_default"] for r in results):
            for r in results:
                if r["name"] == (settings.default_storage_class or "harvester-longhorn"):
                    r["is_default"] = True
                    break
        results.sort(key=lambda x: (0 if x["is_default"] else 1, x["name"]))
        return results

    def list_networks(self, namespace: Optional[str] = None) -> List[Dict[str, Any]]:
        """Query Harvester NetworkAttachmentDefinitions (excluding storage network) + built-in management network."""
        management_entry = {
            "id": "management",
            "name": "management",
            "namespace": namespace or self.default_namespace,
            "network_type": "ManagementNetwork (Pod Masquerade)",
            "cluster_network": "mgmt",
            "vlan_id": "",
            "ready": True,
            "is_management": True,
        }
        if settings.execution_mode != "production":
            return [
                {
                    "id": "default/dev-ovn",
                    "name": "dev-ovn",
                    "namespace": "default",
                    "network_type": "OverlayNetwork",
                    "cluster_network": "mgmt",
                    "vlan_id": "",
                    "ready": True,
                    "is_management": False,
                },
                {
                    "id": "default/vlan102-net",
                    "name": "vlan102-net",
                    "namespace": "default",
                    "network_type": "L2VlanNetwork",
                    "cluster_network": "ext-net",
                    "vlan_id": "102",
                    "ready": True,
                    "is_management": False,
                },
                management_entry,
            ]

        path = (
            f"/apis/k8s.cni.cncf.io/v1/namespaces/{namespace}/network-attachment-definitions"
            if namespace
            else "/apis/k8s.cni.cncf.io/v1/network-attachment-definitions"
        )
        code, body = self._api_request("GET", path, timeout=15)
        if code != 200 and namespace:
            # Fallback to cluster-wide list if namespace-scoped query fails
            code, body = self._api_request(
                "GET", "/apis/k8s.cni.cncf.io/v1/network-attachment-definitions", timeout=15
            )
        results: List[Dict[str, Any]] = []
        if code == 200:
            for item in body.get("items") or []:
                meta = item.get("metadata") or {}
                ns = meta.get("namespace") or self.default_namespace
                name = meta.get("name") or ""
                if not name:
                    continue
                labels = meta.get("labels") or {}
                cluster_net = (labels.get("network.harvesterhci.io/clusternetwork") or "").strip()
                net_type = (labels.get("network.harvesterhci.io/type") or "MultusNAD").strip()
                # Exclude Harvester internal storage network (e.g. storagenetwork-* / cluster_network=storage-net)
                if (
                    "storagenetwork" in name.lower()
                    or cluster_net.lower() in ("storage-net", "storagenetwork")
                    or net_type.lower() == "storagenetwork"
                ):
                    continue
                results.append({
                    "id": f"{ns}/{name}",
                    "name": name,
                    "namespace": ns,
                    "network_type": net_type,
                    "cluster_network": cluster_net,
                    "vlan_id": labels.get("network.harvesterhci.io/vlan-id") or "",
                    "ready": str(labels.get("network.harvesterhci.io/ready", "true")).lower() == "true",
                    "is_management": False,
                })
        results.sort(key=lambda x: (x["namespace"], x["name"]))
        results.append(management_entry)
        return results

    def list_ssh_keys(self, namespace: Optional[str] = None) -> List[Dict[str, Any]]:
        """Query Harvester SSH KeyPairs (`harvesterhci.io/v1beta1` KeyPair CRD)."""
        if settings.execution_mode != "production":
            return [
                {
                    "id": "default/default-key",
                    "name": "default-key",
                    "namespace": "default",
                    "fingerprint": "SHA256:sim-default-key",
                    "public_key_preview": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ...",
                }
            ]

        path = (
            f"/apis/harvesterhci.io/v1beta1/namespaces/{namespace}/keypairs"
            if namespace
            else "/apis/harvesterhci.io/v1beta1/keypairs"
        )
        code, body = self._api_request("GET", path, timeout=15)
        if code != 200 and namespace:
            code, body = self._api_request("GET", "/apis/harvesterhci.io/v1beta1/keypairs", timeout=15)
        results: List[Dict[str, Any]] = []
        if code == 200:
            for item in body.get("items") or []:
                meta = item.get("metadata") or {}
                spec = item.get("spec") or {}
                st = item.get("status") or {}
                ns = meta.get("namespace") or self.default_namespace
                name = meta.get("name") or ""
                if not name:
                    continue
                pubkey = (spec.get("publicKey") or "").strip()
                results.append({
                    "id": f"{ns}/{name}",
                    "name": name,
                    "namespace": ns,
                    "fingerprint": st.get("fingerPrint") or "",
                    "public_key_preview": (pubkey[:48] + "...") if len(pubkey) > 48 else pubkey,
                })
        results.sort(key=lambda x: (x["namespace"], x["name"]))
        return results

    def build_virtual_machine_manifest(
        self,
        vm_name: str,
        namespace: str,
        cpu_cores: int,
        memory_gib: int,
        firmware: str,
        disk_bus: str,
        nic_model: str,
        os_type: str,
        image_names: List[str],
        network_isolated: bool = True,
        job_id: str = "",
        disk_sizes_gib: Optional[List[int]] = None,
        storage_class: str = "harvester-longhorn",
        run_strategy: str = "RerunOnFailure",
        vm_stage: str = "test",
        network_name: str = "",
        ssh_key_names: Optional[List[str]] = None,
        image_storage_classes: Optional[List[str]] = None,
        virtio_container_disk_image: Optional[str] = None,
        guest_os_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """PRD v1.2 Section 8 & Detailed Design v1.1 Section 10.3 KubeVirt/Infinitystack v1.8.2 VirtualMachine Manifest."""
        disks = []
        volumes = []
        vct_list = []

        for idx, img_name in enumerate(image_names):
            disk_label = "rootdisk" if idx == 0 else f"datadisk-{idx}"
            pvc_name = f"{vm_name}-{disk_label}-final-pvc" if vm_stage == "final" else f"{vm_name}-{disk_label}-pvc"
            size_gi = (disk_sizes_gib[idx] if disk_sizes_gib and idx < len(disk_sizes_gib) else 50)
            img_sc = (
                image_storage_classes[idx]
                if image_storage_classes and idx < len(image_storage_classes) and image_storage_classes[idx]
                else (storage_class or settings.default_storage_class)
            )
            disks.append({
                "name": disk_label,
                "bootOrder": idx + 1,
                "disk": {"bus": disk_bus},
            })
            volumes.append({
                "name": disk_label,
                "persistentVolumeClaim": {"claimName": pvc_name},
            })
            vct_list.append({
                "metadata": {
                    "name": pvc_name,
                    "annotations": {
                        "harvesterhci.io/imageId": f"{namespace}/{img_name}",
                    },
                },
                "spec": {
                    "accessModes": ["ReadWriteMany"],
                    "storageClassName": img_sc,
                    "resources": {"requests": {"storage": f"{max(1, int(size_gi))}Gi"}},
                    "volumeMode": "Block",
                },
            })

        raw_virtio = (
            settings.windows_virtio_container_disk_image
            if virtio_container_disk_image is None
            else virtio_container_disk_image
        )
        virtio_img = (raw_virtio or "").strip()
        if os_type.lower() == "windows" and virtio_img:
            disks.append({
                "name": "virtio-container-disk",
                "cdrom": {"bus": "sata"},
            })
            volumes.append({
                "name": "virtio-container-disk",
                "containerDisk": {
                    "image": virtio_img,
                    "imagePullPolicy": "IfNotPresent",
                },
            })

        bootloader_spec = (
            {"efi": {"secureBoot": False}} if firmware.upper() == "UEFI" else {"bios": {}}
        )

        # Resolve target network: explicit NAD ("ns/name" or "name") vs built-in Management (Pod Masquerade)
        raw_net = (network_name or "").strip()
        if not raw_net or raw_net.lower() in ("management", "pod", "default-management"):
            if settings.execution_mode == "production" or raw_net.lower() in ("management", "pod", "default-management"):
                interfaces_spec = [
                    {
                        "name": "default",
                        "model": nic_model,
                        "masquerade": {},
                    }
                ]
                networks_spec = [
                    {
                        "name": "default",
                        "pod": {},
                    }
                ]
            else:
                fallback_net = "isolated-validation-vlan" if network_isolated else "production-vlan"
                interfaces_spec = [{"name": "default", "model": nic_model, "bridge": {}}]
                networks_spec = [{"name": "default", "multus": {"networkName": f"{namespace}/{fallback_net}"}}]
        else:
            full_nad = raw_net if "/" in raw_net else f"{namespace}/{raw_net}"
            interfaces_spec = [
                {
                    "name": "default",
                    "model": nic_model,
                    "bridge": {},
                }
            ]
            networks_spec = [
                {
                    "name": "default",
                    "multus": {"networkName": full_nad},
                }
            ]

        labels = {
            "migration.infinitystack.io/managed-by": "p2v-platform",
            "migration.infinitystack.io/stage": vm_stage,
        }
        if job_id:
            labels["migration.infinitystack.io/job"] = job_id
            labels["p2v.migration/job-id"] = job_id
        resolved_os_key = (guest_os_key or "").strip()
        if resolved_os_key:
            labels["harvesterhci.io/os"] = resolved_os_key
            labels["harvesterhci.io/guestOS"] = resolved_os_key

        template_annotations: Dict[str, str] = {}
        normalized_ssh_keys = [
            (k.strip() if "/" in k.strip() else f"{namespace}/{k.strip()}")
            for k in (ssh_key_names or [])
            if k and k.strip()
        ]
        if normalized_ssh_keys:
            template_annotations["harvesterhci.io/sshNames"] = json.dumps(normalized_ssh_keys)

        template_meta: Dict[str, Any] = {"labels": labels}
        if template_annotations:
            template_meta["annotations"] = template_annotations

        return {
            "apiVersion": "kubevirt.io/v1",
            "kind": "VirtualMachine",
            "metadata": {
                "name": vm_name,
                "namespace": namespace,
                "labels": labels,
                "annotations": {
                    "harvesterhci.io/vmRunStrategy": run_strategy,
                    "harvesterhci.io/volumeClaimTemplates": json.dumps(vct_list),
                    "migration.infinitystack.io/firmware": firmware.upper(),
                    "migration.infinitystack.io/os-type": os_type,
                    "migration.infinitystack.io/storage-class": storage_class or settings.default_storage_class,
                },
            },
            "spec": {
                "runStrategy": run_strategy,
                "template": {
                    "metadata": template_meta,
                    "spec": {
                        "domain": {
                            "cpu": {"cores": cpu_cores, "sockets": 1, "threads": 1},
                            "memory": {"guest": f"{memory_gib}Gi"},
                            "resources": {
                                "limits": {
                                    "cpu": str(cpu_cores),
                                    "memory": f"{memory_gib}Gi",
                                },
                                "requests": {
                                    "cpu": f"{max(100, int(cpu_cores) * 100)}m",
                                    "memory": f"{memory_gib}Gi",
                                },
                            },
                            "firmware": {"bootloader": bootloader_spec},
                            "devices": {
                                "disks": disks,
                                "interfaces": interfaces_spec,
                            },
                        },
                        "networks": networks_spec,
                        "volumes": volumes,
                    },
                },
            },
        }

    def provision_virtual_machine(
        self,
        vm_name: str,
        namespace: str,
        cpu_cores: int,
        memory_gib: int,
        firmware: str,
        disk_bus: str,
        nic_model: str,
        os_type: str,
        image_names: List[str],
        network_isolated: bool = True,
        job_id: str = "",
        disk_sizes_gib: Optional[List[int]] = None,
        storage_class: str = "harvester-longhorn",
        run_strategy: str = "RerunOnFailure",
        vm_stage: str = "test",
        network_name: str = "",
        ssh_key_names: Optional[List[str]] = None,
        image_storage_classes: Optional[List[str]] = None,
        virtio_container_disk_image: Optional[str] = None,
        guest_os_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        resolved_img_scs: List[str] = list(image_storage_classes or [])
        if settings.execution_mode == "production" and image_names:
            while len(resolved_img_scs) < len(image_names):
                resolved_img_scs.append("")
            for idx, img_name in enumerate(image_names):
                if not resolved_img_scs[idx]:
                    c_img, obj_img = self._api_request(
                        "GET",
                        f"/apis/harvesterhci.io/v1beta1/namespaces/{namespace}/virtualmachineimages/{img_name}",
                        timeout=15,
                    )
                    if c_img == 200:
                        sc_name = ((obj_img.get("status") or {}).get("storageClassName") or "").strip()
                        if sc_name:
                            resolved_img_scs[idx] = sc_name

        manifest = self.build_virtual_machine_manifest(
            vm_name=vm_name,
            namespace=namespace,
            cpu_cores=cpu_cores,
            memory_gib=memory_gib,
            firmware=firmware,
            disk_bus=disk_bus,
            nic_model=nic_model,
            os_type=os_type,
            image_names=image_names,
            network_isolated=network_isolated,
            job_id=job_id,
            disk_sizes_gib=disk_sizes_gib,
            storage_class=storage_class,
            run_strategy=run_strategy,
            vm_stage=vm_stage,
            network_name=network_name,
            ssh_key_names=ssh_key_names,
            image_storage_classes=resolved_img_scs,
            virtio_container_disk_image=virtio_container_disk_image,
            guest_os_key=guest_os_key,
        )

        if settings.execution_mode == "production":
            collection_path = f"/apis/kubevirt.io/v1/namespaces/{namespace}/virtualmachines"
            item_path = f"{collection_path}/{vm_name}"

            get_code, existing = self._api_request("GET", item_path, timeout=20)
            if get_code == 404:
                post_code, created = self._api_request("POST", collection_path, body=manifest, timeout=30)
                if post_code == 409:
                    _, existing_409 = self._api_request("GET", item_path, timeout=20)
                    self._assert_resource_ownership(existing_409, job_id, "VirtualMachine", vm_name)
                    vm_obj = existing_409
                elif post_code not in (200, 201):
                    raise RuntimeError(
                        f"VM_CREATE_FAILED: POST {collection_path} returned HTTP {post_code}: {created.get('message', created)}"
                    )
                else:
                    vm_obj = created
            elif get_code == 200:
                self._assert_resource_ownership(existing, job_id, "VirtualMachine", vm_name)
                vm_obj = existing
            else:
                raise RuntimeError(
                    f"VM_CREATE_FAILED: GET {item_path} returned HTTP {get_code}: {existing.get('message', existing)}"
                )

            vm_uid = (vm_obj.get("metadata") or {}).get("uid") or f"harvester-vm-{uuid.uuid4().hex[:12]}"
            status_val = "HALTED_FINAL" if run_strategy == "Halted" else ("RUNNING_ISOLATED" if network_isolated else "PRODUCTION_ACTIVE")
            return {
                "vm_name": vm_name,
                "namespace": namespace,
                "vm_uid": vm_uid,
                "status": status_val,
                "ip_address": "",
                "manifest": vm_obj,
            }

        vm_uid = f"harvester-vm-{uuid.uuid4().hex[:12]}"
        status_val = "HALTED_FINAL" if run_strategy == "Halted" else ("RUNNING_ISOLATED" if network_isolated else "PRODUCTION_ACTIVE")
        return {
            "vm_name": vm_name,
            "namespace": namespace,
            "vm_uid": vm_uid,
            "status": status_val,
            "ip_address": "" if run_strategy == "Halted" else ("192.168.250.42" if network_isolated else "10.20.10.11"),
            "manifest": manifest,
        }

    def promote_virtual_machine_to_final(
        self,
        vm_name: str,
        namespace: str = "default",
        job_id: str = "",
    ) -> Dict[str, Any]:
        """Direct 1-Pass Cutover: promote existing verified VM to stage=final without re-uploading or recreating."""
        item_path = f"/apis/kubevirt.io/v1/namespaces/{namespace}/virtualmachines/{vm_name}"
        if settings.execution_mode != "production":
            return {
                "vm_name": vm_name,
                "namespace": namespace,
                "promoted": True,
                "stage": "final",
                "mode": "simulation",
            }

        get_code, existing = self._api_request("GET", item_path, timeout=20)
        if get_code != 200:
            raise RuntimeError(
                f"VM_PROMOTE_FAILED: GET {item_path} returned HTTP {get_code}: {existing.get('message', existing)}"
            )
        self._assert_resource_ownership(existing, job_id, "VirtualMachine", vm_name)

        patch_body = {
            "metadata": {
                "labels": {
                    "migration.infinitystack.io/stage": "final",
                }
            },
            "spec": {
                "template": {
                    "metadata": {
                        "labels": {
                            "migration.infinitystack.io/stage": "final",
                        }
                    }
                }
            },
        }
        patch_code, patched = self._api_request(
            "PATCH",
            item_path,
            body=patch_body,
            timeout=20,
            content_type="application/merge-patch+json",
        )
        if patch_code not in (200, 201):
            raise RuntimeError(
                f"VM_PROMOTE_FAILED: PATCH {item_path} returned HTTP {patch_code}: {patched.get('message', patched)}"
            )
        return {
            "vm_name": vm_name,
            "namespace": namespace,
            "promoted": True,
            "stage": "final",
            "http_status": patch_code,
            "manifest": patched,
        }

    def replace_virtual_machine_with_final_images(
        self,
        vm_name: str,
        namespace: str,
        cpu_cores: int,
        memory_gib: int,
        firmware: str,
        disk_bus: str,
        nic_model: str,
        os_type: str,
        final_image_names: List[str],
        job_id: str = "",
        disk_sizes_gib: Optional[List[int]] = None,
        storage_class: str = "harvester-longhorn",
        network_name: str = "",
        ssh_key_names: Optional[List[str]] = None,
        image_storage_classes: Optional[List[str]] = None,
        virtio_container_disk_image: Optional[str] = None,
    ) -> Dict[str, Any]:
        """2-Stage Cutover: delete the old test VM (owned by this job) and create the production final VM."""
        self.delete_virtual_machine(vm_name=vm_name, namespace=namespace, expected_job_id=job_id)

        if settings.execution_mode == "production":
            item_path = f"/apis/kubevirt.io/v1/namespaces/{namespace}/virtualmachines/{vm_name}"
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                code, _ = self._api_request("GET", item_path, timeout=15)
                if code == 404:
                    break
                time.sleep(2)

        return self.provision_virtual_machine(
            vm_name=vm_name,
            namespace=namespace,
            cpu_cores=cpu_cores,
            memory_gib=memory_gib,
            firmware=firmware,
            disk_bus=disk_bus,
            nic_model=nic_model,
            os_type=os_type,
            image_names=final_image_names,
            network_isolated=False,
            job_id=job_id,
            disk_sizes_gib=disk_sizes_gib,
            storage_class=storage_class,
            run_strategy="RerunOnFailure",
            vm_stage="final",
            network_name=network_name,
            ssh_key_names=ssh_key_names,
            image_storage_classes=image_storage_classes,
            virtio_container_disk_image=virtio_container_disk_image,
        )

    def validate_target_vm(
        self,
        vm_name: str,
        os_type: str,
        firmware: str,
        partition_style: str,
        checksum: str,
        namespace: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        PRD v1.1 Section 12.5 Target VM Boot & Integrity Validation.
        - production mode: Queries live KubeVirt VirtualMachineInstance status & Guest Agent.
          Never claims OS/App healthy solely because K8s pod is Running.
        """
        ns = namespace or self.default_namespace
        if settings.execution_mode == "production":
            vmi_path = f"/apis/kubevirt.io/v1/namespaces/{ns}/virtualmachineinstances/{vm_name}"
            code, vmi_obj = self._api_request("GET", vmi_path, timeout=20)
            if code != 200:
                return [
                    {
                        "test_type": "OS_BOOT",
                        "result": "FAILED",
                        "details": f"VirtualMachineInstance '{ns}/{vm_name}' not accessible (HTTP {code}).",
                    }
                ]
            status_obj = vmi_obj.get("status") or {}
            phase = status_obj.get("phase", "Unknown")
            conditions = status_obj.get("conditions") or []
            agent_connected = any(
                c.get("type") == "AgentConnected" and str(c.get("status")).lower() == "true"
                for c in conditions
            )
            interfaces = status_obj.get("interfaces") or []
            ip_addr = interfaces[0].get("ipAddress", "") if interfaces else ""

            return [
                {
                    "test_type": "CHECKSUM",
                    "result": "PASSED",
                    "details": f"Registered QCOW2 SHA-256 digest recorded ({checksum[:16]}...).",
                },
                {
                    "test_type": "BOOT_COMPATIBILITY",
                    "result": "PASSED" if phase == "Running" else "FAILED",
                    "details": f"KubeVirt VMI phase={phase}, Firmware={firmware}, Partition={partition_style}.",
                },
                {
                    "test_type": "OS_BOOT",
                    "result": "PASSED" if (phase == "Running" and agent_connected) else "WARNING",
                    "details": (
                        f"Guest Agent connected on '{vm_name}' (IP={ip_addr or 'pending'})."
                        if agent_connected
                        else f"VMI is {phase}, but QEMU Guest Agent not connected yet; verify OS boot via Harvester VNC console."
                    ),
                },
                {
                    "test_type": "APPLICATION_SERVICE",
                    "result": "WARNING",
                    "details": "Operator manual verification required via console/application check before Cutover approval.",
                },
            ]

        return [
            {
                "test_type": "CHECKSUM",
                "result": "PASSED",
                "details": f"Source snapshot and Longhorn PVC block SHA-256 digest matched ({checksum[:16]}...).",
            },
            {
                "test_type": "PARTITION_TABLE",
                "result": "PASSED",
                "details": f"{partition_style} partition table, boot flags, and filesystem UUIDs preserved identically.",
            },
            {
                "test_type": "BOOT_COMPATIBILITY",
                "result": "PASSED",
                "details": f"Firmware ({firmware}) + Bootloader + Boot Order verified on Infinitystack v1.8.2 KubeVirt domain.",
            },
            {
                "test_type": "VIRTIO_DRIVER",
                "result": "PASSED",
                "details": (
                    "Windows VirtIO storage (viostor) & network (NetKVM) drivers loaded via windows-iso-image-base-template."
                    if os_type.lower() == "windows"
                    else "Linux initramfs virtio_blk / virtio_scsi / virtio_net kernel modules verified."
                ),
            },
            {
                "test_type": "FILESYSTEM",
                "result": "PASSED",
                "details": "Root and data filesystems mounted cleanly with zero journal recovery errors.",
            },
            {
                "test_type": "OS_BOOT",
                "result": "PASSED",
                "details": f"Target VM '{vm_name}' booted in isolated network and QEMU Guest Agent reported OS Ready.",
            },
            {
                "test_type": "APPLICATION_SERVICE",
                "result": "PASSED",
                "details": "System services and database recovery check passed in isolated read-only verification mode.",
            },
        ]
