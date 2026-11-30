"""Instagram through Meta's Unified Login (Facebook Login for Business with config_id).
Uses the Meta App ID, App Secret, and Facebook Login for Business Configuration ID (INSTAGRAM_LOGIN_CONFIG_ID)."""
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
        short = self._request(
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
        if "access_token" not in short:
            raise PlatformError("Meta did not return an access token for Instagram.")
        long = self._request(
            "GET",
            f"{self._graph()}/oauth/access_token",
            "Extending the Instagram connection",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": self._app_id(),
                "client_secret": self._app_secret(),
                "fb_exchange_token": short["access_token"],
            },
        )
        return TokenSet(long["access_token"], None, long.get("expires_in"), f"config_id:{settings.instagram_login_config_id}")

    def _find_ig_account(self, access_token: str, fields: str) -> dict:
        data = self._request(
            "GET",
            f"{self._graph()}/me/accounts",
            "Reading your linked Instagram Business account",
            params={
                "fields": f"id,name,instagram_business_account{{{fields}}}",
                "access_token": access_token,
            },
        )
        for page in data.get("data", []):
            ig = page.get("instagram_business_account")
            if ig and ig.get("id"):
                return ig
        raise PlatformError("No Instagram Business or Creator account is linked to your Facebook Page.", "no_channel")

    def account_info(self, access_token: str) -> AccountInfo:
        ig = self._find_ig_account(access_token, "id,username")
        username = ig.get("username", "")
        return AccountInfo(str(ig["id"]), f"@{username}" if username else "Instagram account")

    def revoke(self, token: str) -> None:
        self.http.delete(f"{self._graph()}/me/permissions", params={"access_token": token})

    def overview(self, access_token: str) -> dict:
        ig = self._find_ig_account(access_token, "id,username,name,followers_count,follows_count,media_count")
        media = self._request(
            "GET",
            f"{self._graph()}/{ig['id']}/media",
            "Reading your Instagram posts",
            params={
                "fields": "id,caption,media_type,permalink,timestamp,like_count,comments_count",
                "limit": 10,
                "access_token": access_token,
            },
        )
        return {
            "profile": {
                "username": ig.get("username"),
                "account_type": "BUSINESS",
                "followers": ig.get("followers_count"),
                "following": ig.get("follows_count"),
                "posts": ig.get("media_count"),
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
        }
