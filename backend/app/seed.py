import hashlib
import json
from sqlalchemy.orm import Session

from app.core.security import (
    ALL_ROLES,
    ROLE_ADMIN,
    ROLE_AUDITOR,
    ROLE_CUTOVER_APPROVER,
    ROLE_CUTOVER_OPERATOR,
    ROLE_MIGRATION_OPERATOR,
    ROLE_VIEWER,
    encrypt_secret_payload,
    hash_password,
)
from app.models.entities import (
    AuditLog,
    JobState,
    JobStep,
    MigrationJob,
    MigrationPlan,
    ORDERED_JOB_STEPS,
    Role,
    SourceAgent,
    SourceCredential,
    SourceServer,
    User,
    UserRole,
    utc_now_iso,
)
from app.services.audit import record_audit_log
from app.services.outbox import create_outbox_task_event, dispatch_pending_outbox_events
from app.services.runtime_settings import (
    AGENT_SEED_COMPLETED_KEY,
    BOOTSTRAP_SEED_COMPLETED_KEY,
    ensure_default_infinitystack_endpoint,
    get_system_marker,
    set_system_marker,
)
from app.services.script_registry import seed_default_scripts
from app.worker.orchestrator import perform_source_discovery


def _seed_default_agents(db: Session, now: str) -> None:
    """Idempotently seed Phase 2 Go Native Source Agents on primary sample servers (once per DB)."""
    if get_system_marker(db, AGENT_SEED_COMPLETED_KEY):
        return
    if db.query(SourceAgent).count() > 0:
        set_system_marker(db, AGENT_SEED_COMPLETED_KEY, {"seeded_at": now})
        db.commit()
        return
    lnx_src = db.query(SourceServer).filter(SourceServer.id == "src-lnx-001").first()
    win_src = db.query(SourceServer).filter(SourceServer.id == "src-win-001").first()
    seed_agents = []
    if lnx_src:
        seed_agents.append(
            SourceAgent(
                id="agt-seed-lnx01",
                source_id="src-lnx-001",
                agent_name="glidestack-agent-erp-db-linux-01",
                hostname=lnx_src.hostname,
                os_type="Linux",
                architecture="amd64",
                agent_version="2.0.0-go-grpc",
                communication_mode="POLL",
                poll_interval_seconds=2,
                grpc_endpoint="127.0.0.1:50052",
                grpc_port=50052,
                tls_enabled=False,
                mtls_fingerprint="sha256:9f2a4c8e1b7d03aa6622f09c4411e8b3",
                status="ONLINE",
                cbt_capable=True,
                cbt_backend="dm-era",
                cbt_status="ACTIVE",
                cbt_mechanism_label="Go Native Agent CBT (dm-era)",
                cbt_available_backends=[
                    {"backend": "dm-era", "priority": 1, "available": True, "active": True, "version": "dm-era-kernel-6.8", "detail": "Linux Device-Mapper dm-era kernel block tracker (era_invalidate)"},
                    {"backend": "lvm_thin_delta", "priority": 2, "available": True, "active": False, "version": "thin-provisioning-tools-1.0", "detail": "LVM Thin Pool snapshot delta (thin_delta)"},
                    {"backend": "blksnap", "priority": 3, "available": True, "active": False, "version": "blksnap-6.1", "detail": "Linux Kernel blksnap / dattobd block CBT module"},
                ],
                tracked_disks=[
                    {"device": "/dev/sda", "serial": "SN-DELL-PERC-H755-001A", "size_bytes": 107374182400, "is_internal": True, "is_boot_disk": True, "storage_layout": "LVM", "cbt_backend": "dm-era", "current_generation_id": "era-42"},
                    {"device": "/dev/sdb", "serial": "SN-INTEL-NVME-P5520-002B", "size_bytes": 214748364800, "is_internal": True, "is_boot_disk": False, "storage_layout": "LVM", "cbt_backend": "dm-era", "current_generation_id": "era-42"},
                ],
                cpu_percent=1.4,
                memory_used_bytes=25165824,
                last_heartbeat=now,
                registered_at=now,
                updated_at=now,
            )
        )
    if win_src:
        seed_agents.append(
            SourceAgent(
                id="agt-seed-win01",
                source_id="src-win-001",
                agent_name="glidestack-agent-ad-sql-win-01",
                hostname=win_src.hostname,
                os_type="Windows",
                architecture="amd64",
                agent_version="2.0.0-go-grpc",
                communication_mode="POLL",
                poll_interval_seconds=2,
                grpc_endpoint="10.20.10.21:50052",
                grpc_port=50052,
                tls_enabled=True,
                mtls_fingerprint="sha256:4d11ab907c2e55fe1109c38d774a22bc",
                status="ONLINE",
                cbt_capable=True,
                cbt_backend="windows_cbt_filter",
                cbt_status="ACTIVE",
                cbt_mechanism_label="Go Native Agent CBT (windows_cbt_filter)",
                cbt_available_backends=[
                    {"backend": "windows_cbt_filter", "priority": 1, "available": True, "active": True, "version": "win-cbt-flt-2.0.0", "detail": "Windows Upper-Filter Volume CBT Driver (\\Device\\GlideStackCBT)"},
                    {"backend": "vss_block_hash_diff", "priority": 2, "available": True, "active": False, "version": "vss-hashdiff-2.0.0", "detail": "Windows VSS Shadow Copy + 4MiB Block-Hash Diff"},
                ],
                tracked_disks=[
                    {"device": r"\\.\PhysicalDrive0", "serial": "SN-HPE-SMARTARRAY-P408I-WIN01", "size_bytes": 128849018880, "is_internal": True, "is_boot_disk": True, "storage_layout": "Standard", "cbt_backend": "windows_cbt_filter", "current_generation_id": "vss-era-101"},
                    {"device": r"\\.\PhysicalDrive1", "serial": "SN-HPE-NVME-DATA-WIN02", "size_bytes": 268435456000, "is_internal": True, "is_boot_disk": False, "storage_layout": "Standard", "cbt_backend": "windows_cbt_filter", "current_generation_id": "vss-era-101"},
                ],
                cpu_percent=1.9,
                memory_used_bytes=29360128,
                last_heartbeat=now,
                registered_at=now,
                updated_at=now,
            )
        )
    if seed_agents:
        for agt in seed_agents:
            db.add(agt)
            src_row = db.query(SourceServer).filter(SourceServer.id == agt.source_id).first()
            if src_row:
                src_row.connection_method = "Agent"
                src_row.cbt_capable = True
                src_row.cbt_mechanism = agt.cbt_mechanism_label
    set_system_marker(db, AGENT_SEED_COMPLETED_KEY, {"seeded_at": now})
    db.commit()


def seed_initial_data(db: Session) -> None:
    """Seed RBAC roles, users, automation scripts, sample physical servers, plan, and active job."""
    seed_default_scripts(db)
    ensure_default_infinitystack_endpoint(db, updated_by="system")
    db.commit()
    if db.query(Role).count() == 0:
        role_map = {}
        for idx, r_name in enumerate(ALL_ROLES):
            r_obj = Role(id=f"rol-{idx+1:02d}", name=r_name)
            db.add(r_obj)
            role_map[r_name] = r_obj.id
        db.flush()

        users_spec = [
            ("usr-admin", "admin", "관리자", "master77!!", [ROLE_ADMIN, ROLE_MIGRATION_OPERATOR, ROLE_CUTOVER_APPROVER, ROLE_CUTOVER_OPERATOR, ROLE_AUDITOR]),
            ("usr-mig-op", "operator", "마이그레이션 운영자", "operator123", [ROLE_MIGRATION_OPERATOR]),
            ("usr-cut-app", "cutover_approver", "컷오버 승인자", "approver123", [ROLE_CUTOVER_APPROVER]),
            ("usr-cut-op", "cutover_lead", "컷오버 실행자", "cutover123", [ROLE_CUTOVER_OPERATOR]),
            ("usr-viewer", "viewer", "조회 사용자", "viewer123", [ROLE_VIEWER]),
            ("usr-auditor", "auditor", "보안 감사자", "auditor123", [ROLE_AUDITOR]),
        ]
        for u_id, u_name, d_name, pwd, r_list in users_spec:
            u = User(
                id=u_id,
                username=u_name,
                display_name=d_name,
                password_hash=hash_password(pwd),
                status="ACTIVE",
            )
            db.add(u)
            db.flush()
            for r_name in r_list:
                db.add(UserRole(user_id=u.id, role_id=role_map[r_name]))
        db.commit()
    else:
        # Ensure all PRD v1.2 roles exist and seeded default admin password / display names are populated
        from app.core.security import verify_password

        existing_role_names = {r.name for r in db.query(Role).all()}
        for idx, r_name in enumerate(ALL_ROLES):
            if r_name not in existing_role_names:
                db.add(Role(id=f"rol-{idx+1:02d}-{r_name.lower().replace(' ', '')[:6]}", name=r_name))
        db.flush()

        approver_role = db.query(Role).filter(Role.name == ROLE_CUTOVER_APPROVER).first()
        if approver_role and not db.query(User).filter(User.username == "cutover_approver").first():
            u_app = User(
                id="usr-cut-app",
                username="cutover_approver",
                display_name="컷오버 승인자",
                password_hash=hash_password("approver123"),
                status="ACTIVE",
            )
            db.add(u_app)
            db.flush()
            db.add(UserRole(user_id=u_app.id, role_id=approver_role.id))

        default_display_names = {
            "admin": "관리자",
            "operator": "마이그레이션 운영자",
            "cutover_approver": "컷오버 승인자",
            "cutover_lead": "컷오버 실행자",
            "viewer": "조회 사용자",
            "auditor": "보안 감사자",
        }
        changed = False
        for uname, d_name in default_display_names.items():
            existing_user = db.query(User).filter(User.username == uname).first()
            if existing_user and not (existing_user.display_name or "").strip():
                existing_user.display_name = d_name
                changed = True
            if existing_user and uname == "admin" and verify_password("admin123", existing_user.password_hash):
                existing_user.password_hash = hash_password("master77!!")
                changed = True
        if changed or approver_role:
            db.commit()

    if get_system_marker(db, BOOTSTRAP_SEED_COMPLETED_KEY):
        _seed_default_agents(db, utc_now_iso())
        return

    if (
        db.query(SourceServer).count() > 0
        or db.query(AuditLog).filter(AuditLog.action == "SYSTEM_BOOTSTRAP_SEED").first() is not None
    ):
        now_marker = utc_now_iso()
        set_system_marker(db, BOOTSTRAP_SEED_COMPLETED_KEY, {"seeded_at": now_marker, "migrated": True})
        db.commit()
        _seed_default_agents(db, now_marker)
        return

    now = utc_now_iso()
    sample_sources = [
        {
            "id": "src-lnx-001",
            "hostname": "erp-db-linux-01.corp.internal",
            "os_type": "Linux",
            "os_version": "Ubuntu 24.04.1 LTS (Noble Numbat)",
            "address": "10.20.10.11",
            "port": 22,
            "connection_method": "SSH",
            "profile": "standard",
        },
        {
            "id": "src-win-001",
            "hostname": "ad-sql-win-01.corp.internal",
            "os_type": "Windows",
            "os_version": "Microsoft Windows Server 2025 Datacenter (Build 26100)",
            "address": "10.20.10.21",
            "port": 5986,
            "connection_method": "WinRM",
            "profile": "standard",
        },
        {
            "id": "src-lnx-002",
            "hostname": "legacy-billing-rhel8.corp.internal",
            "os_type": "Linux",
            "os_version": "Red Hat Enterprise Linux 8.10 (Ootpa)",
            "address": "10.20.10.15",
            "port": 22,
            "connection_method": "SSH",
            "profile": "legacy_bios",
        },
        {
            "id": "src-win-002",
            "hostname": "sec-vault-win-02.corp.internal",
            "os_type": "Windows",
            "os_version": "Microsoft Windows Server 2022 Datacenter",
            "address": "10.20.10.25",
            "port": 5986,
            "connection_method": "WinRM",
            "profile": "bitlocker_enabled",
        },
    ]

    for s in sample_sources:
        src = SourceServer(
            id=s["id"],
            hostname=s["hostname"],
            os_type=s["os_type"],
            os_version=s["os_version"],
            address=s["address"],
            port=s["port"],
            connection_method=s["connection_method"],
            discovery_metadata={"simulation_profile": s["profile"]},
            created_at=now,
            updated_at=now,
        )
        db.add(src)
        db.flush()
        db.add(
            SourceCredential(
                id=f"crd-{s['id'][-6:]}",
                source_id=src.id,
                auth_type="ssh_key" if s["os_type"] == "Linux" else "winrm_cert",
                username="root" if s["os_type"] == "Linux" else "Administrator",
                secret_ref=f"secret://p2v/sources/{src.id}/cred",
                encrypted_payload=encrypt_secret_payload(f"secret-key-for-{src.id}"),
                created_at=now,
            )
        )
        db.commit()
        perform_source_discovery(db, src)

    _seed_default_agents(db, now)

    # Create sample Migration Plan for src-lnx-001
    p1_target = {
        "platform": "harvester",
        "cluster_id": "infinitystack-local",
        "namespace": "default",
        "storage_class": "harvester-longhorn",
        "vm_name": "erp-db-linux-01-vm",
        "cpu": 8,
        "memory_gib": 32,
        "firmware": "UEFI",
        "disk_bus": "virtio",
        "nic_model": "virtio",
        "network_name": "mgmt-vlan10",
    }
    p1_disk = {"include_internal_disks": True, "format": "qcow2"}
    p1_cons = {"required_level": "filesystem-consistent", "allow_crash_consistent": False}
    p1_rep = {
        "initial_copy": True,
        "incremental_copy": "required",
        "replication_mode": "cbt",
        "block_size_bytes": 4194304,
        "cutover_required": True,
        "rollback_policy": "READ_ONLY_UNTIL_VALIDATED",
        "max_downtime_minutes": 10,
        "max_downtime_seconds": 600,
    }
    p1_hash = hashlib.sha256(
        json.dumps({"source_id": "src-lnx-001", "target": p1_target, "disk_policy": p1_disk, "consistency_policy": p1_cons, "replication_policy": p1_rep}, sort_keys=True).encode("utf-8")
    ).hexdigest()
    plan = MigrationPlan(
        id="plan-001",
        name="erp-db-linux-01-harvester-migration",
        source_id="src-lnx-001",
        version=1,
        spec_hash=p1_hash,
        target_config=p1_target,
        disk_policy=p1_disk,
        consistency_policy=p1_cons,
        replication_policy=p1_rep,
        status="EXECUTING",
        precheck_status="PASSED",
        precheck_details={
            "cbt_verified": True,
            "cbt_mechanism": "dm-era Block Change Tracking + LVM Thin/COW Delta",
            "snapshot_mechanism": "LVM_COW",
            "firmware_match": True,
            "issues": [],
            "warnings": [],
        },
        created_by="admin",
        created_at=now,
        updated_at=now,
    )
    db.add(plan)

    # Create second plan for Windows Server 2025
    p2_target = {
        "platform": "harvester",
        "cluster_id": "infinitystack-local",
        "namespace": "default",
        "storage_class": "harvester-longhorn",
        "vm_name": "ad-sql-win-01-vm",
        "cpu": 8,
        "memory_gib": 64,
        "firmware": "UEFI",
        "disk_bus": "virtio",
        "nic_model": "virtio",
        "network_name": "mgmt-vlan10",
    }
    p2_disk = {"include_internal_disks": True, "format": "qcow2"}
    p2_cons = {"required_level": "application-consistent", "allow_crash_consistent": False}
    p2_rep = {
        "initial_copy": True,
        "incremental_copy": "required",
        "replication_mode": "hash_delta",
        "block_size_bytes": 4194304,
        "cutover_required": True,
        "rollback_policy": "READ_ONLY_UNTIL_VALIDATED",
        "max_downtime_minutes": 15,
        "max_downtime_seconds": 900,
    }
    p2_hash = hashlib.sha256(
        json.dumps({"source_id": "src-win-001", "target": p2_target, "disk_policy": p2_disk, "consistency_policy": p2_cons, "replication_policy": p2_rep}, sort_keys=True).encode("utf-8")
    ).hexdigest()
    plan_win = MigrationPlan(
        id="plan-002",
        name="ad-sql-win-01-harvester-migration",
        source_id="src-win-001",
        version=1,
        spec_hash=p2_hash,
        target_config=p2_target,
        disk_policy=p2_disk,
        consistency_policy=p2_cons,
        replication_policy=p2_rep,
        status="VALIDATED",
        precheck_status="PASSED",
        precheck_details={
            "cbt_verified": True,
            "cbt_mechanism": "Windows Upper-Filter Volume Change Block Tracker (Verified)",
            "snapshot_mechanism": "VSS",
            "firmware_match": True,
            "issues": [],
            "warnings": [],
        },
        created_by="admin",
        created_at=now,
        updated_at=now,
    )
    db.add(plan_win)
    db.flush()

    # Create initial Job for plan-001 and run it up to CUTOVER_PENDING gate
    job = MigrationJob(
        id="job-001",
        plan_id="plan-001",
        plan_version=1,
        plan_hash=p1_hash,
        source_id="src-lnx-001",
        state=JobState.QUEUED.value,
        current_step=ORDERED_JOB_STEPS[0],
        progress=0.0,
        rollback_policy="READ_ONLY_UNTIL_VALIDATED",
        trace_id="trc-seed-0001",
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    for idx, st_type in enumerate(ORDERED_JOB_STEPS):
        db.add(
            JobStep(
                id=f"stp-job001-{idx+1:02d}",
                job_id=job.id,
                step_order=idx + 1,
                step_type=st_type,
                status="PENDING",
                progress=0.0,
            )
        )

    create_outbox_task_event(
        db=db,
        job_id=job.id,
        step_id="stp-job001-01",
        task_type="initial_copy_pipeline",
        idempotency_key="seed-job-001-init",
        trace_id="trc-seed-0001",
        config_ref="plan-ref://plan-001",
    )
    record_audit_log(
        db,
        user_id="usr-admin",
        username="admin",
        user_role=ROLE_ADMIN,
        action="SYSTEM_BOOTSTRAP_SEED",
        resource="/api/v1/jobs/job-001",
        details={"message": "Seeded P2V Migration Platform v1.1 initial sources, plans, and active job."},
    )
    set_system_marker(db, BOOTSTRAP_SEED_COMPLETED_KEY, {"seeded_at": now})
    db.commit()

    dispatch_pending_outbox_events(db, run_synchronously=True)

