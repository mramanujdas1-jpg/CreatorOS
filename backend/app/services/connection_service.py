"""Linking and unlinking social accounts. Routers call these functions."""
import base64
import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..integrations.base import PlatformAdapter, PlatformError
from ..models.social import OAuthState, SocialConnection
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
    db.add(OAuthState(state=state, user_id=user.id, platform=adapter.name, code_verifier=verifier,
                      expires_at=utcnow() + timedelta(minutes=STATE_MINUTES)))
    db.commit()
    return adapter.authorize_url(state, redirect_uri(adapter.name), challenge)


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
        db.commit()
    return decrypt(connection.access_token_enc)


def disconnect(db: Session, user: User, adapter: PlatformAdapter) -> None:
    connection = get_connection(db, user, adapter.name)
    if not connection:
        return
    try:  # best effort: tell the platform to cancel the access, but always delete our copy
        adapter.revoke(decrypt(connection.refresh_token_enc or connection.access_token_enc))
    except Exception:
        pass
    db.delete(connection)
    db.commit()
