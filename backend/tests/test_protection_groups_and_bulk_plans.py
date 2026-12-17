from types import SimpleNamespace

from app.api.v1.mapping_profiles import resolve_network_for_source
from app.models.entities import (
    JobState,
    MappingProfile,
    MigrationJob,
    MigrationPlan,
    ProtectionGroup,
    ProtectionGroupMember,
    SourceServer,
)
from app.services.protection_group_runner import advance_protection_group, sync_protection_group_state


def test_resolve_network_for_source_cidr_and_prefix():
    prof = SimpleNamespace(
        network_name="management",
        subnet_network_map={
            "192.168.10.0/24": "default/vlan-10",
            "10.20.": "default/vlan-20",
        },
    )
    assert resolve_network_for_source(prof, SimpleNamespace(address="192.168.10.45")) == "default/vlan-10"
    assert resolve_network_for_source(prof, SimpleNamespace(address="10.20.30.40")) == "default/vlan-20"
    assert resolve_network_for_source(prof, SimpleNamespace(address="172.16.1.5")) == "management"


def test_protection_group_tier_gate_concurrency_limit_and_pause_on_failure(monkeypatch):
    """Verify Tier 1 executes before Tier 2, respects max_concurrency=2, and pauses on PAUSE_ON_FAILURE."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    from app.services import protection_group_runner as runner

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    try:
        # Create 3 sources & 3 validated plans: 2 in Tier 1 (DB), 1 in Tier 2 (WEB)
        for i in (1, 2, 3):
            db.add(
                SourceServer(
                    id=f"src-pg-{i}",
                    hostname=f"srv-{i}",
                    os_type="Linux",
                    os_version="Rocky Linux 9",
                    address=f"192.168.10.{i}",
                    port=22,
                    connection_method="SSH",
                    support_grade="SUPPORTED",
                    firmware_type="UEFI",
                    precheck_status="PASSED",
                )
            )
            db.add(
                MigrationPlan(
                    id=f"pln-pg-{i}",
                    name=f"plan-{i}",
                    source_id=f"src-pg-{i}",
                    target_config={"vm_name": f"srv-{i}-vm"},
                    disk_policy={"include_internal_disks": True, "format": "qcow2"},
                    consistency_policy={"required_level": "filesystem-consistent"},
                    replication_policy={"initial_copy": True, "incremental_copy": "disabled", "cutover_mode": "direct"},
                    precheck_status="PASSED",
                    status="VALIDATED",
                )
            )

        grp = ProtectionGroup(
            id="pg-wave-01",
            name="Wave-01",
            max_concurrency=1,  # Strict 1-at-a-time test
            on_failure_policy="PAUSE_ON_FAILURE",
            state="RUNNING",
        )
        db.add(grp)
        db.add(ProtectionGroupMember(id="pgm-1", group_id=grp.id, plan_id="pln-pg-1", source_id="src-pg-1", boot_order=1))
        db.add(ProtectionGroupMember(id="pgm-2", group_id=grp.id, plan_id="pln-pg-2", source_id="src-pg-2", boot_order=1))
        db.add(ProtectionGroupMember(id="pgm-3", group_id=grp.id, plan_id="pln-pg-3", source_id="src-pg-3", boot_order=2))
        db.commit()

        launched = []

        def _fake_launch(session, plan, triggered_by="", sync=None):
            job = MigrationJob(
                id=f"job-mock-{plan.id[-1]}",
                plan_id=plan.id,
                source_id=plan.source_id,
                state=JobState.RUNNING.value,
                current_step="INITIAL_COPY",
                progress=10.0,
            )
            session.add(job)
            session.flush()
            launched.append(plan.id)
            return job

        monkeypatch.setattr(runner, "_launch_member_plan_job", _fake_launch)

        # 1st advance: max_concurrency=1 -> only pln-pg-1 (Tier 1) should launch
        res1 = advance_protection_group(db, grp.id)
        assert len(res1["dispatched"]) == 1
        assert launched == ["pln-pg-1"]

        # 2nd advance while job-mock-1 is still RUNNING -> 0 slots available
        res2 = advance_protection_group(db, grp.id)
        assert len(res2["dispatched"]) == 0

        # Complete job-mock-1 to CUTOVER_PENDING -> pln-pg-2 (Tier 1) launches, NOT Tier 2
        j1 = db.query(MigrationJob).filter(MigrationJob.id == "job-mock-1").first()
        j1.state = JobState.CUTOVER_PENDING.value
        db.commit()
        res3 = advance_protection_group(db, grp.id)
        assert len(res3["dispatched"]) == 1
        assert launched == ["pln-pg-1", "pln-pg-2"]

        # Fail job-mock-2 -> PAUSE_ON_FAILURE pauses group and blocks Tier 2 (pln-pg-3)
        j2 = db.query(MigrationJob).filter(MigrationJob.id == "job-mock-2").first()
        j2.state = JobState.FAILED.value
        j2.error_code = "REPLICATION_FAILED"
        db.commit()
        res4 = advance_protection_group(db, grp.id)
        assert res4["state"] == "PAUSED"
        assert len(res4["dispatched"]) == 0
        assert "pln-pg-3" not in launched

        # Recover job-mock-2 to CUTOVER_PENDING and resume -> Tier 2 (pln-pg-3) now launches!
        j2.state = JobState.CUTOVER_PENDING.value
        grp.state = "RUNNING"
        db.commit()
        res5 = advance_protection_group(db, grp.id)
        assert launched == ["pln-pg-1", "pln-pg-2", "pln-pg-3"]

        # Complete job-mock-3 to CUTOVER_PENDING -> whole group reaches CUTOVER_PENDING
        j3 = db.query(MigrationJob).filter(MigrationJob.id == "job-mock-3").first()
        j3.state = JobState.CUTOVER_PENDING.value
        db.commit()
        sync_protection_group_state(db, grp)
        assert grp.state == "CUTOVER_PENDING"
    finally:
        db.close()
