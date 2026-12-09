from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import CurrentUserContext, get_current_user
from app.models.entities import AdaptationResult
from app.worker.adaptation.rules import get_compatibility_matrix_payload

router = APIRouter(tags=["Guest Adaptation & Compatibility Matrix"])


def serialize_adaptation(row: AdaptationResult) -> dict:
    return {
        "id": row.id,
        "job_id": row.job_id,
        "disk_id": row.disk_id,
        "stage": row.stage,
        "generation": row.generation,
        "ruleset_id": row.ruleset_id,
        "os_family": row.os_family,
        "os_version": row.os_version,
        "architecture": row.architecture,
        "firmware": row.firmware,
        "disk_bus": row.disk_bus,
        "nic_model": row.nic_model,
        "source_sha256": row.source_sha256,
        "output_sha256": row.output_sha256,
        "source_immutable_verified": row.source_immutable_verified,
        "work_image_path": row.work_image_path,
        "status": row.status,
        "boot_validation": row.boot_validation,
        "changes": row.changes or [],
        "warnings": row.warnings or [],
        "manifest": row.manifest or {},
        "created_at": row.created_at,
    }


@router.get("/adaptations")
def list_adaptations(
    job_id: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    """PRD v1.2 Section 6 & 11: List Guest Adaptation Engine results (test & final stages)."""
    q = db.query(AdaptationResult)
    if job_id:
        q = q.filter(AdaptationResult.job_id == job_id)
    if stage:
        q = q.filter(AdaptationResult.stage == stage)
    if status:
        q = q.filter(AdaptationResult.status == status)
    rows = q.order_by(AdaptationResult.created_at.desc()).all()
    return [serialize_adaptation(r) for r in rows]


@router.get("/adaptations/{adaptation_id}")
def get_adaptation(
    adaptation_id: str,
    db: Session = Depends(get_db),
    user: CurrentUserContext = Depends(get_current_user),
):
    row = db.query(AdaptationResult).filter(AdaptationResult.id == adaptation_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Guest adaptation report not found")
    return serialize_adaptation(row)


@router.get("/compatibility-matrix")
def get_compatibility_matrix(
    priority: Optional[str] = Query(default=None, description="Optional filter: P0 | P1 | P2"),
    os_family: Optional[str] = Query(default=None, description="Optional filter: Linux | Windows"),
    user: CurrentUserContext = Depends(get_current_user),
):
    """PRD v1.2 Section 11 & 14 / Detailed Design v1.1 Section 15 OS Compatibility & Certification Matrix."""
    payload = get_compatibility_matrix_payload()
    rows = payload["matrix"]
    if priority:
        rows = [r for r in rows if r["priority"].upper() == priority.upper()]
    if os_family:
        rows = [r for r in rows if r["os_family"].lower() == os_family.lower()]
    return {
        "summary": payload["summary"],
        "policy_note": payload["policy_note"],
        "matrix": rows,
    }
