"""LinkedIn through official OAuth 2.0 (self-serve OpenID Connect + Share on LinkedIn member posting only).
Company pages and organization analytics require LinkedIn Community Management API partner approval and are not built."""
from urllib.parse import urlencode

import httpx

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
UGC_POSTS_URL = "https://api.linkedin.com/v2/ugcPosts"
ASSETS_URL = "https://api.linkedin.com/v2/assets"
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

    def refresh(self, secret: str) -> TokenSet:
        data = self._request(
            "POST",
            TOKEN_URL,
            "Renewing your LinkedIn connection",
            data={
                "grant_type": "refresh_token",
                "refresh_token": secret,
                "client_id": settings.linkedin_client_id,
                "client_secret": settings.linkedin_client_secret,
            },
        )
        if "access_token" not in data:
            raise PlatformError("This LinkedIn connection expired. Please connect again.", "expired")
        return TokenSet(
            data["access_token"],
            data.get("refresh_token") or secret,
            data.get("expires_in"),
            data.get("scope", SCOPES),
        )

    def account_info(self, access_token: str) -> AccountInfo:
        data = self._request(
            "GET",
            USERINFO_URL,
            "Reading your LinkedIn profile",
            retryable=True,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        sub = data.get("sub")
        if not sub:
            raise PlatformError("LinkedIn did not return a member identifier.")
        display_name = data.get("name") or " ".join(p for p in (data.get("given_name"), data.get("family_name")) if p) or "LinkedIn member"
        return AccountInfo(str(sub), display_name)

    def overview(self, access_token: str, cursor: str | None = None) -> dict:
        data = self._request(
            "GET",
            USERINFO_URL,
            "Reading your LinkedIn profile",
            retryable=True,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return {
            "profile": {
                "name": data.get("name"),
                "sub": data.get("sub"),
            },
            "note": "Self-serve LinkedIn access supports member identity and personal posts (w_member_social). Analytics and company pages require partner approval.",
        }

    def _restli_headers(self, access_token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {access_token}",
            "X-Restli-Protocol-Version": "2.0.0",
            "Content-Type": "application/json",
        }

    def register_upload(self, access_token: str, person_urn: str, media_kind: str) -> tuple[str, str]:
        recipe = (
            "urn:li:digitalmediaRecipe:feedshare-video"
            if media_kind == "video"
            else "urn:li:digitalmediaRecipe:feedshare-image"
        )
        payload = {
            "registerUploadRequest": {
                "recipes": [recipe],
                "owner": person_urn,
                "serviceRelationships": [
                    {"relationshipType": "OWNER", "identifier": "urn:li:userGeneratedContent"}
                ],
            }
        }
        data = self._request(
            "POST",
            f"{ASSETS_URL}?action=registerUpload",
            "Registering LinkedIn media upload",
            headers=self._restli_headers(access_token),
            json=payload,
        )
        try:
            value = data["value"]
            upload_url = value["uploadMechanism"]["com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest"]["uploadUrl"]
            asset_urn = value["asset"]
        except (KeyError, TypeError) as exc:
            raise PlatformError("LinkedIn did not return a valid media upload URL.") from exc
        return upload_url, asset_urn

    def upload_media_binary(self, upload_url: str, access_token: str, data: bytes, mime_type: str) -> None:
        try:
            resp = self.http.put(
                upload_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": mime_type or "application/octet-stream",
                },
                content=data,
            )
        except httpx.HTTPError as exc:
            raise PlatformError("Uploading media to LinkedIn failed: the platform could not be reached.") from exc
        if resp.status_code >= 400:
            raise PlatformError("LinkedIn rejected the uploaded media file.")

    def publish_post(
        self,
        access_token: str,
        *,
        person_sub: str | None = None,
        text: str,
        article_url: str = "",
        article_title: str = "",
        media_bytes: bytes | None = None,
        media_kind: str | None = None,
        media_mime: str = "application/octet-stream",
        media_title: str = "",
    ) -> str:
        sub = (person_sub or "").strip()
        if not sub:
            sub = self.account_info(access_token).account_id
        author = f"urn:li:person:{sub}"

        share_content: dict = {
            "shareCommentary": {"text": text.strip()},
            "shareMediaCategory": "NONE",
        }

        if media_bytes is not None and media_kind in ("image", "video"):
            upload_url, asset_urn = self.register_upload(access_token, author, media_kind)
            self.upload_media_binary(upload_url, access_token, media_bytes, media_mime)
            share_content["shareMediaCategory"] = "VIDEO" if media_kind == "video" else "IMAGE"
            share_content["media"] = [
                {
                    "status": "READY",
                    "media": asset_urn,
                    "title": {"text": (media_title or "CreatorOS post")[:200]},
                }
            ]
        elif article_url.strip():
            share_content["shareMediaCategory"] = "ARTICLE"
            share_content["media"] = [
                {
                    "status": "READY",
                    "originalUrl": article_url.strip(),
                    "title": {"text": (article_title or article_url.strip())[:200]},
                }
            ]

        payload = {
            "author": author,
            "lifecycleState": "PUBLISHED",
            "specificContent": {"com.linkedin.ugc.ShareContent": share_content},
            "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
        }

        try:
            resp = self.http.post(UGC_POSTS_URL, headers=self._restli_headers(access_token), json=payload)
        except httpx.HTTPError as exc:
            raise PlatformError(
                "The connection ended before CreatorOS could confirm whether LinkedIn received the post. Check your profile before retrying.",
                "result_unknown",
            ) from exc
        if resp.status_code >= 500:
            raise PlatformError(
                "LinkedIn could not confirm the publishing result. Check your profile before retrying.",
                "result_unknown",
            )

        if resp.status_code in (401, 403):
            raise PlatformError("LinkedIn rejected publishing permission. Reconnect LinkedIn with w_member_social.", "expired")
        body = self._json(resp, "Publishing to LinkedIn")
        post_id = resp.headers.get("x-restli-id") or resp.headers.get("X-RestLi-Id") or body.get("id") or ""
        return str(post_id)
