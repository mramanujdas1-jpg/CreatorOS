"""Checks the session token that Clerk gives the browser. We never see passwords, phone codes or Google logins.
Steps (from Clerk's documentation): verify the RS256 signature with Clerk's public key, check expiry,
check the issuer, and check that the token came from our own frontend (the azp claim)."""
import jwt
from jwt import PyJWKClient

from ..config import settings

_client: PyJWKClient | None = None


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
    authorized_party = claims.get("azp")
    if authorized_party and authorized_party != settings.frontend_origin:
        raise TokenError("Invalid session origin.")
    return claims
