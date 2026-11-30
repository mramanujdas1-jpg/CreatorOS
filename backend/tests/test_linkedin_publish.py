import json
from datetime import datetime, timedelta, timezone

import httpx

from app.integrations.linkedin import SCOPES
from app.integrations.registry import ADAPTERS
from app.models.automation import ContentDraft
from app.models.social import SocialConnection
from app.models.user import User, utcnow
from app.routers import media as media_router
from app.security import encryption
from app.services import reminder_service
from conftest import auth

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24


def _onboard(client, mint, sub="li_pub_user"):
    token = mint(sub=sub)
    assert client.post("/api/me/onboard", json={"name": sub, "role": "creator"}, headers=auth(token)).status_code == 201
    return auth(token), sub


def _connect_linkedin(session_factory, clerk_user_id: str, *, scopes=SCOPES, expired=False, refresh_token=None):
    with session_factory() as db:
        user = db.query(User).filter_by(clerk_user_id=clerk_user_id).one()
        conn = SocialConnection(
            user_id=user.id,
            platform="linkedin",
            account_id="sub_abc123",
            display_name="LinkedIn Creator",
            access_token_enc=encryption.encrypt("li-token-1"),
            refresh_token_enc=encryption.encrypt(refresh_token) if refresh_token else None,
            expires_at=utcnow() - timedelta(minutes=5) if expired else utcnow() + timedelta(days=30),
            scopes=scopes,
        )
        db.add(conn)
        db.commit()
        return user.id


def test_linkedin_approval_gate_text_article_and_headers(client, mint, session_factory, monkeypatch):
    assert "w_member_social" in SCOPES
    headers, sub = _onboard(client, mint, "li_text_user")
    _connect_linkedin(session_factory, sub)

    monkeypatch.setattr(
        "app.integrations.linkedin.settings",
        type(ADAPTERS["linkedin"]) and __import__("app.config", fromlist=["settings"]).settings.__class__(
            **{
                **__import__("app.config", fromlist=["settings"]).settings.__dict__,
                "linkedin_client_id": "li-id",
                "linkedin_client_secret": "li-sec",
            }
        ),
    )

    seen_posts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/ugcPosts":
            assert request.headers.get("x-restli-protocol-version") == "2.0.0"
            body = json.loads(request.content.decode())
            seen_posts.append(body)
            return httpx.Response(201, headers={"x-restli-id": f"urn:li:share:{len(seen_posts)}"}, json={"id": f"urn:li:share:{len(seen_posts)}"})
        return httpx.Response(404)

    monkeypatch.setattr(ADAPTERS["linkedin"], "http", httpx.Client(transport=httpx.MockTransport(handler)))

    # Pending draft CANNOT be published or scheduled
    d1 = client.post(
        "/api/drafts",
        json={"title": "Launch Post", "caption": "Hello LinkedIn!", "hashtags": "#creator", "platform": "linkedin", "article_url": "https://example.com/post"},
        headers=headers,
    ).json()
    assert client.post(f"/api/drafts/{d1['id']}/publish", headers=headers).status_code == 409
    assert client.post(f"/api/drafts/{d1['id']}/schedule", json={"scheduled_for": "2026-12-01T10:00:00Z"}, headers=headers).status_code == 409
    assert seen_posts == []

    # Approve and publish article/link post
    assert client.post(f"/api/drafts/{d1['id']}/decision", json={"decision": "approve"}, headers=headers).status_code == 200
    pub = client.post(f"/api/drafts/{d1['id']}/publish", headers=headers)
    assert pub.status_code == 200
    out = pub.json()
    assert out["publish_status"] == "published"
    assert out["external_post_id"] == "urn:li:share:1"
    assert seen_posts[0]["author"] == "urn:li:person:sub_abc123"
    assert seen_posts[0]["specificContent"]["com.linkedin.ugc.ShareContent"]["shareMediaCategory"] == "ARTICLE"


def test_linkedin_image_and_video_register_upload_and_publish(client, mint, session_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    headers, sub = _onboard(client, mint, "li_media_user")
    _connect_linkedin(session_factory, sub)

    cfg = __import__("app.config", fromlist=["settings"]).settings
    monkeypatch.setattr("app.integrations.linkedin.settings", cfg.__class__(**{**cfg.__dict__, "linkedin_client_id": "li-id", "linkedin_client_secret": "li-sec"}))

    img = client.post("/api/media", files={"file": ("photo.png", PNG_BYTES, "image/png")}, headers=headers).json()
    vid = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=headers).json()

    recipes, uploads, categories = [], [], []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/assets":
            assert request.headers.get("x-restli-protocol-version") == "2.0.0"
            body = json.loads(request.content.decode())
            recipe = body["registerUploadRequest"]["recipes"][0]
            recipes.append(recipe)
            return httpx.Response(
                200,
                json={
                    "value": {
                        "asset": f"urn:li:digitalmediaAsset:{len(recipes)}",
                        "uploadMechanism": {
                            "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {
                                "uploadUrl": f"https://api.linkedin.com/mediaUpload/{len(recipes)}"
                            }
                        },
                    }
                },
            )
        if request.url.path.startswith("/mediaUpload/"):
            uploads.append((request.method, len(request.content)))
            return httpx.Response(201)
        if request.url.path == "/v2/ugcPosts":
            assert request.headers.get("x-restli-protocol-version") == "2.0.0"
            body = json.loads(request.content.decode())
            categories.append(body["specificContent"]["com.linkedin.ugc.ShareContent"]["shareMediaCategory"])
            return httpx.Response(201, headers={"x-restli-id": f"urn:li:ugcPost:{len(categories)}"}, json={})
        return httpx.Response(404)

    monkeypatch.setattr(ADAPTERS["linkedin"], "http", httpx.Client(transport=httpx.MockTransport(handler)))

    for m_id, title in ((img["id"], "Photo Post"), (vid["id"], "Video Post")):
        d = client.post("/api/drafts", json={"title": title, "caption": title, "platform": "linkedin", "media_file_id": m_id}, headers=headers).json()
        assert client.post(f"/api/drafts/{d['id']}/decision", json={"decision": "approve"}, headers=headers).status_code == 200
        res = client.post(f"/api/drafts/{d['id']}/publish", headers=headers)
        assert res.status_code == 200 and res.json()["publish_status"] == "published"

    assert recipes == ["urn:li:digitalmediaRecipe:feedshare-image", "urn:li:digitalmediaRecipe:feedshare-video"]
    assert categories == ["IMAGE", "VIDEO"]
    assert uploads == [("PUT", len(PNG_BYTES)), ("PUT", len(MP4_BYTES))]


def test_linkedin_token_error_and_scheduled_publish(client, mint, session_factory, monkeypatch):
    headers, sub = _onboard(client, mint, "li_sched_user")
    _connect_linkedin(session_factory, sub, scopes="openid profile")  # missing w_member_social

    cfg = __import__("app.config", fromlist=["settings"]).settings
    monkeypatch.setattr("app.integrations.linkedin.settings", cfg.__class__(**{**cfg.__dict__, "linkedin_client_id": "li-id", "linkedin_client_secret": "li-sec"}))

    d = client.post("/api/drafts", json={"title": "No Scope", "caption": "Fail test", "platform": "linkedin"}, headers=headers).json()
    assert client.post(f"/api/drafts/{d['id']}/decision", json={"decision": "approve"}, headers=headers).status_code == 200
    fail_res = client.post(f"/api/drafts/{d['id']}/publish", headers=headers)
    assert fail_res.status_code == 400

    # Fix scope and schedule a due post
    with session_factory() as db:
        conn = db.query(SocialConnection).filter_by(platform="linkedin").one()
        conn.scopes = SCOPES
        draft_row = db.get(ContentDraft, d["id"])
        draft_row.publish_status = "scheduled"
        draft_row.publish_error = ""
        draft_row.scheduled_for = utcnow() - timedelta(minutes=1)
        db.commit()

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/ugcPosts":
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:sched1"}, json={})
        return httpx.Response(404)

    monkeypatch.setattr(ADAPTERS["linkedin"], "http", httpx.Client(transport=httpx.MockTransport(ok_handler)))
    with session_factory() as db:
        reminder_service.run_due_reminders(db, datetime.now(timezone.utc).replace(tzinfo=None), async_prepare=False, db_factory=session_factory)
        updated = db.get(ContentDraft, d["id"])
        assert updated.publish_status == "published"
        assert updated.external_post_id == "urn:li:share:sched1"
