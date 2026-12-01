"""Starts the CreatorOS API.  Run from the backend folder:  py -m uvicorn app.main:app --reload --port 8000"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text

from . import models  # noqa: F401  (registers the tables)
from .models import media as media_model  # noqa: F401  (registers the media_files table)
from .models import video as video_model  # noqa: F401  (registers the video_jobs table)
from .models.user import utcnow
from .models.video import VideoJob
from .automation.scheduler import start_scheduler
from .config import settings
from .database import Base, SessionLocal, engine
from .mongo import attach_mongo_sync, hydrate_from_mongo, mongo_diagnostics
from .routers import account, ai, analytics, automation, brand, connections, media, video


def _ensure_column(table: str, column: str, ddl_type: str) -> None:
    cols = {col["name"] for col in inspect(engine).get_columns(table)}
    if column not in cols:
        with engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


def _ensure_schema_columns() -> None:
    """Non-destructive column upgrades for existing SQLite/SQL databases without deleting creatoros.db."""
    _ensure_column("media_files", "suggested_tags", "VARCHAR(500) NOT NULL DEFAULT ''")
    _ensure_column("media_files", "folder", "VARCHAR(80) NOT NULL DEFAULT ''")
    _ensure_column("reminder_plans", "platform", "VARCHAR(20) NOT NULL DEFAULT 'youtube'")
    _ensure_column("reminder_plans", "auto_prepare", "BOOLEAN NOT NULL DEFAULT 0")
    _ensure_column("reminder_plans", "preferred_tags", "VARCHAR(200) NOT NULL DEFAULT ''")
    _ensure_column("reminder_plans", "template", "VARCHAR(40) NOT NULL DEFAULT 'vertical_30s'")
    _ensure_column("content_drafts", "media_file_id", "INTEGER REFERENCES media_files(id) ON DELETE SET NULL")
    _ensure_column("content_drafts", "hashtags", "VARCHAR(500) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "trend_note", "VARCHAR(500) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "article_url", "VARCHAR(500) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "publish_status", "VARCHAR(30) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "external_post_id", "VARCHAR(120) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "publish_error", "VARCHAR(500) NOT NULL DEFAULT ''")
    _ensure_column("content_drafts", "scheduled_for", "DATETIME")
    _ensure_column("content_drafts", "published_at", "DATETIME")
    _ensure_column("users", "trend_region", "VARCHAR(8)")
    _ensure_column("users", "autopilot_paused", "BOOLEAN NOT NULL DEFAULT 0")
    _ensure_column("collaborations", "creator_user_id", "INTEGER REFERENCES users(id)")
    _ensure_column("brand_profiles", "goals", "VARCHAR(300) NOT NULL DEFAULT ''")
    _ensure_column("brand_profiles", "budget", "VARCHAR(60) NOT NULL DEFAULT ''")
    _ensure_column("brand_profiles", "onboarding_completed", "BOOLEAN NOT NULL DEFAULT 0")


def _recover_stuck_video_jobs() -> None:
    db = SessionLocal()
    try:
        stuck = db.query(VideoJob).filter(VideoJob.status.in_(["queued", "processing"])).all()
        for job in stuck:
            job.status = "failed"
            job.error_message = "Server restarted before export finished."
            job.finished_at = utcnow()
        if stuck:
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    _ensure_schema_columns()
    attach_mongo_sync(SessionLocal)
    hydrate_from_mongo(SessionLocal)
    _recover_stuck_video_jobs()
    scheduler = start_scheduler() if settings.scheduler_enabled else None
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="CreatorOS API", lifespan=lifespan)

# Only our own frontend may call the API from a browser. The session token travels in the Authorization header.
_configured_origins = [o.strip().rstrip("/") for o in settings.frontend_origin.split(",") if o.strip()]
if "http://localhost:5500" in _configured_origins and "http://127.0.0.1:5500" not in _configured_origins:
    _configured_origins.append("http://127.0.0.1:5500")
_allowed_origins = list(
    dict.fromkeys(
        [
            *_configured_origins,
            "https://creatoros-frontend-theta.vercel.app",
        ]
    )
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_origin_regex=r"https://creatoros-frontend.*\.vercel\.app",
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Range"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)

app.include_router(account.router)
app.include_router(automation.router)
app.include_router(connections.router)
app.include_router(media.router)
app.include_router(ai.router)
app.include_router(analytics.router)
app.include_router(video.router)
app.include_router(brand.router)


@app.get("/api/health")
def health():
    diag = mongo_diagnostics()
    payload = {"status": "ok", "mongodb": diag["status"]}
    if diag.get("detail"):
        payload["mongodb_detail"] = diag["detail"]
    return payload