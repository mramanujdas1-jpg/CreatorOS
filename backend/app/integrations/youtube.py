"""YouTube through Google's official OAuth 2.0 and the YouTube Data API. Uses PKCE and offline access (a refresh token)."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

SCOPES = "https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly"


def _num(value):
    """The API sends counts as text, and leaves them out when hidden. Missing stays None so the page says 'Not available'."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class YouTubeAdapter(PlatformAdapter):
    name = "youtube"
    label = "YouTube"

    def configured(self) -> bool:
        return bool(settings.google_client_id and settings.google_client_secret)

    def authorize_url(self, state, redirect_uri, code_challenge):
        query = urlencode({"client_id": settings.google_client_id, "redirect_uri": redirect_uri, "response_type": "code",
                           "scope": SCOPES, "state": state, "access_type": "offline", "prompt": "consent",
                           "include_granted_scopes": "true", "code_challenge": code_challenge, "code_challenge_method": "S256"})
        return f"{settings.google_auth_url}?{query}"

    def _tokens(self, data: dict) -> TokenSet:
        if "access_token" not in data:
            raise PlatformError("Google did not return an access token.")
        return TokenSet(data["access_token"], data.get("refresh_token"), data.get("expires_in"), data.get("scope", ""))

    def exchange_code(self, code, redirect_uri, code_verifier):
        data = self._request("POST", settings.google_token_url, "Connecting to Google",
                             data={"code": code, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
                                   "redirect_uri": redirect_uri, "grant_type": "authorization_code", "code_verifier": code_verifier})
        return self._tokens(data)

    def refresh(self, secret):
        data = self._request("POST", settings.google_token_url, "Renewing the Google connection",
                             data={"client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
                                   "refresh_token": secret, "grant_type": "refresh_token"})
        return self._tokens(data)

    def _auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def account_info(self, access_token):
        data = self._request("GET", f"{settings.google_api_base}/youtube/v3/channels", "Reading your channel",
                             retryable=True, params={"part": "snippet", "mine": "true"}, headers=self._auth(access_token))
        items = data.get("items") or []
        if not items:
            raise PlatformError("This Google account has no YouTube channel.", "no_channel")
        return AccountInfo(items[0]["id"], items[0]["snippet"]["title"])

    def revoke(self, token):
        self.http.post(settings.google_revoke_url, data={"token": token})

    def overview(self, access_token, cursor=None):
        if cursor and len(cursor) > 256:
            raise PlatformError("YouTube returned an invalid page cursor. Refresh the workspace.", "invalid_cursor")
        base, headers = f"{settings.google_api_base}/youtube/v3", self._auth(access_token)
        data = self._request("GET", f"{base}/channels", "Reading your channel", headers=headers,
                             params={"part": "snippet,statistics,contentDetails", "mine": "true"}, retryable=True)
        items = data.get("items") or []
        if not items:
            raise PlatformError("This Google account has no YouTube channel.", "no_channel")
        channel, stats = items[0], items[0].get("statistics", {})
        result = {"channel": {"title": channel["snippet"]["title"],
                              "subscribers": None if stats.get("hiddenSubscriberCount") else _num(stats.get("subscriberCount")),
                              "views": _num(stats.get("viewCount")), "videos": _num(stats.get("videoCount"))},
                  "videos": []}
        uploads = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if uploads:
            playlist_params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 10}
            if cursor:
                playlist_params["pageToken"] = cursor
            playlist = self._request("GET", f"{base}/playlistItems", "Reading your videos", headers=headers,
                                     params=playlist_params, retryable=True)
            ids = [item["contentDetails"]["videoId"] for item in playlist.get("items", [])]
            if ids:
                details = self._request("GET", f"{base}/videos", "Reading video details", headers=headers,
                                        params={"part": "snippet,statistics", "id": ",".join(ids)}, retryable=True)
                for video in details.get("items", []):
                    s, snippet = video.get("statistics", {}), video["snippet"]
                    result["videos"].append({"id": video["id"], "title": snippet["title"], "published_at": snippet.get("publishedAt"),
                                             "views": _num(s.get("viewCount")), "likes": _num(s.get("likeCount")), "comments": _num(s.get("commentCount")),
                                             "thumbnail": (snippet.get("thumbnails", {}).get("medium") or {}).get("url")})
            result["next_cursor"] = playlist.get("nextPageToken")
        else:
            result["next_cursor"] = None
        return result
