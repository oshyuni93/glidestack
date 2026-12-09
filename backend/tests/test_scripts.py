import os
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.seed import seed_initial_data
from app.services.script_registry import get_active_script
from tests.test_p2v_platform import LocalAsgiTestClient


@pytest.fixture(scope="module")
def scripts_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def test_default_automation_scripts_seeded_and_filterable(scripts_client):
    login = scripts_client.post("/api/v1/auth/login", json={"username": "admin", "password": "master77!!"}).json()
    hdr = {"Authorization": f"Bearer {login['access_token']}"}

    all_res = scripts_client.get("/api/v1/scripts", headers=hdr)
    assert all_res.status_code == 200
    all_scripts = all_res.json()
    assert len(all_scripts) >= 14
    keys = {s["script_key"] for s in all_scripts}
    assert {"linux_discovery", "windows_discovery", "linux_precheck", "windows_precheck", "linux_snapshot_create", "windows_disk2vhd_capture", "qemu_img_convert"}.issubset(keys)

    disc = scripts_client.get("/api/v1/scripts?category=DISCOVERY", headers=hdr).json()
    assert all(s["category"] == "DISCOVERY" for s in disc)
    assert len(disc) >= 2

    win = scripts_client.get("/api/v1/scripts?os_type=Windows", headers=hdr).json()
    assert all(s["os_type"] == "Windows" for s in win)
    assert len(win) >= 4


def test_script_edit_runtime_resolution_reset_and_custom_crud(scripts_client):
    login = scripts_client.post("/api/v1/auth/login", json={"username": "admin", "password": "master77!!"}).json()
    hdr = {"Authorization": f"Bearer {login['access_token']}"}

    # 1. Edit built-in linux_replication_stream script
    custom_body = "dd if={snapshot_ref} bs=8M skip={skip_blocks} status=none"
    upd = scripts_client.patch(
        "/api/v1/scripts/linux_replication_stream",
        json={"content": custom_body},
        headers=hdr,
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["content"] == custom_body
    assert body["is_customized"] is True
    assert body["version"] == 2

    # 2. Verify runtime resolver returns the modified script
    assert get_active_script("linux_replication_stream", "fallback") == custom_body

    # 3. Built-in script cannot be deleted (409)
    assert scripts_client.delete("/api/v1/scripts/linux_replication_stream", headers=hdr).status_code == 409

    # 4. Reset back to factory default
    rst = scripts_client.post("/api/v1/scripts/linux_replication_stream/reset", headers=hdr)
    assert rst.status_code == 200
    assert rst.json()["is_customized"] is False
    assert rst.json()["content"] == rst.json()["default_content"]
    assert rst.json()["version"] == 3

    # 5. Create & delete custom environment-specific script
    created = scripts_client.post(
        "/api/v1/scripts",
        json={
            "script_key": "custom_oracle_quiesce",
            "category": "MIGRATION",
            "os_type": "Linux",
            "stage": "DB Quiesce Hook",
            "name": "Oracle DB Begin Backup Quiesce",
            "description": "RHEL 8 + Oracle 19c 전용 스냅샷 전 백업 모드 전환",
            "interpreter": "bash",
            "content": "#!/usr/bin/env bash\nsu - oracle -c 'sqlplus / as sysdba <<< \"ALTER DATABASE BEGIN BACKUP;\"'\n",
        },
        headers=hdr,
    )
    assert created.status_code == 201
    cid = created.json()["id"]
    assert created.json()["is_builtin"] is False

    deleted = scripts_client.delete(f"/api/v1/scripts/{cid}", headers=hdr)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
