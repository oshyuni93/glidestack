import uuid
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.core.security import mask_secrets
from app.models.entities import AuditLog, JobEvent, JobLog, utc_now_iso


def record_audit_log(
    db: Session,
    user_id: str,
    username: str,
    user_role: str,
    action: str,
    resource: str,
    details: Optional[Dict[str, Any]] = None,
    ip_address: str = "127.0.0.1",
) -> AuditLog:
    safe_details = {}
    if details:
        for k, v in details.items():
            if any(sec in k.lower() for sec in ("password", "secret", "token", "private_key")):
                safe_details[k] = "***MASKED***"
            elif isinstance(v, str):
                safe_details[k] = mask_secrets(v)
            else:
                safe_details[k] = v

    entry = AuditLog(
        id=f"aud-{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        username=username,
        user_role=user_role,
        action=action,
        resource=resource,
        details=safe_details,
        ip_address=ip_address,
        created_at=utc_now_iso(),
    )
    db.add(entry)
    return entry


def record_job_log(
    db: Session,
    job_id: str,
    component: str,
    event_code: str,
    message: str,
    level: str = "INFO",
    step_id: str = "",
    source_id: str = "",
    disk_id: str = "",
    duration_ms: int = 0,
    bytes_processed: int = 0,
    error_code: str = "",
    trace_id: str = "",
) -> JobLog:
    """Record structured job log adhering strictly to PRD Section 16.2 standard."""
    log_entry = JobLog(
        timestamp=utc_now_iso(),
        job_id=job_id,
        step_id=step_id,
        source_id=source_id,
        disk_id=disk_id,
        component=component,
        event_code=event_code,
        level=level,
        message=mask_secrets(message),
        duration_ms=duration_ms,
        bytes_processed=bytes_processed,
        error_code=error_code,
        trace_id=trace_id,
    )
    db.add(log_entry)
    return log_entry


def record_job_event(
    db: Session,
    job_id: str,
    event_type: str,
    from_state: str = "",
    to_state: str = "",
    step_type: str = "",
    payload: Optional[Dict[str, Any]] = None,
) -> JobEvent:
    ev = JobEvent(
        id=f"jev-{uuid.uuid4().hex[:12]}",
        job_id=job_id,
        event_type=event_type,
        from_state=from_state,
        to_state=to_state,
        step_type=step_type,
        payload=payload or {},
        created_at=utc_now_iso(),
    )
    db.add(ev)
    return ev

