"""LinkedIn through official OAuth 2.0 (self-serve OpenID Connect + Share on LinkedIn member posting only).
Company pages and organization analytics require LinkedIn Community Management API partner approval and are not built."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
SCOPES = "openid profile w_member_social"


class LinkedInAdapter(PlatformAdapter):
    name = "linkedin"
    label = "LinkedIn"

    def configured(self) -> bool:
        return bool(settings.linkedin_client_id and settings.linkedin_client_secret)

    def authorize_url(self, state: str, redirect_uri: str, code_challenge: str) -> str:
        query = urlencode({
            "response_type": "code",
            "client_id": settings.linkedin_client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": SCOPES,
        })
        return f"{AUTH_URL}?{query}"

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> TokenSet:
        data = self._request(
            "POST",
            TOKEN_URL,
            "Connecting to LinkedIn",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": settings.linkedin_client_id,
                "client_secret": settings.linkedin_client_secret,
            },
        )
        if "access_token" not in data:
            raise PlatformError("LinkedIn did not return an access token.")
        return TokenSet(
            data["access_token"],
            data.get("refresh_token"),
            data.get("expires_in"),
            data.get("scope", SCOPES),
        )

    def account_info(self, access_token: str) -> AccountInfo:
        data = self._request(
            "GET",
            USERINFO_URL,
            "Reading your LinkedIn profile",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        sub = data.get("sub")
        if not sub:
            raise PlatformError("LinkedIn did not return a member identifier.")
        display_name = data.get("name") or " ".join(p for p in (data.get("given_name"), data.get("family_name")) if p) or "LinkedIn member"
        return AccountInfo(str(sub), display_name)

    def overview(self, access_token: str) -> dict:
        data = self._request(
            "GET",
            USERINFO_URL,
            "Reading your LinkedIn profile",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return {
            "profile": {
                "name": data.get("name"),
                "sub": data.get("sub"),
            },
            "note": "Self-serve LinkedIn access supports member identity and personal posts. Analytics and company pages require partner approval.",
        }
