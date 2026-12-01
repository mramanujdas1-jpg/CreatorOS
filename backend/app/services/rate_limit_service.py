"""Atomic, database-backed request limits shared by all API instances."""
from datetime import timedelta
import hashlib
import time
from threading import Lock

from fastapi import Depends, HTTPException, Request
from sqlalchemy import case, delete, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..database import get_db
from ..models.security import ApiRateLimitBucket
from ..models.user import utcnow

GENERAL_LIMIT = 300
EXPENSIVE_LIMIT = 30
USER_AI_LIMIT = 10
WINDOW_SECONDS = 60
BUCKET_RETENTION = timedelta(days=2)
_cleanup_lock = Lock()
_last_cleanup_monotonic = 0.0


def _caller_identity(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    authorization = request.headers.get("authorization", "")
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    # Hash before any value reaches the database. Token rotation creates a new
    # short-lived bucket; expired buckets are removed by periodic cleanup.
    token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else "anonymous"
    return hashlib.sha256(f"{host}\0{token_digest}".encode("utf-8")).hexdigest()


def _category(path: str) -> tuple[str, int]:
    expensive_paths = (
        "/api/ai/", "/api/agent/", "/api/analytics/trends", "/api/analytics/content-analyzer",
        "/api/brand/content-ideas", "/api/video/ai-plan", "/api/video/subtitles/generate",
        "/api/video/analyze",
    )
    if any(path == prefix or path.startswith(prefix) for prefix in expensive_paths):
        return "expensive", EXPENSIVE_LIMIT
    return "general", GENERAL_LIMIT


def _cleanup_old_buckets(db: Session, now_monotonic: float) -> None:
    global _last_cleanup_monotonic
    if now_monotonic - _last_cleanup_monotonic < 3600:
        return
    with _cleanup_lock:
        if now_monotonic - _last_cleanup_monotonic < 3600:
            return
        db.execute(delete(ApiRateLimitBucket).where(
            ApiRateLimitBucket.updated_at < utcnow() - BUCKET_RETENTION,
        ))
        db.commit()
        _last_cleanup_monotonic = now_monotonic


def _increment_bucket(db: Session, category: str, identity: str, window_start: int) -> int:
    bucket_key = hashlib.sha256(f"{category}:{identity}".encode("utf-8")).hexdigest()
    values = {
        "bucket_key": bucket_key,
        "window_start": window_start,
        "request_count": 1,
        "updated_at": utcnow(),
    }
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        insert = sqlite_insert(ApiRateLimitBucket)
    elif dialect == "postgresql":
        insert = pg_insert(ApiRateLimitBucket)
    else:
        raise RuntimeError("API rate limiting requires SQLite or PostgreSQL.")
    statement = insert.values(**values).on_conflict_do_update(
        index_elements=[ApiRateLimitBucket.bucket_key],
        set_={
            "window_start": window_start,
            "request_count": case(
                (ApiRateLimitBucket.window_start == window_start, ApiRateLimitBucket.request_count + 1),
                else_=1,
            ),
            "updated_at": utcnow(),
        },
    ).returning(ApiRateLimitBucket.request_count)
    request_count = db.scalar(statement)
    if request_count is None:
        raise RuntimeError("The API rate-limit counter did not return a result.")
    return int(request_count)


def allow_request(db: Session, request: Request, *, now_epoch: int | None = None) -> tuple[bool, int]:
    """Atomically increment the caller's fixed-minute bucket and return allowance/count."""
    if request.method == "OPTIONS" or not request.url.path.startswith("/api/") or request.url.path in ("/api/health", "/api/config/public"):
        return True, 0

    now_epoch = int(time.time()) if now_epoch is None else now_epoch
    window_start = now_epoch - (now_epoch % WINDOW_SECONDS)
    now_monotonic = time.monotonic()
    try:
        _cleanup_old_buckets(db, now_monotonic)
        identity = _caller_identity(request)
        category, limit = _category(request.url.path)
        request_count = _increment_bucket(db, category, identity, window_start)
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Request rate controls are temporarily unavailable. Please try again shortly.",
        ) from error

    return request_count <= limit, request_count


def consume_user_ai_allowance(db: Session, user_id: int, *, now_epoch: int | None = None) -> bool:
    """Persist the AI allowance by authenticated database user, across token rotations and instances."""
    now_epoch = int(time.time()) if now_epoch is None else now_epoch
    window_start = now_epoch - (now_epoch % WINDOW_SECONDS)
    try:
        _cleanup_old_buckets(db, time.monotonic())
        request_count = _increment_bucket(db, "authenticated_ai", str(int(user_id)), window_start)
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Request rate controls are temporarily unavailable. Please try again shortly.",
        ) from error
    return request_count <= USER_AI_LIMIT


def enforce_user_ai_limit(db: Session, user_id: int, *, now_epoch: int | None = None) -> None:
    if not consume_user_ai_allowance(db, user_id, now_epoch=now_epoch):
        raise HTTPException(
            status_code=429,
            detail="Too many AI requests. Please wait a minute and try again.",
            headers={"Retry-After": str(WINDOW_SECONDS)},
        )


def enforce_api_rate_limit(request: Request, db: Session = Depends(get_db)) -> None:
    allowed, _count = allow_request(db, request)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait before trying again.",
            headers={"Retry-After": str(WINDOW_SECONDS)},
        )
