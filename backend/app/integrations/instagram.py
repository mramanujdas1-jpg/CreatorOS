"""Instagram through Meta's Unified Login (Facebook Login for Business with config_id).
Uses the Meta App ID, App Secret, and the Configuration ID (INSTAGRAM_LOGIN_CONFIG_ID).
Accounts the person shared are read from /me/assigned_instagram_accounts (Meta's Unified Login guide).
The older Page-based lookup is kept as a fallback."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet


class InstagramAdapter(PlatformAdapter):
    name = "instagram"
    label = "Instagram"

    def _app_id(self) -> str:
        return settings.instagram_app_id or settings.facebook_app_id

    def _app_secret(self) -> str:
        return settings.instagram_app_secret or settings.facebook_app_secret

    def _graph(self) -> str:
        return f"https://graph.facebook.com/{settings.facebook_api_version}"

    def configured(self) -> bool:
        return bool(self._app_id() and self._app_secret() and settings.instagram_login_config_id)

    def authorize_url(self, state: str, redirect_uri: str, code_challenge: str) -> str:
        query = urlencode({
            "client_id": self._app_id(),
            "redirect_uri": redirect_uri,
            "config_id": settings.instagram_login_config_id,
            "response_type": "code",
            "override_default_response_type": "true",
            "state": state,
        })
        return f"https://www.facebook.com/{settings.facebook_api_version}/dialog/oauth?{query}"

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> TokenSet:
        code = code.split("#")[0]
        first = self._request(
            "GET",
            f"{self._graph()}/oauth/access_token",
            "Connecting to Instagram",
            params={
                "client_id": self._app_id(),
                "client_secret": self._app_secret(),
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        if "access_token" not in first:
            raise PlatformError("Meta did not return an access token for Instagram.")
        token, expires_in = first["access_token"], first.get("expires_in")
        # Best effort: extend a normal user token. A system-user token (never expires) may not need or allow this,
        # so a failure here keeps the token we already have instead of failing the whole connection.
        try:
            longer = self._request(
                "GET",
                f"{self._graph()}/oauth/access_token",
                "Extending the Instagram connection",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": self._app_id(),
                    "client_secret": self._app_secret(),
                    "fb_exchange_token": token,
                },
            )
            if longer.get("access_token"):
                token = longer["access_token"]
                expires_in = longer.get("expires_in", expires_in)
        except PlatformError:
            pass
        # A Meta login configuration ID is not a granted permission; preserve scopes only if the provider returns them.
        return TokenSet(token, None, expires_in, str(first.get("scope") or ""))

    def _find_ig_account(self, access_token: str) -> dict:
        """Returns {'id': ..., 'username': ...} for the Instagram professional account the person shared."""
        try:
            shared = self._request(
                "GET",
                f"{self._graph()}/me/assigned_instagram_accounts",
                "Reading your shared Instagram accounts",
                retryable=True,
                headers={"Authorization": f"Bearer {access_token}"},
                params={"fields": "id,username"},
            )
            for ig in shared.get("data", []):
                if ig.get("id"):
                    return ig
        except PlatformError:
            pass
        # Fallback: the older lookup through a linked Facebook Page.
        data = self._request(
            "GET",
            f"{self._graph()}/me/accounts",
            "Reading your linked Instagram Business account",
            retryable=True,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"fields": "id,name,instagram_business_account{id,username}"},
        )
        for page in data.get("data", []):
            ig = page.get("instagram_business_account")
            if ig and ig.get("id"):
                return ig
        raise PlatformError("No Instagram professional account was shared with CreatorOS.", "no_channel")

    def account_info(self, access_token: str) -> AccountInfo:
        ig = self._find_ig_account(access_token)
        username = ig.get("username", "")
        return AccountInfo(str(ig["id"]), f"@{username}" if username else "Instagram account")

    def revoke(self, token: str) -> None:
        self.http.delete(f"{self._graph()}/me/permissions", headers={"Authorization": f"Bearer {token}"})

    def overview(self, access_token: str, cursor: str | None = None) -> dict:
        if cursor and len(cursor) > 256:
            raise PlatformError("Instagram returned an invalid page cursor. Refresh the workspace.", "invalid_cursor")
        ig = self._find_ig_account(access_token)
        details = self._request(
            "GET",
            f"{self._graph()}/{ig['id']}",
            "Reading your Instagram profile",
            retryable=True,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"fields": "id,username,name,followers_count,follows_count,media_count"},
        )
        media = self._request(
            "GET",
            f"{self._graph()}/{ig['id']}/media",
            "Reading your Instagram posts",
            retryable=True,
            params={
                "fields": "id,caption,media_type,permalink,timestamp,like_count,comments_count",
                "limit": 10,
                **({"after": cursor} if cursor else {}),
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return {
            "profile": {
                "username": details.get("username") or ig.get("username"),
                "account_type": "BUSINESS",
                "followers": details.get("followers_count"),
                "following": details.get("follows_count"),
                "posts": details.get("media_count"),
            },
            "media": [
                {
                    "id": m["id"],
                    "caption": m.get("caption"),
                    "type": m.get("media_type"),
                    "link": m.get("permalink"),
                    "published_at": m.get("timestamp"),
                    "likes": m.get("like_count"),
                    "comments": m.get("comments_count"),
                }
                for m in media.get("data", [])
            ],
            "next_cursor": (media.get("paging") or {}).get("cursors", {}).get("after")
            if (media.get("paging") or {}).get("next") else None,
        }
