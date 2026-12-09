import hashlib
import json
from typing import Any, Dict, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.entities import IdempotencyRecord, utc_now_iso


def compute_request_hash(payload: Optional[Dict[str, Any]]) -> str:
    if payload is None:
        return ""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_idempotency_key(
    db: Session,
    idempotency_key: Optional[str],
    endpoint: str,
    request_payload: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    PRD v1.2 Section 10 & Detailed Design v1.1 Section 5:
    - Return cached response if the same Idempotency-Key & same request hash were already processed.
    - Return HTTP 409 Conflict if the same Idempotency-Key is reused with a different request payload.
    """
    if not idempotency_key:
        return None
    record = (
        db.query(IdempotencyRecord)
        .filter(
            IdempotencyRecord.idempotency_key == idempotency_key,
            IdempotencyRecord.endpoint == endpoint,
        )
        .first()
    )
    if record:
        incoming_hash = compute_request_hash(request_payload)
        if record.request_hash and incoming_hash and record.request_hash != incoming_hash:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"IDEMPOTENCY_PAYLOAD_CONFLICT: Idempotency-Key '{idempotency_key}' was already used "
                    "with a different request payload (Detailed Design v1.1 Section 5)."
                ),
            )
        return record.response_payload
    return None


def save_idempotency_key(
    db: Session,
    idempotency_key: Optional[str],
    endpoint: str,
    resource_id: str,
    response_payload: Dict[str, Any],
    request_payload: Optional[Dict[str, Any]] = None,
) -> None:
    if not idempotency_key:
        return
    existing = (
        db.query(IdempotencyRecord)
        .filter(IdempotencyRecord.idempotency_key == idempotency_key)
        .first()
    )
    if existing:
        return
    record = IdempotencyRecord(
        idempotency_key=idempotency_key,
        endpoint=endpoint,
        request_hash=compute_request_hash(request_payload),
        resource_id=resource_id,
        response_payload=response_payload,
        created_at=utc_now_iso(),
    )
    db.add(record)

