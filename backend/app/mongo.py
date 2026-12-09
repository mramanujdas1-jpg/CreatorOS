"""Compatible MongoDB Atlas persistence layer alongside SQLAlchemy.
Uses MONGODB_URL and MONGODB_DATABASE when configured; no-ops cleanly when unset."""
import logging
import re
from datetime import datetime, timezone
from typing import Any

import certifi
from pymongo import MongoClient
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, sessionmaker

from . import config as app_config
from .models.automation import (
    AutomationRule,
    AutopilotLog,
    AutopilotSetting,
    ContentDraft,
    Notification,
    ReminderPlan,
)
from .models.agent import AgentAuditEvent, AgentConversation, AgentMessage, AgentPlan, AgentPreference, AgentTask
from .models.brand import BrandProduct, BrandProfile, Campaign, Collaboration, CreatorDealProfile
from .models.media import MediaFile
from .models.social import LinkedInContact, OAuthState, SocialConnection
from .models.user import User
from .models.video import VeoGenerationJob, VideoJob, VideoProject

logger = logging.getLogger(__name__)

ORDERED_MODELS = (
    User,
    CreatorDealProfile,
    BrandProfile,
    BrandProduct,
    Campaign,
    Collaboration,
    SocialConnection,
    LinkedInContact,
    OAuthState,
    MediaFile,
    ReminderPlan,
    Notification,
    AutopilotSetting,
    AutopilotLog,
    AutomationRule,
    VideoProject,
    VideoJob,
    VeoGenerationJob,
    ContentDraft,
    AgentConversation,
    AgentMessage,
    AgentPlan,
    AgentTask,
    AgentPreference,
    AgentAuditEvent,
)

_client: MongoClient | None = None
_client_url: str = ""
_hydrating = False


def get_mongo_client() -> MongoClient | None:
    global _client, _client_url
    url = app_config.settings.mongodb_url
    if not url:
        return None
    if _client is None or _client_url != url:
        if _client is not None:
            try:
                _client.close()
            except Exception:
                pass
        kwargs: dict[str, Any] = {
            "serverSelectionTimeoutMS": 8000,
            "connectTimeoutMS": 10000,
            "socketTimeoutMS": 10000,
        }
        if url.startswith("mongodb+srv://") or "tls=true" in url.lower() or "ssl=true" in url.lower():
            kwargs["tlsCAFile"] = certifi.where()
        _client = MongoClient(url, **kwargs)
        _client_url = url
    return _client


def get_mongo_db():
    client = get_mongo_client()
    if client is None:
        return None
    return client[app_config.settings.mongodb_database]


def reset_mongo_client() -> None:
    global _client, _client_url
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
    _client = None
    _client_url = ""


def _sanitize_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {exc}"
    msg = re.sub(r"(mongodb(?:\+srv)?://)[^@\s]+@", r"\1***:***@", msg)
    msg = re.sub(r"[A-Za-z0-9._%+\-]+:[^@\s]+@", "***:***@", msg)
    return msg[:220]


def mongo_diagnostics() -> dict[str, str]:
    try:
        client = get_mongo_client()
    except Exception as exc:
        safe = _sanitize_error(exc)
        logger.warning("MongoDB client init failed: %s", safe)
        return {"status": "error", "detail": safe}
    if client is None:
        return {"status": "not_configured"}
    try:
        client.admin.command("ping")
        return {"status": "connected"}
    except Exception as exc:
        safe = _sanitize_error(exc)
        logger.warning("MongoDB ping failed: %s", safe)
        return {"status": "error", "detail": safe}


def mongo_status() -> str:
    return mongo_diagnostics()["status"]


def _row_to_doc(obj: Any) -> tuple[str, dict[str, Any]]:
    mapper = inspect(type(obj))
    table = mapper.local_table.name
    doc: dict[str, Any] = {}
    for col in mapper.column_attrs:
        val = getattr(obj, col.key)
        if isinstance(val, datetime) and val.tzinfo is not None:
            val = val.astimezone(timezone.utc).replace(tzinfo=None)
        doc[col.key] = val
    if "id" in doc and doc["id"] is not None:
        doc["_id"] = doc["id"]
    return table, doc


def attach_mongo_sync(session_factory: sessionmaker[Session]) -> None:
    """Mirror SQLAlchemy commits to MongoDB Atlas without blocking tests or local SQLite when unset."""

    @event.listens_for(session_factory, "after_flush")
    def _collect_changes(session: Session, _flush_context) -> None:
        if _hydrating or not app_config.settings.mongodb_url:
            return
        upserts: list[tuple[str, dict[str, Any]]] = session.info.setdefault("_mongo_upserts", [])
        deletes: list[tuple[str, Any]] = session.info.setdefault("_mongo_deletes", [])
        for obj in list(session.new) + list(session.dirty):
            if hasattr(type(obj), "__tablename__"):
                upserts.append(_row_to_doc(obj))
        for obj in list(session.deleted):
            if hasattr(type(obj), "__tablename__"):
                table, doc = _row_to_doc(obj)
                if "_id" in doc:
                    deletes.append((table, doc["_id"]))

    @event.listens_for(session_factory, "after_commit")
    def _flush_to_mongo(session: Session) -> None:
        upserts = session.info.pop("_mongo_upserts", [])
        deletes = session.info.pop("_mongo_deletes", [])
        if _hydrating or (not upserts and not deletes):
            return
        try:
            mdb = get_mongo_db()
            if mdb is None:
                return
            for table, doc in upserts:
                if "_id" in doc:
                    mdb[table].replace_one({"_id": doc["_id"]}, doc, upsert=True)
            for table, doc_id in deletes:
                mdb[table].delete_one({"_id": doc_id})
        except Exception as exc:
            logger.warning("MongoDB sync failed: %s", type(exc).__name__)

    @event.listens_for(session_factory, "after_rollback")
    def _clear_pending(session: Session) -> None:
        session.info.pop("_mongo_upserts", None)
        session.info.pop("_mongo_deletes", None)


def hydrate_from_mongo(db_factory: sessionmaker[Session]) -> int:
    """Restore empty SQLAlchemy tables from MongoDB Atlas on startup (for ephemeral disks)."""
    global _hydrating
    mdb = get_mongo_db()
    if mdb is None:
        return 0

    restored = 0
    _hydrating = True
    db = db_factory()
    try:
        for model in ORDERED_MODELS:
            table = model.__tablename__
            if db.query(model).count() > 0:
                continue
            docs = list(mdb[table].find())
            if not docs:
                continue
            valid_cols = {c.key for c in inspect(model).column_attrs}
            for doc in docs:
                row_data = {k: v for k, v in doc.items() if k in valid_cols}
                if "id" not in row_data and "_id" in doc:
                    row_data["id"] = doc["_id"]
                db.add(model(**row_data))
                restored += 1
            db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("MongoDB startup hydration skipped: %s", type(exc).__name__)
    finally:
        db.close()
        _hydrating = False
    return restored
