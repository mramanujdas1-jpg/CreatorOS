import base64
import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.integrations.base import PlatformError
from app.integrations.registry import ADAPTERS
from app.models.social import OAuthState, SocialConnection, SocialContent
from app.models.user import utcnow
from conftest import auth

FRONTEND = "http://localhost:5500/pages/social-accounts.html"


class FakeGoogle:
    """Stands in for Google so tests never touch the network. Records what our code sent."""
    def __init__(self):
        self.token_requests, self.revoked, self.channels_auth = [], [], []
        self.hidden_subs = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = dict(httpx.QueryParams(request.content.decode())) if request.method == "POST" else {}
        if path == "/token":
            self.token_requests.append(form)
            if form["grant_type"] == "authorization_code":
                return httpx.Response(200, json={"access_token": "AT-1", "refresh_token": "RT-1", "expires_in": 3600, "scope": "youtube.readonly"})
            return httpx.Response(200, json={"access_token": "AT-2", "expires_in": 3600})
        if path == "/revoke":
            self.revoked.append(form["token"])
            return httpx.Response(200, json={})
        if path == "/youtube/v3/channels":
            self.channels_auth.append(request.headers["authorization"])
            stats = {"viewCount": "1500", "videoCount": "12"}
            stats.update({"hiddenSubscriberCount": True} if self.hidden_subs else {"subscriberCount": "321"})
            return httpx.Response(200, json={"items": [{"id": "UC123", "snippet": {"title": "Test Channel"}, "statistics": stats,
                                                        "contentDetails": {"relatedPlaylists": {"uploads": "UU123"}}}]})
        if path == "/youtube/v3/playlistItems":
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": "v1"}}]})
        if path == "/youtube/v3/videos":
            return httpx.Response(200, json={"items": [{"id": "v1", "snippet": {"title": "First video", "publishedAt": "2026-11-01T10:00:00Z",
                                                                               "thumbnails": {"medium": {"url": "https://i.ytimg.com/x.jpg"}}},
                                                       "statistics": {"viewCount": "900", "likeCount": "40"}}]})
        return httpx.Response(404, json={})


@pytest.fixture
def google():
    fake = FakeGoogle()
    adapter = ADAPTERS["youtube"]
    original = adapter.http
    adapter.http = httpx.Client(transport=httpx.MockTransport(fake))
    yield fake
    adapter.http = original


def signed_in(client, mint, sub="user_1"):
    token = mint(sub=sub)
    client.post("/api/me/onboard", json={"name": sub, "role": "creator"}, headers=auth(token))
    return auth(token)


def begin(client, headers, platform="youtube"):
    r = client.post(f"/api/connections/{platform}/start", headers=headers)
    assert r.status_code == 200
    query = parse_qs(urlparse(r.json()["authorize_url"]).query)
    return r.json()["authorize_url"], query


def callback(client, state, code="CODE", platform="youtube"):
    return client.get(f"/api/connections/{platform}/callback", params={"code": code, "state": state}, follow_redirects=False)


def test_list_requires_login_and_hides_secrets(client, mint):
    assert client.get("/api/connections").status_code == 401
    items = client.get("/api/connections", headers=signed_in(client, mint)).json()
    assert [i["platform"] for i in items] == ["youtube", "instagram", "facebook", "linkedin", "tiktok"]
    assert all(i["configured"] and not i["connected"] for i in items)
    assert "token" not in str(items).lower()


def test_start_builds_a_safe_google_link(client, mint, session_factory):
    h = signed_in(client, mint)
    url, q = begin(client, h)
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert q["client_id"] == ["test-google-id"] and q["redirect_uri"] == ["http://localhost:8000/api/connections/youtube/callback"]
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"] and "secret" not in url
    with session_factory() as db:
        row = db.query(OAuthState).one()
    expected = base64.urlsafe_b64encode(hashlib.sha256(row.code_verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [expected] and q["state"] == [row.state]


def test_connect_success_stores_encrypted_tokens(client, mint, session_factory, google):
    h = signed_in(client, mint)
    _, q = begin(client, h)
    r = callback(client, q["state"][0])  # no login header: the user comes from the state
    assert r.status_code == 307 and r.headers["location"] == f"{FRONTEND}?connected=youtube"
    sent = google.token_requests[0]
    assert sent["code"] == "CODE" and sent["client_secret"] == "test-google-secret"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert challenge == q["code_challenge"][0]  # PKCE proof matches
    with session_factory() as db:
        row = db.query(SocialConnection).one()
        assert row.access_token_enc != "AT-1" and "AT-1" not in row.access_token_enc and "RT-1" not in row.refresh_token_enc
        assert db.query(OAuthState).count() == 0
    item = client.get("/api/connections", headers=h).json()[0]
    assert item["connected"] and item["account_name"] == "Test Channel" and "AT-1" not in str(item)


@pytest.mark.parametrize("case", ["replay", "unknown", "expired", "wrong_platform", "denied", "missing"])
def test_bad_callbacks_are_refused(client, mint, session_factory, google, case):
    h = signed_in(client, mint)
    _, q = begin(client, h)
    state = q["state"][0]
    if case == "replay":
        assert callback(client, state).headers["location"].endswith("connected=youtube")
        r = callback(client, state)
    elif case == "unknown":
        r = callback(client, "forged-state")
    elif case == "expired":
        with session_factory() as db:
            db.query(OAuthState).one().expires_at = utcnow() - timedelta(minutes=1)
            db.commit()
        r = callback(client, state)
    elif case == "wrong_platform":
        r = callback(client, state, platform="instagram")
    elif case == "denied":
        r = client.get("/api/connections/youtube/callback", params={"error": "access_denied", "state": state}, follow_redirects=False)
    else:
        r = client.get("/api/connections/youtube/callback", follow_redirects=False)
    assert r.status_code == 307 and "error=" in r.headers["location"] and "connected=" not in r.headers["location"]
    with session_factory() as db:
        count = db.query(SocialConnection).count()
    assert count == (1 if case == "replay" else 0)


def test_connections_are_private(client, mint, google):
    a, b = signed_in(client, mint, "user_a"), signed_in(client, mint, "user_b")
    _, q = begin(client, a)
    callback(client, q["state"][0])
    assert client.get("/api/connections", headers=b).json()[0]["connected"] is False
    assert client.get("/api/connections/youtube/overview", headers=b).status_code == 404
    assert client.get("/api/connections/youtube/overview", headers=a).status_code == 200


def test_overview_marks_hidden_numbers_as_unavailable(client, mint, google):
    h = signed_in(client, mint)
    google.hidden_subs = True
    callback(client, begin(client, h)[1]["state"][0])
    data = client.get("/api/connections/youtube/overview", headers=h).json()
    assert data["channel"] == {"title": "Test Channel", "subscribers": None, "views": 1500, "videos": 12}
    assert data["videos"][0]["views"] == 900 and data["videos"][0]["comments"] is None  # missing stays None, never guessed
    assert google.channels_auth[-1] == "Bearer AT-1"


def test_expired_token_is_renewed_and_stored_encrypted(client, mint, session_factory, google):
    h = signed_in(client, mint)
    callback(client, begin(client, h)[1]["state"][0])
    with session_factory() as db:
        db.query(SocialConnection).one().expires_at = utcnow() - timedelta(minutes=5)
        db.commit()
    assert client.get("/api/connections/youtube/overview", headers=h).status_code == 200
    assert google.token_requests[-1]["grant_type"] == "refresh_token" and google.token_requests[-1]["refresh_token"] == "RT-1"
    assert google.channels_auth[-1] == "Bearer AT-2"
    with session_factory() as db:
        assert "AT-2" not in db.query(SocialConnection).one().access_token_enc


def test_disconnect_revokes_and_deletes(client, mint, session_factory, google):
    h = signed_in(client, mint)
    callback(client, begin(client, h)[1]["state"][0])
    assert client.delete("/api/connections/youtube", headers=h).status_code == 204
    assert google.revoked == ["RT-1"]
    with session_factory() as db:
        assert db.query(SocialConnection).count() == 0
    assert client.delete("/api/connections/youtube", headers=h).status_code == 204  # safe to repeat


def test_unknown_platform_and_missing_setup(client, mint, monkeypatch):
    h = signed_in(client, mint)
    assert client.post("/api/connections/myspace/start", headers=h).status_code == 404
    monkeypatch.setattr(ADAPTERS["instagram"], "configured", lambda: False)
    assert client.post("/api/connections/instagram/start", headers=h).status_code == 503
    from app.security import encryption
    monkeypatch.setattr(encryption, "_configured_key", lambda: "")
    assert client.post("/api/connections/youtube/start", headers=h).status_code == 503


def test_instagram_flow_matches_metas_documentation():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/oauth/access_token"):
            if request.url.params.get("grant_type") == "fb_exchange_token":
                return httpx.Response(200, json={"access_token": "LONG", "token_type": "bearer", "expires_in": 5184000})
            return httpx.Response(200, json={"access_token": "SHORT", "token_type": "bearer"})
        if request.url.path.endswith("/me/accounts"):
            return httpx.Response(200, json={"data": [{"id": "page1", "name": "My Page", "instagram_business_account": {"id": "17841", "username": "creator"}}]})
        return httpx.Response(200, json={"success": True})

    adapter = ADAPTERS["instagram"]
    original, adapter.http = adapter.http, httpx.Client(transport=httpx.MockTransport(handler))
    try:
        url = adapter.authorize_url("S", "https://creatoros-7wyv.onrender.com/api/connections/instagram/callback", "x")
        qs = parse_qs(urlparse(url).query)
        assert url.startswith("https://www.facebook.com/v26.0/dialog/oauth?")
        assert qs["client_id"] == ["test-ig-id"]
        assert qs["config_id"] == ["test-ig-config-id"]
        assert qs["response_type"] == ["code"]
        assert qs["override_default_response_type"] == ["true"]
        assert qs["state"] == ["S"]
        assert qs["redirect_uri"] == ["https://creatoros-7wyv.onrender.com/api/connections/instagram/callback"]

        tokens = adapter.exchange_code("ABC123#_", "https://creatoros-7wyv.onrender.com/api/connections/instagram/callback", "v")
        assert tokens.access_token == "LONG" and tokens.expires_in == 5184000
        assert seen[0].url.params["code"] == "ABC123"
        assert seen[1].url.params["grant_type"] == "fb_exchange_token"
        assert seen[1].url.params["fb_exchange_token"] == "SHORT"

        info = adapter.account_info("LONG")
        assert (info.account_id, info.display_name) == ("17841", "@creator")
        adapter.revoke("LONG")
        assert seen[-1].method == "DELETE" and seen[-1].url.path.endswith("/me/permissions")
    finally:
        adapter.http = original


def test_facebook_flow_and_revoke():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": "LONG" if request.url.params.get("grant_type") else "SHORT", "expires_in": 5000000})
        if request.url.path.endswith("/me"):
            return httpx.Response(200, json={"id": "55", "name": "Asha"})
        return httpx.Response(200, json={"success": True})
    adapter = ADAPTERS["facebook"]
    original, adapter.http = adapter.http, httpx.Client(transport=httpx.MockTransport(handler))
    try:
        assert "facebook.com/v26.0/dialog/oauth" in adapter.authorize_url("S", "http://x", "c")
        assert adapter.exchange_code("C", "http://x", "v").access_token == "LONG"
        assert seen[1].url.params["fb_exchange_token"] == "SHORT"
        assert adapter.account_info("LONG").display_name == "Asha"
        adapter.revoke("LONG")
        assert seen[-1].method == "DELETE" and seen[-1].url.path.endswith("/me/permissions")
    finally:
        adapter.http = original


def test_tiktok_oauth_profile_videos_pagination_refresh_and_revoke(client, mint, session_factory, monkeypatch):
    from urllib.parse import parse_qs
    from app.services import connection_service

    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/v2/oauth/token/":
            form = parse_qs(request.content.decode())
            assert "client_secret" in form and "client_secret" not in request.url.query.decode()
            if form.get("grant_type") == ["refresh_token"]:
                return httpx.Response(200, json={"access_token": "TT-AT-2", "refresh_token": "TT-RT-2",
                                                  "expires_in": 7200, "refresh_expires_in": 15552000,
                                                  "open_id": "tt-user", "scope": "user.info.basic,video.list"})
            assert form.get("grant_type") == ["authorization_code"]
            return httpx.Response(200, json={"access_token": "TT-AT-1", "refresh_token": "TT-RT-1",
                                              "expires_in": 7200, "refresh_expires_in": 15552000,
                                              "open_id": "tt-user", "scope": "user.info.basic,video.list"})
        if request.url.path == "/v2/user/info/":
            assert request.headers["authorization"] in ("Bearer TT-AT-1", "Bearer TT-AT-2")
            return httpx.Response(200, json={"data": {"user": {"open_id": "tt-user", "display_name": "Asha",
                                                                   "profile_deep_link": "https://www.tiktok.com/@asha"}},
                                              "error": {"code": "ok", "message": ""}})
        if request.url.path == "/v2/video/list/":
            assert "view_count" in request.url.params["fields"]
            cursor = request.read().decode()
            if '"cursor":1234' in cursor:
                return httpx.Response(200, json={"data": {"videos": [{"id": "v2", "title": "Second", "view_count": 5}],
                                                  "cursor": 4321, "has_more": False}, "error": {"code": "ok"}})
            return httpx.Response(200, json={"data": {"videos": [{"id": "v1", "title": "First", "create_time": 1793520000,
                                                                       "view_count": 12, "like_count": 2}],
                                              "cursor": 1234, "has_more": True}, "error": {"code": "ok"}})
        if request.url.path == "/v2/oauth/revoke/":
            assert "token=TT-AT-2" in request.content.decode() and "TT-RT-2" not in request.content.decode()
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})

    adapter = ADAPTERS["tiktok"]
    original, adapter.http = adapter.http, httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(connection_service, "redirect_uri", lambda _platform: "https://api.test.example/api/connections/tiktok/callback")
    try:
        headers = signed_in(client, mint, "tiktok_user")
        url, query = begin(client, headers, platform="tiktok")
        assert url.startswith("https://www.tiktok.com/v2/auth/authorize/")
        assert query["scope"] == ["user.info.basic,video.list"]
        assert query["state"]
        response = callback(client, query["state"][0], platform="tiktok")
        assert response.status_code == 307 and response.headers["location"] == f"{FRONTEND}?connected=tiktok"
        with session_factory() as db:
            connection = db.query(SocialConnection).filter_by(platform="tiktok").one()
            assert connection.account_id == "tt-user"
            assert connection.refresh_expires_at is not None
            assert "TT-AT-1" not in connection.access_token_enc and "TT-RT-1" not in connection.refresh_token_enc

        first = client.get("/api/connections/tiktok/overview", headers=headers)
        assert first.status_code == 200
        assert first.json()["videos"][0]["views"] == 12
        assert first.json()["next_cursor"] == "1234"
        second = client.get("/api/connections/tiktok/overview?cursor=1234", headers=headers)
        assert second.status_code == 200 and second.json()["videos"][0]["id"] == "v2"
        cached = client.get("/api/connections/tiktok/content", headers=headers)
        assert cached.status_code == 200 and len(cached.json()["items"]) == 2
        cached_by_id = {item["id"]: item for item in cached.json()["items"]}
        assert cached_by_id["v2"]["metrics"] == {"views": 5}
        assert client.get("/api/connections/tiktok/content", headers=signed_in(client, mint, "tiktok_other")).status_code == 404

        with session_factory() as db:
            connection = db.query(SocialConnection).filter_by(platform="tiktok").one()
            connection.expires_at = utcnow() - timedelta(minutes=5)
            db.commit()
        refreshed = client.get("/api/connections/tiktok/overview", headers=headers)
        assert refreshed.status_code == 200
        assert any(r.url.path == "/v2/oauth/token/" and "grant_type=refresh_token" in r.content.decode() for r in calls)
        with session_factory() as db:
            connection = db.query(SocialConnection).filter_by(platform="tiktok").one()
            assert "TT-RT-2" not in connection.refresh_token_enc
            assert connection.refresh_expires_at is not None
        assert client.delete("/api/connections/tiktok", headers=headers).status_code == 204
        with session_factory() as db:
            assert db.query(SocialConnection).filter_by(platform="tiktok").count() == 0
            assert db.query(SocialContent).filter_by(platform="tiktok").count() == 0
    finally:
        adapter.http = original


def test_tiktok_requires_https_callback_and_scoped_limited_get_retries(client, mint, session_factory, monkeypatch):
    from app.services import connection_service
    adapter = ADAPTERS["tiktok"]
    monkeypatch.setattr(connection_service, "redirect_uri", lambda _platform: "http://localhost/callback")
    headers = signed_in(client, mint, "tiktok_https")
    denied = client.post("/api/connections/tiktok/start", headers=headers)
    assert denied.status_code == 503 and "HTTPS" in denied.json()["detail"]
    with session_factory() as db:
        assert db.query(OAuthState).filter_by(platform="tiktok").count() == 0

    calls = {"count": 0}
    original_http, original_sleep = adapter.http, adapter._sleep
    def handler(_request):
        calls["count"] += 1
        if calls["count"] < 3:
            return httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}})
        return httpx.Response(200, json={"data": {"user": {"open_id": "tt"}}, "error": {"code": "ok"}})
    adapter.http = httpx.Client(transport=httpx.MockTransport(handler))
    adapter._sleep = lambda _seconds: None
    try:
        assert adapter._request("GET", "https://open.tiktokapis.com/test", "test read", retryable=True)["data"]["user"]["open_id"] == "tt"
        assert calls["count"] == 3
    finally:
        adapter.http = original_http
        adapter._sleep = original_sleep


def test_platform_errors_do_not_leak_secrets():
    adapter = ADAPTERS["youtube"]
    original = adapter.http
    adapter.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "invalid_grant", "client_secret": "leak"})))
    try:
        with pytest.raises(PlatformError) as error:
            adapter.exchange_code("c", "http://x", "v")
        assert "leak" not in str(error.value) and "test-google-secret" not in str(error.value)
    finally:
        adapter.http = original


def test_linkedin_flow_and_overview(client, mint):
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/oauth/v2/accessToken":
            return httpx.Response(200, json={"access_token": "LI-AT-1", "expires_in": 5184000, "scope": "openid profile w_member_social"})
        if request.url.path == "/v2/userinfo":
            return httpx.Response(200, json={"sub": "li_123", "name": "Asha Verma"})
        return httpx.Response(404, json={})

    adapter = ADAPTERS["linkedin"]
    original, adapter.http = adapter.http, httpx.Client(transport=httpx.MockTransport(handler))
    try:
        h = signed_in(client, mint, "li_user")
        url, q = begin(client, h, platform="linkedin")
        assert url.startswith("https://www.linkedin.com/oauth/v2/authorization?")
        assert q["client_id"] == ["test-li-id"]
        assert q["redirect_uri"] == ["http://localhost:8000/api/connections/linkedin/callback"]
        assert q["scope"] == ["openid profile w_member_social"]

        cb = callback(client, q["state"][0], code="LI-CODE", platform="linkedin")
        assert cb.status_code == 307 and cb.headers["location"] == f"{FRONTEND}?connected=linkedin"

        overview = client.get("/api/connections/linkedin/overview", headers=h)
        assert overview.status_code == 200
        assert overview.json()["profile"]["name"] == "Asha Verma"
        assert "LI-AT-1" not in overview.text
        assert seen[0].method == "POST" and b"client_secret=test-li-secret" in seen[0].content
    finally:
        adapter.http = original


def test_linkedin_expired_token_without_refresh_raises_expired(client, mint, session_factory):
    def handler(request):
        if request.url.path == "/oauth/v2/accessToken":
            return httpx.Response(200, json={"access_token": "LI-OLD", "expires_in": 60})
        if request.url.path == "/v2/userinfo":
            return httpx.Response(200, json={"sub": "li_exp", "name": "Expired Member"})
        return httpx.Response(404, json={})

    adapter = ADAPTERS["linkedin"]
    original, adapter.http = adapter.http, httpx.Client(transport=httpx.MockTransport(handler))
    try:
        h = signed_in(client, mint, "li_exp_user")
        _, q = begin(client, h, platform="linkedin")
        callback(client, q["state"][0], code="LI-CODE", platform="linkedin")
        with session_factory() as db:
            conn = db.query(SocialConnection).filter_by(platform="linkedin").one()
            assert conn.refresh_token_enc is None
            conn.expires_at = utcnow() - timedelta(minutes=5)
            db.commit()
        res = client.get("/api/connections/linkedin/overview", headers=h)
        assert res.status_code == 401
        assert "expired" in res.json()["detail"].lower()
    finally:
        adapter.http = original


def test_oauth_start_independent_of_mongodb_and_cleans_quoted_env(client, mint, session_factory, monkeypatch):
    from cryptography.fernet import Fernet
    from app import mongo
    from app.config import load_settings
    from app.security import encryption as enc_mod

    raw_key = Fernet.generate_key().decode()
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", f'  "{raw_key}"  ')
    monkeypatch.setenv("GOOGLE_CLIENT_ID", " 'gid-1' ")
    cleaned = load_settings()
    assert cleaned.token_encryption_key == raw_key
    assert cleaned.google_client_id == "gid-1"

    # Simulate MongoDB failing during OAuthState commit: OAuth /start must still succeed
    monkeypatch.setattr(
        mongo.app_config,
        "settings",
        type(mongo.app_config.settings)(**{**mongo.app_config.settings.__dict__, "mongodb_url": "mongodb+srv://broken"}),
    )
    monkeypatch.setattr(mongo, "get_mongo_db", lambda: (_ for _ in ()).throw(RuntimeError("Atlas unreachable")))
    mongo.attach_mongo_sync(session_factory)

    h = signed_in(client, mint, "mongo_down_oauth")
    for plat in ("youtube", "instagram", "facebook"):
        res = client.post(f"/api/connections/{plat}/start", headers=h)
        assert res.status_code == 200
        assert "authorize_url" in res.json()

    # Missing TOKEN_ENCRYPTION_KEY returns 503 with safe message
    monkeypatch.setattr(enc_mod, "settings", type(enc_mod.settings)(**{**enc_mod.settings.__dict__, "token_encryption_key": ""}))
    r503 = client.post("/api/connections/youtube/start", headers=h)
    assert r503.status_code == 503
    assert "encryption" in r503.json()["detail"].lower()
