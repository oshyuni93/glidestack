import os
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_p2v_platform.db")
os.environ["EXECUTION_MODE"] = "simulation"

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.seed import seed_initial_data
from tests.test_p2v_platform import LocalAsgiTestClient


@pytest.fixture(scope="module")
def auth_client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield LocalAsgiTestClient(app)
    engine.dispose()


def test_default_admin_login_master77_and_invalid_token_rejected(auth_client):
    # Empty credentials rejected
    empty_res = auth_client.post("/api/v1/auth/login", json={"username": "", "password": ""})
    assert empty_res.status_code == 401

    # Old password 'admin123' must fail
    old_res = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert old_res.status_code == 401

    # Default admin/master77!! must succeed
    ok_res = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "master77!!"})
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["user"]["username"] == "admin"
    assert body["user"]["display_name"] == "관리자"
    assert "Administrator" in body["user"]["roles"]
    token = body["access_token"]

    # Valid JWT works on /auth/me
    me = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"
    assert me.json()["display_name"] == "관리자"

    # Invalid JWT must return 401 (never fall back to default admin)
    bad = auth_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
    assert bad.status_code == 401


def test_user_account_crud_rbac_disable_and_password_reset(auth_client):
    login = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "master77!!"}).json()
    admin_hdr = {"Authorization": f"Bearer {login['access_token']}"}

    # 1. List users
    users_res = auth_client.get("/api/v1/users", headers=admin_hdr)
    assert users_res.status_code == 200
    assert any(u["username"] == "admin" for u in users_res.json())
    assert all("password_hash" not in u for u in users_res.json())

    # 2. Create a new Migration Operator account
    create_res = auth_client.post(
        "/api/v1/users",
        json={
            "username": "p2v_engineer",
            "display_name": "P2V 엔지니어",
            "password": "InitPass123!",
            "roles": ["Migration Operator"],
            "status": "ACTIVE",
        },
        headers=admin_hdr,
    )
    assert create_res.status_code == 201
    new_u = create_res.json()
    assert new_u["username"] == "p2v_engineer"
    assert new_u["display_name"] == "P2V 엔지니어"
    assert new_u["roles"] == ["Migration Operator"]

    # Duplicate username blocked (409)
    dup_res = auth_client.post(
        "/api/v1/users",
        json={"username": "p2v_engineer", "password": "InitPass123!", "roles": ["Viewer"]},
        headers=admin_hdr,
    )
    assert dup_res.status_code == 409

    # 3. Log in as p2v_engineer and verify non-admin cannot list /users (403)
    eng_login = auth_client.post("/api/v1/auth/login", json={"username": "p2v_engineer", "password": "InitPass123!"})
    assert eng_login.status_code == 200
    eng_hdr = {"Authorization": f"Bearer {eng_login.json()['access_token']}"}
    assert auth_client.get("/api/v1/users", headers=eng_hdr).status_code == 403

    # 4. Self password change
    chg = auth_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "InitPass123!", "new_password": "NewUserPass456!"},
        headers=eng_hdr,
    )
    assert chg.status_code == 200
    assert auth_client.post("/api/v1/auth/login", json={"username": "p2v_engineer", "password": "NewUserPass456!"}).status_code == 200

    # 5. Disable account + update display_name -> blocks login (403) and blocks existing JWT (403)
    dis = auth_client.patch(
        f"/api/v1/users/{new_u['id']}",
        json={"display_name": "P2V 시니어 엔지니어", "status": "DISABLED", "roles": ["Viewer"]},
        headers=admin_hdr,
    )
    assert dis.status_code == 200
    assert dis.json()["display_name"] == "P2V 시니어 엔지니어"
    assert dis.json()["status"] == "DISABLED"
    assert auth_client.post("/api/v1/auth/login", json={"username": "p2v_engineer", "password": "NewUserPass456!"}).status_code == 403
    assert auth_client.get("/api/v1/auth/me", headers=eng_hdr).status_code == 403

    # 6. Admin cannot delete default admin account (409)
    admin_row = next(u for u in users_res.json() if u["username"] == "admin")
    assert auth_client.delete(f"/api/v1/users/{admin_row['id']}", headers=admin_hdr).status_code == 409

    # 7. Delete p2v_engineer cleanly
    del_res = auth_client.delete(f"/api/v1/users/{new_u['id']}", headers=admin_hdr)
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
