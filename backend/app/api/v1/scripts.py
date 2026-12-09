import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    CurrentUserContext,
    ROLE_ADMIN,
    ROLE_MIGRATION_OPERATOR,
    get_current_user,
    require_roles,
)
from app.models.entities import AutomationScript, utc_now_iso
from app.schemas.api_schemas import (
    AutomationScriptCreateRequest,
    AutomationScriptUpdateRequest,
)
from app.services.audit import record_audit_log

router = APIRouter(tags=["Automation Scripts"])

VALID_CATEGORIES = {"DISCOVERY", "PRECHECK", "MIGRATION"}
VALID_OS_TYPES = {"Linux", "Windows", "Common"}
VALID_INTERPRETERS = {"bash", "powershell", "sh"}


def _serialize_script(s: AutomationScript) -> dict:
    return {
        "id": s.id,
        "script_key": s.script_key,
        "category": s.category,
        "os_type": s.os_type,
        "stage": s.stage,
        "name": s.name,
        "description": s.description or "",
        "interpreter": s.interpreter,
        "content": s.content,
        "default_content": s.default_content,
        "is_builtin": bool(s.is_builtin),
        "is_customized": bool(s.is_customized),
        "enabled": bool(s.enabled),
        "version": s.version,
        "updated_by": s.updated_by or "system",
        "created_at": s.created_at,
        "updated_at": s.updated_at,
    }


@router.get("/scripts")
def list_scripts(
    category: Optional[str] = Query(default=None),
    os_type: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    q = db.query(AutomationScript)
    if category and category.upper() in VALID_CATEGORIES:
        q = q.filter(AutomationScript.category == category.upper())
    if os_type and os_type in VALID_OS_TYPES:
        q = q.filter(AutomationScript.os_type == os_type)
    rows = q.order_by(
        AutomationScript.category.asc(),
        AutomationScript.os_type.asc(),
        AutomationScript.id.asc(),
    ).all()
    return [_serialize_script(s) for s in rows]


@router.get("/scripts/{script_id}")
def get_script(
    script_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    row = (
        db.query(AutomationScript)
        .filter((AutomationScript.id == script_id) | (AutomationScript.script_key == script_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="자동화 스크립트를 찾을 수 없습니다.")
    return _serialize_script(row)


@router.post("/scripts", status_code=status.HTTP_201_CREATED)
def create_script(
    req: AutomationScriptCreateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    cat = req.category.strip().upper()
    if cat not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 카테고리입니다: {req.category}")
    if req.os_type not in VALID_OS_TYPES:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 OS 유형입니다: {req.os_type}")
    if req.interpreter not in VALID_INTERPRETERS:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 인터프리터입니다: {req.interpreter}")

    skey = req.script_key.strip()
    if db.query(AutomationScript).filter(AutomationScript.script_key == skey).first():
        raise HTTPException(status_code=409, detail=f"이미 존재하는 스크립트 키입니다: '{skey}'")

    now = utc_now_iso()
    sid = f"scr-custom-{uuid.uuid4().hex[:8]}"
    row = AutomationScript(
        id=sid,
        script_key=skey,
        category=cat,
        os_type=req.os_type,
        stage=req.stage.strip(),
        name=req.name.strip(),
        description=(req.description or "").strip(),
        interpreter=req.interpreter,
        content=req.content,
        default_content=req.content,
        is_builtin=False,
        is_customized=True,
        enabled=req.enabled,
        version=1,
        updated_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SCRIPT_CREATE",
        resource=f"/api/v1/scripts/{sid}",
        details={"script_key": skey, "category": cat, "os_type": req.os_type},
    )
    db.commit()
    return _serialize_script(row)


@router.patch("/scripts/{script_id}")
def update_script(
    script_id: str,
    req: AutomationScriptUpdateRequest,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    row = (
        db.query(AutomationScript)
        .filter((AutomationScript.id == script_id) | (AutomationScript.script_key == script_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="자동화 스크립트를 찾을 수 없습니다.")

    if req.category is not None:
        cat = req.category.strip().upper()
        if cat not in VALID_CATEGORIES:
            raise HTTPException(status_code=400, detail=f"지원하지 않는 카테고리입니다: {req.category}")
        row.category = cat
    if req.os_type is not None:
        if req.os_type not in VALID_OS_TYPES:
            raise HTTPException(status_code=400, detail=f"지원하지 않는 OS 유형입니다: {req.os_type}")
        row.os_type = req.os_type
    if req.interpreter is not None:
        if req.interpreter not in VALID_INTERPRETERS:
            raise HTTPException(status_code=400, detail=f"지원하지 않는 인터프리터입니다: {req.interpreter}")
        row.interpreter = req.interpreter
    if req.stage is not None:
        row.stage = req.stage.strip()
    if req.name is not None:
        row.name = req.name.strip()
    if req.description is not None:
        row.description = req.description.strip()
    if req.content is not None:
        row.content = req.content
        row.is_customized = (row.content != row.default_content) or (not row.is_builtin)
    if req.enabled is not None:
        row.enabled = req.enabled

    row.version = (row.version or 1) + 1
    row.updated_by = user.username
    row.updated_at = utc_now_iso()

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SCRIPT_UPDATE",
        resource=f"/api/v1/scripts/{row.id}",
        details={
            "script_key": row.script_key,
            "version": row.version,
            "is_customized": row.is_customized,
            "enabled": row.enabled,
        },
    )
    db.commit()
    return _serialize_script(row)


@router.post("/scripts/{script_id}/reset")
def reset_script_to_default(
    script_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    row = (
        db.query(AutomationScript)
        .filter((AutomationScript.id == script_id) | (AutomationScript.script_key == script_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="자동화 스크립트를 찾을 수 없습니다.")

    row.content = row.default_content
    row.is_customized = not row.is_builtin
    row.enabled = True
    row.version = (row.version or 1) + 1
    row.updated_by = user.username
    row.updated_at = utc_now_iso()

    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SCRIPT_RESET_DEFAULT",
        resource=f"/api/v1/scripts/{row.id}",
        details={"script_key": row.script_key, "version": row.version},
    )
    db.commit()
    return _serialize_script(row)


@router.delete("/scripts/{script_id}")
def delete_script(
    script_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(require_roles(ROLE_ADMIN, ROLE_MIGRATION_OPERATOR)),
):
    row = (
        db.query(AutomationScript)
        .filter((AutomationScript.id == script_id) | (AutomationScript.script_key == script_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="자동화 스크립트를 찾을 수 없습니다.")
    if row.is_builtin:
        raise HTTPException(
            status_code=409,
            detail="기본 내장 스크립트는 삭제할 수 없습니다. 수정 또는 기본값 복원·비활성화를 이용해 주세요.",
        )
    skey = row.script_key
    db.delete(row)
    record_audit_log(
        db,
        user_id=user.id,
        username=user.username,
        user_role=",".join(user.roles),
        action="SCRIPT_DELETE",
        resource=f"/api/v1/scripts/{script_id}",
        details={"script_key": skey},
    )
    db.commit()
    return {"deleted": True, "id": script_id, "script_key": skey}
