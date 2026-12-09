import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    ALL_ROLES,
    CurrentUserContext,
    ROLE_ADMIN,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)
from app.models.entities import Role, User, UserRole, utc_now_iso
from app.schemas.api_schemas import (
    ChangePasswordRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services.audit import record_audit_log

router = APIRouter(tags=["User Account Management"])

VALID_USER_STATUSES = {"ACTIVE", "LOCKED", "DISABLED"}


def _get_user_roles(db: Session, user_id: str) -> List[str]:
    rows = (
        db.query(Role.name)
        .join(UserRole, UserRole.role_id == Role.id)
        .filter(UserRole.user_id == user_id)
        .all()
    )
    return [r[0] for r in rows]


def _serialize_user(db: Session, u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "display_name": (u.display_name or "").strip() or u.username,
        "status": u.status,
        "roles": _get_user_roles(db, u.id),
        "created_at": u.created_at,
    }


def _ensure_roles_exist(db: Session, role_names: List[str]) -> List[Role]:
    cleaned = [r.strip() for r in role_names if r and r.strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="최소 1개 이상의 역할을 지정해야 합니다.")
    invalid = [r for r in cleaned if r not in ALL_ROLES]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 역할입니다: {', '.join(invalid)}. 허용 역할: {', '.join(ALL_ROLES)}",
        )
    role_objs: List[Role] = []
    for name in dict.fromkeys(cleaned):
        role_obj = db.query(Role).filter(Role.name == name).first()
        if not role_obj:
            role_obj = Role(id=f"rol-{uuid.uuid4().hex[:6]}", name=name)
            db.add(role_obj)
            db.flush()
        role_objs.append(role_obj)
    return role_objs


@router.get("/roles")
def list_roles(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    roles = db.query(Role).order_by(Role.id.asc()).all()
    return [{"id": r.id, "name": r.name} for r in roles]


@router.post("/auth/change-password")
def change_own_password(
    req: ChangePasswordRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    db_user = db.query(User).filter(User.id == user.id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")
    if not verify_password(req.current_password, db_user.password_hash):
        raise HTTPException(status_code=400, detail="현재 비밀번호가 일치하지 않습니다.")

    db_user.password_hash = hash_password(req.new_password)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="USER_PASSWORD_CHANGE",
        resource="/api/v1/auth/change-password",
        details={"target_username": db_user.username},
    )
    db.commit()
    return {"changed": True, "username": db_user.username}


@router.get("/users")
def list_users(
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    users = db.query(User).order_by(User.created_at.asc()).all()
    return [_serialize_user(db, u) for u in users]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    req: UserCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    uname = req.username.strip()
    if db.query(User).filter(User.username == uname).first():
        raise HTTPException(status_code=409, detail=f"이미 존재하는 사용자 아이디입니다: '{uname}'")
    if req.status not in VALID_USER_STATUSES:
        raise HTTPException(status_code=400, detail=f"유효하지 않은 계정 상태입니다: {req.status}")

    role_objs = _ensure_roles_exist(db, req.roles)
    uid = f"usr-{uuid.uuid4().hex[:8]}"
    display_name = (req.display_name or "").strip() or uname
    new_user = User(
        id=uid,
        username=uname,
        display_name=display_name,
        password_hash=hash_password(req.password),
        status=req.status,
        created_at=utc_now_iso(),
    )
    db.add(new_user)
    db.flush()

    for r_obj in role_objs:
        db.add(UserRole(user_id=new_user.id, role_id=r_obj.id))

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="USER_CREATE",
        resource=f"/api/v1/users/{uid}",
        details={
            "username": uname,
            "display_name": display_name,
            "roles": [r.name for r in role_objs],
            "status": req.status,
        },
    )
    db.commit()
    return _serialize_user(db, new_user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    req: UserUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

    if req.display_name is not None:
        cleaned_name = req.display_name.strip()
        if not cleaned_name:
            raise HTTPException(status_code=400, detail="사용자 이름은 비워둘 수 없습니다.")
        target.display_name = cleaned_name

    if req.status is not None:
        if req.status not in VALID_USER_STATUSES:
            raise HTTPException(status_code=400, detail=f"유효하지 않은 계정 상태입니다: {req.status}")
        if target.username == "admin" and req.status != "ACTIVE":
            raise HTTPException(status_code=409, detail="기본 관리자(admin) 계정은 비활성화하거나 잠글 수 없습니다.")
        target.status = req.status

    updated_roles = None
    if req.roles is not None:
        role_objs = _ensure_roles_exist(db, req.roles)
        role_names = [r.name for r in role_objs]
        if target.username == "admin" and ROLE_ADMIN not in role_names:
            raise HTTPException(status_code=409, detail="기본 관리자(admin) 계정에서 Administrator 역할을 제거할 수 없습니다.")
        db.query(UserRole).filter(UserRole.user_id == target.id).delete()
        db.flush()
        for r_obj in role_objs:
            db.add(UserRole(user_id=target.id, role_id=r_obj.id))
        updated_roles = role_names

    password_reset = False
    if req.password:
        target.password_hash = hash_password(req.password)
        password_reset = True

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="USER_UPDATE",
        resource=f"/api/v1/users/{target.id}",
        details={
            "target_username": target.username,
            "status": target.status,
            "roles": updated_roles,
            "password_reset": password_reset,
        },
    )
    db.commit()
    return _serialize_user(db, target)


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN)),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")
    if target.username == "admin":
        raise HTTPException(status_code=409, detail="기본 관리자(admin) 계정은 삭제할 수 없습니다.")
    if target.id == user.id:
        raise HTTPException(status_code=409, detail="현재 로그인 중인 본인 계정은 삭제할 수 없습니다.")

    target_name = target.username
    db.delete(target)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="USER_DELETE",
        resource=f"/api/v1/users/{user_id}",
        details={"target_username": target_name},
    )
    db.commit()
    return {"deleted": True, "id": user_id, "username": target_name}
