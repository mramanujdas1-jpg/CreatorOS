"""Linking Instagram, Facebook and YouTube. Tokens never leave the server: the browser only ever sees names and statuses."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformAdapter, PlatformError
from ..integrations.registry import ADAPTERS
from ..models.user import User
from ..security import encryption
from ..security.permissions import current_user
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
def list_connections(user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = []
    for adapter in ADAPTERS.values():
        connection = service.get_connection(db, user, adapter.name)
        result.append({"platform": adapter.name, "label": adapter.label, "configured": adapter.configured(),
                       "connected": connection is not None, "account_name": connection.display_name if connection else None,
                       "connected_at": connection.created_at if connection else None})
    return result


@router.post("/{platform}/start")
def start(platform: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
def disconnect(platform: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    service.disconnect(db, user, _adapter(platform))


@router.get("/{platform}/overview")
def overview(platform: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    adapter = _adapter(platform)
    connection = service.get_connection(db, user, platform)
    if not connection:
        raise HTTPException(status_code=404, detail="Not connected.")
    _ready(adapter)
    try:
        return adapter.overview(service.usable_token(db, connection, adapter))
    except PlatformError as problem:
        raise HTTPException(status_code=502, detail=str(problem))
