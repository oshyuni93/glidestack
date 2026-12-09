from contextlib import asynccontextmanager
import logging
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import api_v1_router
from app.api.v1.staging import router as staging_router
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.seed import seed_initial_data
from app.services.runtime_settings import (
    ensure_default_infinitystack_endpoint,
    get_all_configured_harvester_tokens,
    load_runtime_settings_from_db,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from sqlalchemy import inspect as sa_inspect, text

    Base.metadata.create_all(bind=engine)
    # Safe additive column migrations for existing local SQLite/PostgreSQL databases
    additive_columns = [
        ("source_disks", "disk_metadata", "JSON"),
        ("users", "display_name", "VARCHAR(128) NOT NULL DEFAULT ''"),
        ("source_agents", "communication_mode", "VARCHAR(16) NOT NULL DEFAULT 'POLL'"),
        ("source_agents", "poll_interval_seconds", "INTEGER NOT NULL DEFAULT 2"),
        ("source_agents", "last_poll_at", "VARCHAR(64) DEFAULT ''"),
        ("agent_command_executions", "dispatch_mode", "VARCHAR(16) NOT NULL DEFAULT 'POLL'"),
        ("agent_command_executions", "claimed_at", "VARCHAR(64) DEFAULT ''"),
        ("agent_command_executions", "completed_at", "VARCHAR(64) DEFAULT ''"),
        # PRD v1.2 / Detailed Design v1.1 additive columns
        ("migration_plans", "version", "INTEGER NOT NULL DEFAULT 1"),
        ("migration_plans", "spec_hash", "VARCHAR(128) NOT NULL DEFAULT ''"),
        ("migration_jobs", "plan_version", "INTEGER NOT NULL DEFAULT 1"),
        ("migration_jobs", "plan_hash", "VARCHAR(128) NOT NULL DEFAULT ''"),
        ("migration_jobs", "verified_bytes", "BIGINT DEFAULT 0"),
        ("migration_jobs", "attempt", "INTEGER NOT NULL DEFAULT 1"),
        ("migration_jobs", "lease_epoch", "BIGINT NOT NULL DEFAULT 0"),
        ("migration_jobs", "error_remediation", "TEXT DEFAULT ''"),
        ("checkpoints", "base_generation", "VARCHAR(64) DEFAULT ''"),
        ("checkpoints", "schema_version", "INTEGER NOT NULL DEFAULT 1"),
        ("checkpoints", "block_size", "INTEGER NOT NULL DEFAULT 4194304"),
        ("checkpoints", "logical_size", "BIGINT NOT NULL DEFAULT 0"),
        ("checkpoints", "epoch", "BIGINT NOT NULL DEFAULT 0"),
        ("checkpoints", "map_uri", "VARCHAR(512) DEFAULT ''"),
        ("checkpoints", "map_sha256", "VARCHAR(128) DEFAULT ''"),
        ("disk_images", "generation", "INTEGER NOT NULL DEFAULT 1"),
        ("disk_images", "image_stage", "VARCHAR(32) NOT NULL DEFAULT 'test'"),
        ("disk_images", "adaptation_id", "VARCHAR(64) DEFAULT ''"),
        ("target_vms", "vm_stage", "VARCHAR(32) NOT NULL DEFAULT 'test'"),
        ("target_vms", "storage_class", "VARCHAR(128) NOT NULL DEFAULT 'harvester-longhorn'"),
        ("target_vms", "production_writes_started_at", "VARCHAR(64) DEFAULT ''"),
        ("idempotency_records", "request_hash", "VARCHAR(128) NOT NULL DEFAULT ''"),
    ]
    inspector = sa_inspect(engine)
    table_cols_cache = {}
    for tbl, col, ddl in additive_columns:
        try:
            if tbl not in table_cols_cache:
                table_cols_cache[tbl] = {c["name"] for c in inspector.get_columns(tbl)}
            if col not in table_cols_cache[tbl]:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}"))
                table_cols_cache[tbl].add(col)
        except Exception:
            pass
    db = SessionLocal()
    try:
        load_runtime_settings_from_db(db)
        ensure_default_infinitystack_endpoint(db, updated_by="system")
        db.commit()
        seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    description=(
        "PRD v1.2 / Detailed Design v1.1 Control Plane API for Physical-to-Virtual (P2V) Migration to "
        "Infinitystack v1.8.2."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_v1_router)
app.include_router(staging_router)

_logger = logging.getLogger("glidestack.api")


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Ensure every unexpected server error returns structured JSON detail instead of bare text."""
    _logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    msg = str(exc).strip() or type(exc).__name__
    for tok in get_all_configured_harvester_tokens():
        if tok and tok in msg:
            msg = msg.replace(tok, "***MASKED***")
    if settings.windows_staging_smb_password and settings.windows_staging_smb_password in msg:
        msg = msg.replace(settings.windows_staging_smb_password, "***MASKED***")
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"[{type(exc).__name__}] {msg}",
            "error_type": type(exc).__name__,
            "path": request.url.path,
        },
    )


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "p2v-control-plane-api",
        "version": settings.version,
        "execution_mode": settings.execution_mode,
        "target_platform": "Infinitystack v1.8.2",
    }


FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend-ui")
