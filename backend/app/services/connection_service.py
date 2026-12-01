"""Linking and unlinking social accounts. Routers call these functions."""
import base64
import hashlib
import json
import secrets
from datetime import datetime, timezone, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..integrations.base import PlatformAdapter, PlatformError
from ..models.social import OAuthState, SocialConnection, SocialContent
from ..models.user import User, utcnow
from ..security.encryption import decrypt, encrypt

STATE_MINUTES = 10


def redirect_uri(platform: str) -> str:
    """The address the platform sends the browser back to. It must be registered in Google or Meta exactly like this."""
    return f"{settings.api_public_url}/api/connections/{platform}/callback"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def start(db: Session, user: User, adapter: PlatformAdapter) -> str:
    db.execute(delete(OAuthState).where(OAuthState.expires_at < utcnow()))  # tidy up old attempts
    state, (verifier, challenge) = secrets.token_urlsafe(32), _pkce()
    authorize_url = adapter.authorize_url(state, redirect_uri(adapter.name), challenge)
    db.add(OAuthState(state=state, user_id=user.id, platform=adapter.name, code_verifier=verifier,
                      expires_at=utcnow() + timedelta(minutes=STATE_MINUTES)))
    db.commit()
    return authorize_url


def get_connection(db: Session, user: User, platform: str) -> SocialConnection | None:
    return db.scalar(select(SocialConnection).where(SocialConnection.user_id == user.id, SocialConnection.platform == platform))


def finish(db: Session, adapter: PlatformAdapter, code: str, state: str) -> SocialConnection:
    """Completes a sign-in. The user comes from the stored state, never from anything the browser sends."""
    row = db.scalar(select(OAuthState).where(OAuthState.state == state, OAuthState.platform == adapter.name))
    if not row:
        raise PlatformError("This sign-in link is not valid.", "invalid_state")
    db.delete(row)
    db.commit()  # each state works once, even if a later step fails
    if row.expires_at < utcnow():
        raise PlatformError("This sign-in link expired.", "expired_state")
    tokens = adapter.exchange_code(code, redirect_uri(adapter.name), row.code_verifier)
    info = adapter.account_info(tokens.access_token)
    expires_at = utcnow() + timedelta(seconds=tokens.expires_in) if tokens.expires_in else None
    connection = db.scalar(select(SocialConnection).where(SocialConnection.user_id == row.user_id, SocialConnection.platform == adapter.name))
    if connection is None:
        connection = SocialConnection(user_id=row.user_id, platform=adapter.name)
        db.add(connection)
    connection.account_id, connection.display_name = info.account_id, info.display_name
    connection.access_token_enc = encrypt(tokens.access_token)
    if tokens.refresh_token:  # Google only sends a refresh token when it chooses to, so keep the old one otherwise
        connection.refresh_token_enc = encrypt(tokens.refresh_token)
    connection.expires_at, connection.scopes = expires_at, tokens.scope[:500]
    connection.refresh_expires_at = (
        utcnow() + timedelta(seconds=tokens.refresh_expires_in) if tokens.refresh_expires_in else None
    )
    connection.last_sync_error = ""
    db.commit()
    return connection


def usable_token(db: Session, connection: SocialConnection, adapter: PlatformAdapter) -> str:
    """Returns a working access token, renewing it first when it is about to expire."""
    if connection.expires_at and connection.expires_at <= utcnow() + timedelta(seconds=60):
        if connection.refresh_token_enc:
            secret = decrypt(connection.refresh_token_enc)
        elif adapter.refresh_uses_access_token:
            secret = decrypt(connection.access_token_enc)
        else:
            raise PlatformError("This connection has expired. Disconnect and connect again.", "expired")
        renewed = adapter.refresh(secret)
        connection.access_token_enc = encrypt(renewed.access_token)
        if renewed.refresh_token:
            connection.refresh_token_enc = encrypt(renewed.refresh_token)
        connection.expires_at = utcnow() + timedelta(seconds=renewed.expires_in) if renewed.expires_in else None
        if renewed.refresh_expires_in:
            connection.refresh_expires_at = utcnow() + timedelta(seconds=renewed.refresh_expires_in)
        db.commit()
    return decrypt(connection.access_token_enc)


def _published_at(value) -> datetime | None:
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def record_overview(db: Session, connection: SocialConnection, overview: dict) -> int:
    """Persist bounded content snapshots and provider-native metrics for an owner's explicit workspace view."""
    records = overview.get("videos") or overview.get("media") or []
    persisted = 0
    if isinstance(records, list):
        for item in records[:25]:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            external_id = str(item["id"])[:160]
            row = db.scalar(select(SocialContent).where(
                SocialContent.connection_id == connection.id,
                SocialContent.user_id == connection.user_id,
                SocialContent.external_id == external_id,
            ))
            if row is None:
                row = SocialContent(
                    connection_id=connection.id,
                    user_id=connection.user_id,
                    platform=connection.platform,
                    external_id=external_id,
                )
                db.add(row)
            row.title = str(item.get("title") or item.get("caption") or "")[:300]
            row.content_type = str(item.get("type") or ("video" if "duration" in item or "thumbnail" in item else "post"))[:40]
            row.permalink = str(item.get("link") or "")[:1000]
            row.published_at = _published_at(item.get("published_at"))
            metrics = {name: item.get(name) for name in ("views", "likes", "comments", "shares", "duration") if item.get(name) is not None}
            row.metrics_json = json.dumps(metrics, separators=(",", ":"))
            row.fetched_at = utcnow()
            persisted += 1
    connection.last_synced_at = utcnow()
    connection.last_sync_error = ""
    db.commit()
    return persisted


def record_sync_error(db: Session, connection: SocialConnection, error: str) -> None:
    connection.last_sync_error = str(error)[:300]
    db.commit()


def disconnect(db: Session, user: User, adapter: PlatformAdapter) -> None:
    connection = get_connection(db, user, adapter.name)
    if not connection:
        return
    try:  # best effort: tell the platform to cancel the access, but always delete our copy
        token_enc = connection.access_token_enc if adapter.revoke_uses_access_token else (connection.refresh_token_enc or connection.access_token_enc)
        adapter.revoke(decrypt(token_enc))
    except Exception:
        pass
    db.execute(delete(SocialContent).where(SocialContent.connection_id == connection.id, SocialContent.user_id == user.id))
    db.delete(connection)
    db.commit()
