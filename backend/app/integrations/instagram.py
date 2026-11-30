"""Instagram through 'Business Login for Instagram' (Meta's Instagram API with Instagram Login).
Written from Meta's documentation. NOT yet tested against a real Meta app. Works for professional (Business or Creator) accounts."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

AUTH_URL = "https://www.instagram.com/oauth/authorize"
TOKEN_URL = "https://api.instagram.com/oauth/access_token"
GRAPH = "https://graph.instagram.com"
SCOPES = "instagram_business_basic"


class InstagramAdapter(PlatformAdapter):
    name = "instagram"
    label = "Instagram"
    refresh_uses_access_token = True

    def configured(self) -> bool:
        return bool(settings.instagram_app_id and settings.instagram_app_secret)

    def authorize_url(self, state, redirect_uri, code_challenge):
        # Meta's documentation does not describe PKCE for this login, so only the state value is used.
        return AUTH_URL + "?" + urlencode({"client_id": settings.instagram_app_id, "redirect_uri": redirect_uri,
                                           "response_type": "code", "scope": SCOPES, "state": state})

    def exchange_code(self, code, redirect_uri, code_verifier):
        code = code.split("#")[0]  # Meta appends "#_" to the code
        short = self._request("POST", TOKEN_URL, "Connecting to Instagram",
                              data={"client_id": settings.instagram_app_id, "client_secret": settings.instagram_app_secret,
                                    "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code": code})
        entry = short["data"][0] if isinstance(short.get("data"), list) and short["data"] else short
        if "access_token" not in entry:
            raise PlatformError("Instagram did not return an access token.")
        long = self._request("GET", f"{GRAPH}/access_token", "Extending the Instagram connection",
                             params={"grant_type": "ig_exchange_token", "client_secret": settings.instagram_app_secret,
                                     "access_token": entry["access_token"]})
        return TokenSet(long["access_token"], None, long.get("expires_in"), str(entry.get("permissions", SCOPES)))

    def refresh(self, secret):
        data = self._request("GET", f"{GRAPH}/refresh_access_token", "Renewing the Instagram connection",
                             params={"grant_type": "ig_refresh_token", "access_token": secret})
        return TokenSet(data["access_token"], None, data.get("expires_in"))

    def account_info(self, access_token):
        data = self._request("GET", f"{GRAPH}/me", "Reading your Instagram account",
                             params={"fields": "user_id,username", "access_token": access_token})
        username = data.get("username", "")
        return AccountInfo(str(data.get("user_id") or data.get("id")), f"@{username}" if username else "Instagram account")

    def overview(self, access_token):
        profile = self._request("GET", f"{GRAPH}/me", "Reading your Instagram account",
                                params={"fields": "username,name,account_type,followers_count,follows_count,media_count", "access_token": access_token})
        media = self._request("GET", f"{GRAPH}/me/media", "Reading your posts",
                              params={"fields": "id,caption,media_type,permalink,timestamp,like_count,comments_count", "limit": 10, "access_token": access_token})
        return {"profile": {"username": profile.get("username"), "account_type": profile.get("account_type"),
                            "followers": profile.get("followers_count"), "following": profile.get("follows_count"), "posts": profile.get("media_count")},
                "media": [{"id": m["id"], "caption": m.get("caption"), "type": m.get("media_type"), "link": m.get("permalink"),
                           "published_at": m.get("timestamp"), "likes": m.get("like_count"), "comments": m.get("comments_count")}
                          for m in media.get("data", [])]}
