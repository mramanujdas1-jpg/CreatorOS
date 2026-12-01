"""Checks the session token that Clerk gives the browser. We never see passwords, phone codes or Google logins.
Steps (from Clerk's documentation): verify the RS256 signature with Clerk's public key, check expiry,
check the issuer, and check that the token came from our own frontend (the azp claim)."""
import re
import jwt
from jwt import PyJWKClient

from ..config import settings

_client: PyJWKClient | None = None
_VERCEL_PREVIEW_RE = re.compile(r"^https://creatoros-frontend.*\.vercel\.app$")


class TokenError(Exception):
    pass


def _jwks() -> PyJWKClient:
    global _client
    if _client is None:
        _client = PyJWKClient(settings.clerk_jwks_url, cache_keys=True)
    return _client


def verify_session_token(token: str) -> dict:
    if not settings.clerk_jwks_url:
        raise TokenError("Sign-in is not configured on the server.")
    try:
        key = _jwks().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=settings.clerk_issuer, leeway=10,
                            options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError as error:
        raise TokenError("Invalid or expired session.") from error
    authorized_party = (claims.get("azp") or "").rstrip("/")
    if authorized_party:
        allowed = {o.strip().rstrip("/") for o in settings.frontend_origin.split(",") if o.strip()}
        if "http://localhost:5500" in allowed:
            allowed.add("http://127.0.0.1:5500")
        allowed.add("https://creatoros-frontend-theta.vercel.app")
        if authorized_party not in allowed and not _VERCEL_PREVIEW_RE.match(authorized_party):
            raise TokenError("Invalid session origin.")
    return claims
