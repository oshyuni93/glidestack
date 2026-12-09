import threading
import uuid
from typing import Dict, Any
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import OutboxEvent, utc_now_iso
from app.schemas.api_schemas import WorkerTaskMessage

FORBIDDEN_SECRET_KEYS = {"password", "private_key", "secret_payload", "harvester_token", "winrm_password"}


def create_outbox_task_event(
    db: Session,
    job_id: str,
    step_id: str,
    task_type: str,
    idempotency_key: str,
    trace_id: str,
    config_ref: str,
    extra_fields: Dict[str, Any] | None = None,
) -> OutboxEvent:
    """
    Create a Transactional Outbox event in the same DB transaction as the Job/Step.
    PRD Section 5.1: WorkerTaskMessage schema v1.0 MUST NOT include passwords, SSH keys, or tokens.
    """
    task_msg = WorkerTaskMessage(
        schema_version="1.0",
        task_id=f"task-{uuid.uuid4().hex[:10]}",
        job_id=job_id,
        step_id=step_id,
        task_type=task_type,
        idempotency_key=idempotency_key,
        trace_id=trace_id,
        config_ref=config_ref,
        created_at=utc_now_iso(),
    )
    payload_dict = task_msg.model_dump()
    if extra_fields:
        for k, v in extra_fields.items():
            if k not in payload_dict:
                payload_dict[k] = v
    for forbidden in FORBIDDEN_SECRET_KEYS:
        if forbidden in payload_dict:
            raise ValueError(f"Security violation: forbidden secret key '{forbidden}' in outbox task payload")

    outbox = OutboxEvent(
        id=f"obx-{uuid.uuid4().hex[:12]}",
        job_id=job_id,
        event_type=task_type,
        payload=payload_dict,
        status="PENDING",
        created_at=utc_now_iso(),
    )
    db.add(outbox)
    return outbox


def dispatch_pending_outbox_events(db: Session, run_synchronously: bool = False) -> int:
    """
    Publish PENDING outbox events to Celery/Redis or local background worker executor,
    then mark them PUBLISHED with timestamp (PRD Section 5.1 & 16.3 Redis recovery).
    """
    pending_events = (
        db.query(OutboxEvent)
        .filter(OutboxEvent.status == "PENDING")
        .order_by(OutboxEvent.created_at.asc())
        .all()
    )
    dispatched_count = 0
    for ev in pending_events:
        payload: Dict[str, Any] = ev.payload
        ev.status = "PUBLISHED"
        ev.published_at = utc_now_iso()
        db.commit()
        dispatched_count += 1

        if settings.use_celery_broker and not run_synchronously:
            try:
                from app.worker.celery_app import execute_migration_task

                execute_migration_task.delay(payload)
                continue
            except Exception:
                # Fallback to local background thread if Redis broker is unreachable
                pass

        if run_synchronously:
            from app.worker.orchestrator import process_worker_task_message

            process_worker_task_message(payload)
        else:
            from app.worker.orchestrator import process_worker_task_message

            thread = threading.Thread(
                target=process_worker_task_message,
                args=(payload,),
                daemon=True,
            )
            thread.start()

    return dispatched_count

