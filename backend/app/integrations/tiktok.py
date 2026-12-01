"""TikTok Login Kit and Display API using the official OAuth and Open APIs."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

API_BASE = "https://open.tiktokapis.com"
SCOPES = "user.info.basic,video.list"
VIDEO_FIELDS = (
    "id,title,video_description,duration,cover_image_url,share_url,create_time,"
    "view_count,like_count,comment_count,share_count"
)


class TikTokAdapter(PlatformAdapter):
    name = "tiktok"
    label = "TikTok"
    revoke_uses_access_token = True

    def configured(self) -> bool:
        return bool(settings.tiktok_client_key and settings.tiktok_client_secret)

    def authorize_url(self, state: str, redirect_uri: str, code_challenge: str) -> str:
        if not redirect_uri.lower().startswith("https://"):
            raise PlatformError("TikTok requires an HTTPS callback URL. Configure the server's public HTTPS URL.", "https_required")
        query = urlencode({
            "client_key": settings.tiktok_client_key,
            "scope": SCOPES,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": state,
        })
        return f"https://www.tiktok.com/v2/auth/authorize/?{query}"

    @staticmethod
    def _payload(data: dict, action: str) -> dict:
        error = data.get("error")
        code = str(error.get("code") or "") if isinstance(error, dict) else str(error or "")
        if code and code.lower() not in {"ok", "0"}:
            if "scope" in code.lower() or "permission" in code.lower():
                raise PlatformError(f"TikTok permission is missing for {action}.", "missing_scope")
            if "token" in code.lower() or "auth" in code.lower():
                raise PlatformError("The TikTok connection expired. Reconnect the account.", "expired")
            raise PlatformError(f"TikTok could not complete {action}.", "provider_error")
        value = data.get("data")
        if not isinstance(value, dict):
            # OAuth token endpoints return token fields directly, while Display API responses wrap data.
            value = data if data.get("access_token") else None
        if not isinstance(value, dict):
            raise PlatformError(f"TikTok returned an unexpected response while {action}.", "invalid_response")
        return value

    def _token_request(self, payload: dict, action: str) -> dict:
        response = self._request("POST", f"{API_BASE}/v2/oauth/token/", action, data=payload)
        if response.get("error") and isinstance(response.get("error"), str):
            raise PlatformError("TikTok rejected the authorization. Check the app setup and reconnect.", "oauth_error")
        return self._payload(response, action)

    def _tokens(self, data: dict) -> TokenSet:
        access = data.get("access_token")
        if not isinstance(access, str) or not access:
            raise PlatformError("TikTok did not return an access token.", "invalid_response")
        return TokenSet(
            access_token=access,
            refresh_token=data.get("refresh_token"),
            expires_in=data.get("expires_in"),
            scope=str(data.get("scope") or ""),
            refresh_expires_in=data.get("refresh_expires_in"),
        )

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> TokenSet:
        if not self.configured():
            raise PlatformError("TikTok is not set up on the server yet.", "not_configured")
        data = self._token_request({
            "client_key": settings.tiktok_client_key,
            "client_secret": settings.tiktok_client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }, "connecting your TikTok account")
        return self._tokens(data)

    def refresh(self, secret: str) -> TokenSet:
        data = self._token_request({
            "client_key": settings.tiktok_client_key,
            "client_secret": settings.tiktok_client_secret,
            "refresh_token": secret,
            "grant_type": "refresh_token",
        }, "refreshing your TikTok connection")
        return self._tokens(data)

    def _authorized(self, access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    def _user(self, access_token: str) -> dict:
        result = self._request(
            "GET", f"{API_BASE}/v2/user/info/", "reading your TikTok profile",
            retryable=True,
            headers=self._authorized(access_token),
            params={"fields": "open_id,display_name,avatar_url,profile_deep_link"},
        )
        data = self._payload(result, "reading your TikTok profile")
        user = data.get("user")
        if not isinstance(user, dict) or not user.get("open_id"):
            raise PlatformError("TikTok did not return a profile for this account.", "no_account")
        return user

    def account_info(self, access_token: str) -> AccountInfo:
        user = self._user(access_token)
        return AccountInfo(str(user["open_id"]), str(user.get("display_name") or "TikTok account")[:150])

    def revoke(self, token: str) -> None:
        if not self.configured():
            return
        self._request("POST", f"{API_BASE}/v2/oauth/revoke/", "disconnecting TikTok", data={
            "client_key": settings.tiktok_client_key,
            "client_secret": settings.tiktok_client_secret,
            "token": token,
        })

    def overview(self, access_token: str, cursor: str | None = None) -> dict:
        user = self._user(access_token)
        payload = {"max_count": 20}
        if cursor:
            if not cursor.isdigit() or len(cursor) > 20:
                raise PlatformError("TikTok returned an invalid page cursor. Refresh the workspace.", "invalid_cursor")
            payload["cursor"] = int(cursor)
        result = self._request(
            "POST", f"{API_BASE}/v2/video/list/", "reading your TikTok videos",
            retryable=True,
            headers={**self._authorized(access_token), "Content-Type": "application/json"},
            params={"fields": VIDEO_FIELDS}, json=payload,
        )
        data = self._payload(result, "reading your TikTok videos")
        videos = data.get("videos")
        if not isinstance(videos, list):
            videos = []
        return {
            "profile": {
                "name": user.get("display_name"),
                "avatar": user.get("avatar_url"),
                "url": user.get("profile_deep_link"),
                "open_id": user.get("open_id"),
            },
            "videos": [
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or item.get("video_description") or "TikTok video")[:150],
                    "description": str(item.get("video_description") or "")[:300],
                    "published_at": item.get("create_time"),
                    "thumbnail": item.get("cover_image_url"),
                    "link": item.get("share_url"),
                    "duration": item.get("duration"),
                    "views": item.get("view_count"),
                    "likes": item.get("like_count"),
                    "comments": item.get("comment_count"),
                    "shares": item.get("share_count"),
                }
                for item in videos if isinstance(item, dict) and item.get("id")
            ],
            "next_cursor": str(data["cursor"]) if data.get("has_more") and data.get("cursor") is not None else None,
        }
