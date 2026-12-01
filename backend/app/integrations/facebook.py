"""Facebook through standard Facebook Login (OAuth 2.0). Written from Meta's documentation. NOT yet tested against a real Meta app.
Page-level data (posts, insights) needs more permissions and Meta App Review, so for now this reads the person's name and Pages."""
from urllib.parse import urlencode

from ..config import settings
from .base import AccountInfo, PlatformAdapter, PlatformError, TokenSet

SCOPES = "public_profile,pages_show_list"


class FacebookAdapter(PlatformAdapter):
    name = "facebook"
    label = "Facebook"

    def _graph(self) -> str:
        return f"https://graph.facebook.com/{settings.facebook_api_version}"

    def configured(self) -> bool:
        return bool(settings.facebook_app_id and settings.facebook_app_secret)

    def authorize_url(self, state, redirect_uri, code_challenge):
        return (f"https://www.facebook.com/{settings.facebook_api_version}/dialog/oauth?" +
                urlencode({"client_id": settings.facebook_app_id, "redirect_uri": redirect_uri, "state": state,
                           "scope": SCOPES, "response_type": "code"}))

    def exchange_code(self, code, redirect_uri, code_verifier):
        short = self._request("GET", f"{self._graph()}/oauth/access_token", "Connecting to Facebook",
                              params={"client_id": settings.facebook_app_id, "client_secret": settings.facebook_app_secret,
                                      "redirect_uri": redirect_uri, "code": code})
        if "access_token" not in short:
            raise PlatformError("Facebook did not return an access token.")
        long = self._request("GET", f"{self._graph()}/oauth/access_token", "Extending the Facebook connection",
                             params={"grant_type": "fb_exchange_token", "client_id": settings.facebook_app_id,
                                     "client_secret": settings.facebook_app_secret, "fb_exchange_token": short["access_token"]})
        return TokenSet(long.get("access_token", short["access_token"]), None, long.get("expires_in"), long.get("scope", ""))

    def account_info(self, access_token):
        data = self._request("GET", f"{self._graph()}/me", "Reading your Facebook account",
                             headers={"Authorization": f"Bearer {access_token}"}, params={"fields": "id,name"}, retryable=True)
        return AccountInfo(str(data["id"]), data.get("name", "Facebook account"))

    def revoke(self, token):
        self.http.delete(f"{self._graph()}/me/permissions", headers={"Authorization": f"Bearer {token}"})

    def overview(self, access_token, cursor=None):
        if cursor and len(cursor) > 256:
            raise PlatformError("Facebook returned an invalid page cursor. Refresh the workspace.", "invalid_cursor")
        me = self._request("GET", f"{self._graph()}/me", "Reading your Facebook account", retryable=True,
                           headers={"Authorization": f"Bearer {access_token}"}, params={"fields": "id,name"})
        pages = self._request("GET", f"{self._graph()}/me/accounts", "Reading your Pages",
                              retryable=True, headers={"Authorization": f"Bearer {access_token}"},
                              params={"fields": "id,name,category", "limit": 25, **({"after": cursor} if cursor else {})})
        return {"profile": {"name": me.get("name")},
                "pages": [{"id": p["id"], "name": p.get("name"), "category": p.get("category")} for p in pages.get("data", [])],
                "next_cursor": (pages.get("paging") or {}).get("cursors", {}).get("after")
                if (pages.get("paging") or {}).get("next") else None}
