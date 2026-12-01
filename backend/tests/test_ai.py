import json

import httpx
import pytest

from app.routers import media as media_router
from app.services import gemini_service
from conftest import auth

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24


def _onboard(client, mint, sub="ai_user"):
    token = mint(sub=sub)
    assert client.post("/api/me/onboard", json={"name": sub, "role": "creator"}, headers=auth(token)).status_code == 201
    return auth(token)


def _set_key(monkeypatch, key: str):
    updated = type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "gemini_api_key": key})
    monkeypatch.setattr(gemini_service, "settings", updated)


def test_generate_draft_success_and_validation(client, mint, monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        payload = {
            "title": "3 Lighting Tips",
            "hooks": ["Stop using overhead lights", "One desk lamp trick", "Soft light in 30s"],
            "script": "Open with a side-by-side comparison...",
            "caption": "Better lighting beats an expensive camera.",
            "hashtags": ["filmmaking", "lighting", "creator"],
        }
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})

    _set_key(monkeypatch, "fake-key-for-test")
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(handler)))
    gemini_service.gemini.reset_rate_limits()

    h = _onboard(client, mint, "ai_writer")
    res = client.post(
        "/api/ai/generate",
        json={"topic": "Desk lighting for creators", "platform": "instagram", "tone": "educational"},
        headers=h,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["title"] == "3 Lighting Tips"
    assert body["draft_only"] is True
    assert len(body["hooks"]) == 3
    assert seen[0].headers["x-goog-api-key"] == "fake-key-for-test"
    assert "fake-key-for-test" not in str(seen[0].url)

    # Too-short topic rejected
    assert client.post("/api/ai/generate", json={"topic": "hi", "platform": "instagram"}, headers=h).status_code == 422


def test_generate_missing_key_returns_503(client, mint, monkeypatch):
    _set_key(monkeypatch, "")
    gemini_service.gemini.reset_rate_limits()
    h = _onboard(client, mint, "ai_nokey")
    res = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=h)
    assert res.status_code == 503


def test_generate_retries_on_429_and_reports_quota_error(client, mint, monkeypatch):
    calls = {"n": 0}

    def retry_then_ok(_request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"title":"OK","hooks":[],"script":"","caption":"Hi","hashtags":[]}'}]}}]})

    _set_key(monkeypatch, "fake-key")
    monkeypatch.setattr(gemini_service.gemini, "_sleep", lambda _s: None)
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(retry_then_ok)))
    gemini_service.gemini.reset_rate_limits()

    h = _onboard(client, mint, "ai_retry")
    ok = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=h)
    assert ok.status_code == 200 and calls["n"] == 2

    # Persistent 429 returns clean 429 without exposing key
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(429, json={}))))
    err = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=h)
    assert err.status_code == 429
    assert "quota" in err.json()["detail"].lower()
    assert "fake-key" not in err.text


@pytest.mark.parametrize(
    ("provider_error", "expected"),
    [
        ({"status": "INVALID_ARGUMENT", "message": "API key not valid. Please pass a valid API key."}, "GEMINI_API_KEY"),
        ({"status": "PERMISSION_DENIED", "message": "API disabled for project"}, "not enabled"),
    ],
)
def test_generate_maps_google_configuration_errors_safely(client, mint, monkeypatch, provider_error, expected):
    _set_key(monkeypatch, "private-test-key")
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(400, json={"error": provider_error})
    )))
    gemini_service.gemini.reset_rate_limits()
    headers = _onboard(client, mint, "ai_provider_error")
    response = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=headers)
    assert response.status_code == 503
    assert expected.lower() in response.json()["detail"].lower()
    assert "private-test-key" not in response.text


def test_generate_rejects_malformed_gemini_json(client, mint, monkeypatch):
    _set_key(monkeypatch, "fake-key")
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}}]})
    )))
    gemini_service.gemini.reset_rate_limits()
    headers = _onboard(client, mint, "ai_bad_json")
    response = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=headers)
    assert response.status_code == 502
    assert "malformed" in response.json()["detail"].lower()


def test_generate_handles_non_json_error_response(client, mint, monkeypatch):
    _set_key(monkeypatch, "fake-key")
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(400, text="not json")
    )))
    gemini_service.gemini.reset_rate_limits()
    headers = _onboard(client, mint, "ai_non_json_error")
    response = client.post("/api/ai/generate", json={"topic": "Desk lighting", "platform": "youtube"}, headers=headers)
    assert response.status_code == 502
    assert "rejected" in response.json()["detail"].lower()


def test_per_user_ai_rate_limit(client, mint, monkeypatch):
    _set_key(monkeypatch, "fake-key")
    monkeypatch.setattr(gemini_service, "RATE_LIMIT_COUNT", 2)
    monkeypatch.setattr(
        gemini_service.gemini,
        "http",
        httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"title":"T","hooks":[],"script":"","caption":"C","hashtags":[]}'}]}}]}))),
    )
    gemini_service.gemini.reset_rate_limits()

    h = _onboard(client, mint, "ai_rl")
    assert client.post("/api/ai/generate", json={"topic": "Topic 1", "platform": "linkedin"}, headers=h).status_code == 200
    assert client.post("/api/ai/generate", json={"topic": "Topic 2", "platform": "linkedin"}, headers=h).status_code == 200
    assert client.post("/api/ai/generate", json={"topic": "Topic 3", "platform": "linkedin"}, headers=h).status_code == 429


def test_media_suggest_tags_and_isolation(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    _set_key(monkeypatch, "fake-key")
    monkeypatch.setattr(
        gemini_service.gemini,
        "http",
        httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "camera, desk, studio, lighting"}]}}]}))),
    )
    gemini_service.gemini.reset_rate_limits()

    h1 = _onboard(client, mint, "ai_img_1")
    h2 = _onboard(client, mint, "ai_img_2")

    img = client.post("/api/media", files={"file": ("desk.png", PNG_BYTES, "image/png")}, headers=h1).json()
    vid = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=h1).json()

    tagged = client.post(f"/api/ai/media/{img['id']}/suggest-tags", headers=h1)
    assert tagged.status_code == 200
    assert tagged.json()["suggested_tags"] == "camera, desk, studio, lighting"

    # Accept clears suggestions and stores tags
    accepted = client.patch(
        f"/api/media/{img['id']}",
        json={"tags": tagged.json()["suggested_tags"], "clear_suggestions": True},
        headers=h1,
    )
    assert accepted.status_code == 200
    assert accepted.json()["tags"] == "camera, desk, studio, lighting"
    assert accepted.json()["suggested_tags"] == ""

    # Isolation & video rejection
    assert client.post(f"/api/ai/media/{img['id']}/suggest-tags", headers=h2).status_code == 404
    assert client.post(f"/api/ai/media/{vid['id']}/suggest-tags", headers=h1).status_code == 400
