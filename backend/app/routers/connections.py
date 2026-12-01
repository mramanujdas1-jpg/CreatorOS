"""Linking Instagram, Facebook and YouTube. Tokens never leave the server: the browser only ever sees names and statuses."""
import logging
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformAdapter, PlatformError
from ..integrations.registry import ADAPTERS
from ..models.social import LinkedInContact, SocialContent
from ..models.user import User, utcnow
from ..security import encryption
from ..security.permissions import require_role
from ..services import connection_service as service

router = APIRouter(prefix="/api/connections", tags=["connections"])
PAGE = "/pages/social-accounts.html"
logger = logging.getLogger(__name__)

PLATFORM_FEATURES = {
    "instagram": {"available": ["professional profile", "recent media", "available post engagement"],
                  "notes": ["Only Instagram professional accounts and granted Meta scopes are available.", "Publishing and messaging require additional Meta permissions and are not enabled here."]},
    "facebook": {"available": ["personal identity", "authorized Page discovery"],
                 "notes": ["A personal profile is not a Page. Page posts, insights, and publishing need page-level access and reviewed permissions and are not enabled here."]},
    "youtube": {"available": ["channel profile", "recent uploads", "available video statistics"],
                "notes": ["Statistics hidden by YouTube are displayed as unavailable.", "Video publishing is not enabled here."]},
    "tiktok": {"available": ["basic profile", "authorized public videos", "available video statistics"],
               "notes": ["Video list requires TikTok approval for video.list and user consent.", "Direct publishing requires a separately approved Content Posting API and is not enabled here."]},
    "linkedin": {"available": ["member profile", "approved member post publishing"],
                 "notes": ["Member publishing uses the existing approval workflow. Company analytics and Page management are not available."]},
}


def _problem_status(problem: PlatformError) -> int:
    return {
        "expired": 401, "missing_scope": 403, "rate_limited": 429,
        "invalid_cursor": 400, "https_required": 503, "temporary_error": 503,
    }.get(problem.code, 502)


def _adapter(platform: str) -> PlatformAdapter:
    adapter = ADAPTERS.get(platform)
    if not adapter:
        raise HTTPException(status_code=404, detail="Unknown platform.")
    return adapter


def _ready(adapter: PlatformAdapter) -> None:
    if not adapter.configured():
        logger.warning("OAuth start 503 for %s: provider credentials not configured.", adapter.name)
        raise HTTPException(status_code=503, detail=f"{adapter.label} is not set up on the server yet.")
    try:
        encryption._fernet()
    except encryption.EncryptionNotConfigured as exc:
        logger.warning("OAuth start 503 for %s: %s", adapter.name, exc)
        raise HTTPException(status_code=503, detail="Token encryption is not set up on the server yet.")


@router.get("")
def list_connections(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    result = []
    for adapter in ADAPTERS.values():
        connection = service.get_connection(db, user, adapter.name)
        now = utcnow()
        expired = bool(connection and connection.expires_at and connection.expires_at <= now)
        refresh_expired = bool(connection and connection.refresh_expires_at and connection.refresh_expires_at <= now)
        result.append({"platform": adapter.name, "label": adapter.label, "configured": adapter.configured(),
                       "connected": connection is not None, "account_name": connection.display_name if connection else None,
                       "connected_at": connection.created_at if connection else None,
                       "expires_at": connection.expires_at if connection else None,
                       "refresh_expires_at": connection.refresh_expires_at if connection else None,
                       "needs_reconnect": expired and (not connection.refresh_token_enc or refresh_expired) if connection else False,
                       "last_synced_at": connection.last_synced_at if connection else None,
                       "last_sync_error": connection.last_sync_error if connection else "",
                       "scopes": connection.scopes if connection else "",
                       **PLATFORM_FEATURES.get(adapter.name, {"available": [], "notes": []})})
    return result


@router.post("/{platform}/start")
def start(platform: str, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    adapter = _adapter(platform)
    _ready(adapter)
    try:
        return {"authorize_url": service.start(db, user, adapter)}
    except PlatformError as problem:
        raise HTTPException(status_code=_problem_status(problem), detail=str(problem)) from problem


@router.get("/{platform}/callback")
def callback(platform: str, code: str | None = None, state: str | None = None, error: str | None = None, db: Session = Depends(get_db)):
    """The platform sends the browser here. There is no login header on this request, so the user is found through 'state'."""
    adapter, target = _adapter(platform), f"{settings.frontend_origin}{PAGE}"
    if error or not code or not state:
        logger.warning("OAuth callback for %s was cancelled or incomplete (provider error=%s).", platform, (error or "none")[:80])
        return RedirectResponse(f"{target}?error=denied")
    try:
        encryption._fernet()
        service.finish(db, adapter, code, state)
    except PlatformError as problem:
        logger.warning("OAuth callback for %s failed: %s (%s)", platform, problem.code, problem)
        return RedirectResponse(f"{target}?error={problem.code}")
    except encryption.EncryptionNotConfigured:
        logger.warning("OAuth callback for %s failed: token encryption is not configured.", platform)
        return RedirectResponse(f"{target}?error=server_not_ready")
    except Exception as exc:
        logger.error("OAuth callback for %s crashed: %s", platform, type(exc).__name__)
        return RedirectResponse(f"{target}?error=server_error")
    return RedirectResponse(f"{target}?connected={platform}")


@router.delete("/{platform}", status_code=204)
def disconnect(platform: str, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    service.disconnect(db, user, _adapter(platform))


@router.get("/{platform}/overview")
def overview(platform: str, cursor: str | None = Query(default=None, max_length=256),
              user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    adapter = _adapter(platform)
    connection = service.get_connection(db, user, platform)
    if not connection:
        raise HTTPException(status_code=404, detail="Not connected.")
    _ready(adapter)
    try:
        result = adapter.overview(service.usable_token(db, connection, adapter), cursor)
        count = service.record_overview(db, connection, result)
        result["sync"] = {"last_successful_sync_at": connection.last_synced_at, "persisted_items": count}
        return result
    except PlatformError as problem:
        service.record_sync_error(db, connection, str(problem))
        raise HTTPException(status_code=_problem_status(problem), detail=str(problem))


@router.get("/{platform}/content")
def cached_content(platform: str, limit: int = Query(default=25, ge=1, le=100),
                   user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    _adapter(platform)
    connection = service.get_connection(db, user, platform)
    if not connection:
        raise HTTPException(status_code=404, detail="Not connected.")
    rows = db.scalars(
        select(SocialContent).where(
            SocialContent.user_id == user.id,
            SocialContent.connection_id == connection.id,
            SocialContent.platform == platform,
        ).order_by(SocialContent.published_at.desc(), SocialContent.id.desc()).limit(limit)
    ).all()
    return {
        "platform": platform,
        "account_name": connection.display_name,
        "last_synced_at": connection.last_synced_at,
        "last_sync_error": connection.last_sync_error,
        "items": [{
            "id": row.external_id, "title": row.title, "type": row.content_type,
            "link": row.permalink, "published_at": row.published_at,
            "metrics": json.loads(row.metrics_json or "{}"),
        } for row in rows],
    }


class LinkedInContactIn(BaseModel):
    kind: Literal["contact", "brand"] = "contact"
    name: str = Field(min_length=1, max_length=120)
    organization: str = Field(default="", max_length=120)
    status: str = Field(default="To Connect", max_length=40)
    notes: str = Field(default="", max_length=400)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name is required.")
        return cleaned


@router.get("/linkedin/contacts")
def list_linkedin_contacts(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(LinkedInContact).where(LinkedInContact.user_id == user.id).order_by(LinkedInContact.id.desc())
    ).all()
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "name": r.name,
            "organization": r.organization,
            "status": r.status,
            "notes": r.notes,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/linkedin/contacts", status_code=201)
def create_linkedin_contact(
    data: LinkedInContactIn,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    row = LinkedInContact(
        user_id=user.id,
        kind=data.kind,
        name=data.name,
        organization=data.organization.strip(),
        status=data.status.strip() or "To Connect",
        notes=data.notes.strip(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "kind": row.kind,
        "name": row.name,
        "organization": row.organization,
        "status": row.status,
        "notes": row.notes,
        "created_at": row.created_at,
    }


@router.delete("/linkedin/contacts/{contact_id}", status_code=204)
def delete_linkedin_contact(
    contact_id: int,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    row = db.scalar(
        select(LinkedInContact).where(LinkedInContact.id == contact_id, LinkedInContact.user_id == user.id)
    )
    if not row:
        raise HTTPException(status_code=404, detail="Contact not found.")
    db.delete(row)
    db.commit()
