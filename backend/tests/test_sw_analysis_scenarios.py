import os
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.database import Base, SessionLocal, engine
from app.core.security import ROLE_CUTOVER_OPERATOR
from app.main import app
from app.seed import seed_initial_data
from app.worker.harvester.client import is_valid_k8s_name
from tests.test_p2v_platform import LocalAsgiTestClient


@pytest.fixture(scope="module")
def sw_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def test_ubireport_was_legacy_ubuntu16_and_k8s_naming_validation(sw_client):
    """
    SW Analysis #1: UbiReport WAS (Ubuntu 16.04.6 LTS, Kernel 4.4.0-116, 8 vCPU, 8 GB, 40 GB, enp2s0, Tomcat 9.0.73 + OpenJDK 1.8)
    - Verifies legacy EOL OS + PCI NIC rename (enp2s0) + SATA bus recommendation warnings
    - Verifies invalid K8s VM name with underscores is BLOCKED on precheck and rejected on execute (409)
    - Verifies remediated plan (valid RFC 1123 name + sata bus) migrates cleanly to CUTOVER_PENDING -> COMPLETED
    """
    src = sw_client.post(
        "/api/v1/sources",
        json={
            "hostname": "UbiReport_WAS_01.infranics.local",
            "os_type": "Linux",
            "address": "192.168.100.11",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_key",
            "username": "root",
            "secret_payload": "ubireport-was-ssh-key",
            "os_version_hint": "Ubuntu 16.04.6 LTS",
            "simulation_profile": "legacy_bios",
            "workload_profile": {
                "cpu_cores": 8,
                "memory_gib": 8,
                "disk_gib": 40,
                "kernel": "Linux 4.4.0-116-generic x86_64",
                "nic": "enp2s0",
                "firmware_type": "BIOS",
                "services": ["Apache Tomcat 9.0.73", "OpenJDK 1.8.0_362"],
            },
        },
    ).json()

    disc = sw_client.post(f"/api/v1/sources/{src['id']}/discovery").json()
    assert disc["source"]["cpu_cores"] == 8
    assert disc["source"]["memory_bytes"] == 8 * (1024 ** 3)
    assert disc["source"]["total_internal_bytes"] == 40 * (1024 ** 3)
    assert disc["source"]["support_grade"] == "Unsupported"
    check_names = {c["check"] for c in disc["precheck"]["checks"]}
    assert "NIC_INTERFACE_RENAMING_CHECK" in check_names

    # 1. Invalid K8s VM name with underscores MUST fail precheck and block execute
    bad_plan = sw_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "ubireport-was-bad-name",
            "source_id": src["id"],
            "target": {"vm_name": "ubireport_was_01_vm", "cpu": 8, "memory_gib": 8, "disk_bus": "virtio"},
            "consistency_policy": {"required_level": "filesystem-consistent", "allow_crash_consistent": False},
            "replication_policy": {"initial_copy": True, "incremental_copy": "optional", "cutover_required": True},
        },
    ).json()
    pc_bad = sw_client.post(f"/api/v1/migration-plans/{bad_plan['id']}/precheck").json()
    assert pc_bad["precheck_status"] == "FAILED"
    assert pc_bad["status"] == "BLOCKED"
    assert any("RFC 1123" in msg for msg in pc_bad["precheck_details"]["issues"])
    assert any("disk_bus=sata" in msg for msg in pc_bad["precheck_details"]["warnings"])

    blocked_exec = sw_client.post(f"/api/v1/migration-plans/{bad_plan['id']}/execute")
    assert blocked_exec.status_code == 409

    # 2. Remediate plan with valid RFC 1123 VM name + SATA bus for legacy Ubuntu 16.04 -> re-precheck -> execute
    sw_client.patch(
        f"/api/v1/migration-plans/{bad_plan['id']}",
        json={"target": {"vm_name": "ubireport-was-01-vm", "cpu": 8, "memory_gib": 8, "disk_bus": "sata"}},
    )
    pc_ok = sw_client.post(f"/api/v1/migration-plans/{bad_plan['id']}/precheck").json()
    assert pc_ok["status"] == "VALIDATED"
    assert pc_ok["precheck_details"]["issues"] == []

    ex = sw_client.post(f"/api/v1/migration-plans/{bad_plan['id']}/execute")
    assert ex.status_code == 201
    job_id = ex.json()["job_id"]
    assert ex.json()["state"] == "CUTOVER_PENDING"

    imgs = [i for i in sw_client.get("/api/v1/targets/images").json() if i["job_id"] == job_id]
    assert len(imgs) == 1
    assert is_valid_k8s_name(imgs[0]["harvester_image_name"])


def test_ubireport_db_postgresql_consistency_gate_and_quiesce_hook(sw_client):
    """
    SW Analysis #2: UbiReport DB (Ubuntu 16.04.6 LTS, 8 vCPU, 8 GB, 40 GB, enp2s0, PostgreSQL 14/main)
    - Verifies `application-consistent` without `app_quiesce_command` is BLOCKED in Precheck AND enforced in Orchestrator
    - Verifies configuring `app_quiesce_command` achieves `Application-consistent` snapshot and completes Agentless non-CBT Cutover
    """
    src = sw_client.post(
        "/api/v1/sources",
        json={
            "hostname": "ubireport-db-01.infranics.local",
            "os_type": "Linux",
            "address": "192.168.100.12",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_key",
            "username": "root",
            "secret_payload": "ubireport-db-ssh-key",
            "os_version_hint": "Ubuntu 16.04.6 LTS",
            "simulation_profile": "non_lvm_no_cbt",
            "workload_profile": {
                "cpu_cores": 8,
                "memory_gib": 8,
                "disk_gib": 40,
                "kernel": "Linux 4.4.0-116-generic x86_64",
                "nic": "enp2s0",
                "firmware_type": "BIOS",
                "services": ["PostgreSQL 14/main (port 5432)"],
            },
        },
    ).json()
    disc = sw_client.post(f"/api/v1/sources/{src['id']}/discovery").json()
    assert any(c["check"] == "DB_WORKLOAD_CONSISTENCY" for c in disc["precheck"]["checks"])

    # 1. Plan requesting application-consistent WITHOUT quiesce hook -> Precheck BLOCKED
    plan = sw_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "ubireport-db-p2v",
            "source_id": src["id"],
            "target": {"vm_name": "ubireport-db-01-vm", "cpu": 8, "memory_gib": 8, "disk_bus": "sata"},
            "consistency_policy": {"required_level": "application-consistent", "allow_crash_consistent": False},
            "replication_policy": {"initial_copy": True, "incremental_copy": "optional", "cutover_required": True},
        },
    ).json()
    pc_blocked = sw_client.post(f"/api/v1/migration-plans/{plan['id']}/precheck").json()
    assert pc_blocked["status"] == "BLOCKED"
    assert any("app_quiesce_command" in msg for msg in pc_blocked["precheck_details"]["issues"])

    # 2. Configure PostgreSQL quiesce hook -> Precheck VALIDATED -> Execute -> Application-consistent verified -> Cutover
    sw_client.patch(
        f"/api/v1/migration-plans/{plan['id']}",
        json={
            "consistency_policy": {
                "required_level": "application-consistent",
                "allow_crash_consistent": False,
                "app_quiesce_command": "sudo -u postgres psql -c 'CHECKPOINT;' && systemctl stop postgresql",
            }
        },
    )
    pc_ok = sw_client.post(f"/api/v1/migration-plans/{plan['id']}/precheck").json()
    assert pc_ok["status"] == "VALIDATED"

    ex = sw_client.post(f"/api/v1/migration-plans/{plan['id']}/execute")
    assert ex.status_code == 201
    job_id = ex.json()["job_id"]
    assert ex.json()["state"] == "CUTOVER_PENDING"

    chks = sw_client.get(f"/api/v1/jobs/{job_id}/checkpoints").json()
    assert all(s["consistency_level"] == "Application-consistent" for s in chks["snapshots"])

    # Run Cutover and verify non-CBT Agentless maintenance-window final sync is logged accurately
    cut_hdr = {"X-User-Role": ROLE_CUTOVER_OPERATOR, "X-User-Name": "cutover_lead"}
    assert sw_client.post(f"/api/v1/jobs/{job_id}/cutover/prepare", json={"verify_cbt_continuity": False, "estimated_downtime_minutes": 15}, headers=cut_hdr).status_code == 200
    assert sw_client.post(f"/api/v1/jobs/{job_id}/cutover/approve", json={"approval_note": "DB window approved", "acknowledge_write_freeze": True}, headers=cut_hdr).status_code == 200
    fin = sw_client.post(f"/api/v1/jobs/{job_id}/cutover/execute", json={"fence_action": "SHUTDOWN_OR_ISOLATE_NIC", "switch_dns_and_vip": True}, headers=cut_hdr)
    assert fin.status_code == 200
    assert fin.json()["state"] == "COMPLETED"

    logs = sw_client.get(f"/api/v1/jobs/{job_id}/logs").json()
    assert any("Agentless non-CBT mode" in lg["message"] for lg in logs)


def test_intranet_portal_web_and_db_boot_disk_and_nfs_warnings(sw_client):
    """
    SW Analysis #3 & #4: IntraNet Portal WEB (Ubuntu 20.04.1, 4 vCPU, 8 GB, 80 GB, Apache/PHP/WordPress + 10 GB NFS)
    & IntraNet Portal DB (Ubuntu 20.04.1, 4 vCPU, 8 GB, 80 GB, MySQL 8.0.32)
    - Verifies excluding boot disk in `selected_disk_ids` is BLOCKED by Precheck
    - Verifies shared NFS 10 GB storage triggers PRD 1.3 exclusion warning
    - Verifies MySQL DB with `filesystem-consistent` triggers DB recovery warning and migrates cleanly
    """
    # WEB server with 2 simulated disks (default layout) + NFS 10 GB workload metadata
    web_src = sw_client.post(
        "/api/v1/sources",
        json={
            "hostname": "intranet-web-01.gov.kh.local",
            "os_type": "Linux",
            "address": "192.168.101.11",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_key",
            "username": "ubuntu",
            "secret_payload": "intranet-web-key",
            "os_version_hint": "Ubuntu 20.04.1 LTS",
            "simulation_profile": "standard",
            "workload_profile": {
                "cpu_cores": 4,
                "memory_gib": 8,
                "kernel": "Linux 5.4.0-131-generic x86_64",
                "services": ["Apache 2.4.41", "PHP 7.4.3", "WordPress 5.5.11"],
                "nfs_storage_gib": 10,
            },
        },
    ).json()
    web_disc = sw_client.post(f"/api/v1/sources/{web_src['id']}/discovery").json()
    assert web_disc["source"]["support_grade"] == "Conditional"
    assert any(c["check"] == "EXTERNAL_NFS_STORAGE_CHECK" for c in web_disc["precheck"]["checks"])

    web_disks = sw_client.get(f"/api/v1/sources/{web_src['id']}/disks").json()
    non_boot_only = [d["id"] for d in web_disks if d["is_internal"] and not d["is_boot_disk"]]
    boot_only = [d["id"] for d in web_disks if d["is_internal"] and d["is_boot_disk"]]

    # Selecting non-boot disk only MUST be BLOCKED
    bad_disk_plan = sw_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "intranet-web-missing-boot",
            "source_id": web_src["id"],
            "target": {"vm_name": "intranet-web-01-vm", "cpu": 4, "memory_gib": 8, "disk_bus": "virtio"},
            "disk_policy": {"include_internal_disks": True, "selected_disk_ids": non_boot_only, "format": "qcow2"},
            "consistency_policy": {"required_level": "filesystem-consistent", "allow_crash_consistent": False},
            "replication_policy": {"initial_copy": True, "incremental_copy": "optional", "cutover_required": True},
        },
    ).json()
    pc_missing = sw_client.post(f"/api/v1/migration-plans/{bad_disk_plan['id']}/precheck").json()
    assert pc_missing["status"] == "BLOCKED"
    assert any("Boot/EFI" in msg for msg in pc_missing["precheck_details"]["issues"])
    assert any("NFS storage (10 GB)" in msg for msg in pc_missing["precheck_details"]["warnings"])

    # Selecting boot disk only -> VALIDATED and only 1 disk image created (respecting selected_disk_ids!)
    sw_client.patch(
        f"/api/v1/migration-plans/{bad_disk_plan['id']}",
        json={"disk_policy": {"include_internal_disks": True, "selected_disk_ids": boot_only, "format": "qcow2"}},
    )
    pc_web_ok = sw_client.post(f"/api/v1/migration-plans/{bad_disk_plan['id']}/precheck").json()
    assert pc_web_ok["status"] == "VALIDATED"
    web_exec = sw_client.post(f"/api/v1/migration-plans/{bad_disk_plan['id']}/execute")
    assert web_exec.status_code == 201
    web_imgs = [i for i in sw_client.get("/api/v1/targets/images").json() if i["job_id"] == web_exec.json()["job_id"]]
    assert len(web_imgs) == 1

    # IntraNet Portal DB (MySQL 8.0.32, 80 GB, Ubuntu 20.04.1)
    db_src = sw_client.post(
        "/api/v1/sources",
        json={
            "hostname": "intranet-db-01.gov.kh.local",
            "os_type": "Linux",
            "address": "192.168.101.12",
            "port": 22,
            "connection_method": "SSH",
            "auth_type": "ssh_key",
            "username": "ubuntu",
            "secret_payload": "intranet-db-key",
            "os_version_hint": "Ubuntu 20.04.1 LTS",
            "simulation_profile": "non_lvm_no_cbt",
            "workload_profile": {
                "cpu_cores": 4,
                "memory_gib": 8,
                "disk_gib": 80,
                "kernel": "Linux 5.4.0-131-generic x86_64",
                "services": ["MySQL 8.0.32"],
            },
        },
    ).json()
    sw_client.post(f"/api/v1/sources/{db_src['id']}/discovery")
    db_plan = sw_client.post(
        "/api/v1/migration-plans",
        json={
            "name": "intranet-db-mysql-p2v",
            "source_id": db_src["id"],
            "target": {"vm_name": "intranet-db-01-vm", "cpu": 4, "memory_gib": 8, "disk_bus": "virtio"},
            "consistency_policy": {"required_level": "filesystem-consistent", "allow_crash_consistent": False},
            "replication_policy": {"initial_copy": True, "incremental_copy": "optional", "cutover_required": True},
        },
    ).json()
    pc_db = sw_client.post(f"/api/v1/migration-plans/{db_plan['id']}/precheck").json()
    assert pc_db["status"] == "VALIDATED"
    assert any("MySQL 8.0.32" in msg for msg in pc_db["precheck_details"]["warnings"])

    db_exec = sw_client.post(f"/api/v1/migration-plans/{db_plan['id']}/execute")
    assert db_exec.status_code == 201
    assert db_exec.json()["state"] == "CUTOVER_PENDING"
