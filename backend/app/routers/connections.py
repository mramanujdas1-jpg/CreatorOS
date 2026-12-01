"""Linking Instagram, Facebook and YouTube. Tokens never leave the server: the browser only ever sees names and statuses."""
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformAdapter, PlatformError
from ..integrations.registry import ADAPTERS
from ..models.social import LinkedInContact
from ..models.user import User
from ..security import encryption
from ..security.permissions import require_role
from ..services import connection_service as service

router = APIRouter(prefix="/api/connections", tags=["connections"])
PAGE = "/pages/social-accounts.html"
logger = logging.getLogger(__name__)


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
        result.append({"platform": adapter.name, "label": adapter.label, "configured": adapter.configured(),
                       "connected": connection is not None, "account_name": connection.display_name if connection else None,
                       "connected_at": connection.created_at if connection else None})
    return result


@router.post("/{platform}/start")
def start(platform: str, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    adapter = _adapter(platform)
    _ready(adapter)
    return {"authorize_url": service.start(db, user, adapter)}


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
def overview(platform: str, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    adapter = _adapter(platform)
    connection = service.get_connection(db, user, platform)
    if not connection:
        raise HTTPException(status_code=404, detail="Not connected.")
    _ready(adapter)
    try:
        return adapter.overview(service.usable_token(db, connection, adapter))
    except PlatformError as problem:
        raise HTTPException(status_code=502, detail=str(problem))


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
