from typing import Any, Dict
from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings
from app.services.runtime_settings import sync_runtime_settings_from_db

celery_app = Celery(
    "p2v_migration_worker",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    # PostgreSQL + Transactional Outbox is the Source of Truth for crash recovery.
    # Avoid late-ack Redis visibility_timeout (1h default) re-delivering long-running P2V transfers concurrently.
    task_acks_late=False,
    broker_transport_options={"visibility_timeout": 86400},
    worker_prefetch_multiplier=1,
)


@worker_process_init.connect
def _load_persisted_settings_on_worker_init(**kwargs) -> None:
    """Load persisted runtime settings from PostgreSQL whenever a Celery worker process starts."""
    sync_runtime_settings_from_db()


@celery_app.task(name="p2v.worker.execute_migration_task", bind=True, max_retries=4)
def execute_migration_task(self, task_payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Celery Worker task entrypoint receiving `WorkerTaskMessage` v1.0 from the Outbox dispatcher.
    PostgreSQL remains the single Source of Truth for job state (PRD Section 3.3.D).
    """
    from app.worker.orchestrator import process_worker_task_message

    sync_runtime_settings_from_db()
    return process_worker_task_message(task_payload)


@celery_app.task(name="p2v.worker.execute_image_migration_task", bind=True, max_retries=2)
def execute_image_migration_task(self, job_id: str) -> Dict[str, Any]:
    """Celery Worker entrypoint for standalone VHDX / VMDK / OVA -> QCOW2 -> Infinitystack VM migration."""
    from app.worker.image_migration import execute_image_migration_job

    sync_runtime_settings_from_db()
    return execute_image_migration_job(job_id)

