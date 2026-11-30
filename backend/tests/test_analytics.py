import json
from datetime import timedelta
from urllib.parse import parse_qs

import httpx

from app.integrations.registry import ADAPTERS
from app.models.social import SocialConnection
from app.models.user import User, utcnow
from app.security import encryption
from app.services import gemini_service
from conftest import auth


def _onboard(client, mint, sub="analytics_user"):
    token = mint(sub=sub)
    assert client.post("/api/me/onboard", json={"name": sub, "role": "creator"}, headers=auth(token)).status_code == 201
    return auth(token), sub


def _connect_youtube(session_factory, clerk_user_id: str):
    with session_factory() as db_session:
        user = db_session.query(User).filter_by(clerk_user_id=clerk_user_id).one()
        conn = SocialConnection(
            user_id=user.id,
            platform="youtube",
            account_id="UC123",
            display_name="Test Channel",
            access_token_enc=encryption.encrypt("yt-access-token"),
            refresh_token_enc=encryption.encrypt("yt-refresh-token"),
            expires_at=utcnow() + timedelta(hours=1),
            scopes="https://www.googleapis.com/auth/youtube.readonly",
        )
        db_session.add(conn)
        db_session.commit()


def _configure_youtube(monkeypatch, transport):
    adapter = ADAPTERS["youtube"]
    monkeypatch.setattr(adapter, "http", httpx.Client(base_url="https://fake.google", transport=transport))
    monkeypatch.setattr(
        "app.integrations.youtube.settings",
        type(gemini_service.settings)(
            **{
                **gemini_service.settings.__dict__,
                "google_client_id": "gid",
                "google_client_secret": "gsec",
                "google_api_base": "https://fake.google",
                "token_encryption_key": encryption._fernet() and gemini_service.settings.token_encryption_key,
            }
        ),
    )


def test_analytics_overview_disconnected_and_connected_with_missing_counts(client, mint, session_factory, monkeypatch):
    headers, sub = _onboard(client, mint, "yt_metrics_user")
    res = client.get("/api/analytics/overview", headers=headers)
    assert res.status_code == 200
    assert res.json() == {"connected": False, "channel": None, "videos": [], "trend_region": None}

    def yt_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/youtube/v3/channels":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "UC123",
                            "snippet": {"title": "Studio Alpha"},
                            "statistics": {"hiddenSubscriberCount": True, "viewCount": "4200", "videoCount": "3"},
                            "contentDetails": {"relatedPlaylists": {"uploads": "UU123"}},
                        }
                    ]
                },
            )
        if request.url.path == "/youtube/v3/playlistItems":
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": "vid1"}}]})
        if request.url.path == "/youtube/v3/videos":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "vid1",
                            "snippet": {
                                "title": "Studio Tour",
                                "description": "Behind the scenes",
                                "tags": ["studio", "gear"],
                                "publishedAt": "2026-11-10T10:00:00Z",
                            },
                            "statistics": {"viewCount": "950"},  # likeCount & commentCount missing
                        }
                    ]
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(ADAPTERS["youtube"], "http", httpx.Client(base_url="https://fake.google", transport=httpx.MockTransport(yt_handler)))
    monkeypatch.setattr(
        "app.services.analytics_service.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_api_base": "https://fake.google"}),
    )
    monkeypatch.setattr(
        "app.integrations.youtube.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_client_id": "gid", "google_client_secret": "gsec"}),
    )
    _connect_youtube(session_factory, sub)

    res2 = client.get("/api/analytics/overview", headers=headers)
    assert res2.status_code == 200
    body = res2.json()
    assert body["connected"] is True
    assert body["channel"]["subscribers"] is None
    assert body["channel"]["views"] == 4200
    assert body["videos"][0]["likes"] is None
    assert body["videos"][0]["comments"] is None
    assert body["videos"][0]["views"] == 950


def test_content_analyzer_sends_video_metadata_and_returns_ai_label(client, mint, session_factory, monkeypatch):
    headers, sub = _onboard(client, mint, "analyzer_user")

    # Disconnected -> 400
    assert client.post("/api/analytics/content-analyzer", headers=headers).status_code == 400

    def yt_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/youtube/v3/channels":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "UC123",
                            "snippet": {"title": "Camera Craft"},
                            "statistics": {"viewCount": "1000", "videoCount": "2"},
                            "contentDetails": {"relatedPlaylists": {"uploads": "UU123"}},
                        }
                    ]
                },
            )
        if request.url.path == "/youtube/v3/playlistItems":
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": "v1"}}]})
        if request.url.path == "/youtube/v3/videos":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "v1",
                            "snippet": {"title": "Softbox Setup", "description": "Lighting guide", "tags": ["lighting"], "publishedAt": "2026-11-10T10:00:00Z"},
                            "statistics": {"viewCount": "800", "likeCount": "55", "commentCount": "9"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    seen_prompts = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        seen_prompts.append(json.loads(request.content.decode()))
        payload = {
            "niche": "Filmmaking and studio lighting tutorials",
            "top_performers": ["Softbox Setup (800 views)"],
            "patterns": ["Short practical lighting guides perform best"],
            "suggested_topics": ["Key light placement for small rooms"],
        }
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})

    monkeypatch.setattr(ADAPTERS["youtube"], "http", httpx.Client(base_url="https://fake.google", transport=httpx.MockTransport(yt_handler)))
    monkeypatch.setattr(
        "app.services.analytics_service.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_api_base": "https://fake.google"}),
    )
    monkeypatch.setattr(
        "app.integrations.youtube.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_client_id": "gid", "google_client_secret": "gsec"}),
    )
    monkeypatch.setattr(
        gemini_service,
        "settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "gemini_api_key": "fake-key"}),
    )
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(gemini_handler)))
    gemini_service.gemini.reset_rate_limits()
    _connect_youtube(session_factory, sub)

    res = client.post("/api/analytics/content-analyzer", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["niche"] == "Filmmaking and studio lighting tutorials"
    assert body["videos_analyzed"] == 1
    assert "AI interpretation" in body["ai_label"]
    assert "Softbox Setup" in seen_prompts[0]["contents"][0]["parts"][0]["text"]


def test_trends_requires_user_chosen_region_and_fetches_general_and_music(client, mint, session_factory, monkeypatch):
    headers, sub = _onboard(client, mint, "trends_user")

    # No default US region
    initial = client.get("/api/analytics/trends", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["region"] is None
    assert initial.json()["general"] == []
    assert "No official API is available" in initial.json()["other_platforms_note"]

    # Invalid region rejected
    assert client.patch("/api/analytics/region", json={"region_code": "USA"}, headers=headers).status_code == 422

    # Save user-chosen region IN
    saved = client.patch("/api/analytics/region", json={"region_code": "in"}, headers=headers)
    assert saved.status_code == 200
    assert saved.json()["region_code"] == "IN"

    seen_calls = []

    def yt_handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(request.url.query.decode()) if isinstance(request.url.query, bytes) else parse_qs(str(request.url.query))
        seen_calls.append((request.url.path, qs))
        if request.url.path == "/youtube/v3/videoCategories":
            return httpx.Response(200, json={"items": [{"id": "10", "snippet": {"title": "Music", "assignable": True}}]})
        if request.url.path == "/youtube/v3/videos":
            if qs.get("videoCategoryId") == ["10"]:
                return httpx.Response(
                    200,
                    json={"items": [{"id": "m1", "snippet": {"title": "Trending Song IN", "channelTitle": "MusicLabel"}, "statistics": {"viewCount": "500000"}}]},
                )
            return httpx.Response(
                200,
                json={"items": [{"id": "g1", "snippet": {"title": "General Hit IN", "channelTitle": "CreatorIN"}, "statistics": {"viewCount": "900000"}}]},
            )
        return httpx.Response(404)

    monkeypatch.setattr(ADAPTERS["youtube"], "http", httpx.Client(base_url="https://fake.google", transport=httpx.MockTransport(yt_handler)))
    monkeypatch.setattr(
        "app.services.analytics_service.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_api_base": "https://fake.google"}),
    )
    monkeypatch.setattr(
        "app.integrations.youtube.settings",
        type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "google_client_id": "gid", "google_client_secret": "gsec"}),
    )
    _connect_youtube(session_factory, sub)

    res = client.get("/api/analytics/trends", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["region"] == "IN"
    assert "not niche-specific" in body["chart_label"]
    assert body["general"][0]["title"] == "General Hit IN"
    assert body["music_supported"] is True
    assert body["music"][0]["title"] == "Trending Song IN"
