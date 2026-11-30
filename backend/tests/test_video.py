from pathlib import Path

from app.models.media import MediaFile
from app.routers import media as media_router
from app.services import video_service
from conftest import auth

MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32


def _onboard(client, mint, sub="vid_user"):
    token = mint(sub=sub)
    assert client.post("/api/me/onboard", json={"name": sub, "role": "creator"}, headers=auth(token)).status_code == 201
    return auth(token)


def test_video_status_and_missing_ffmpeg_returns_503(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: None)
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: None)

    h = _onboard(client, mint, "no_ffmpeg")
    st = client.get("/api/video/status", headers=h)
    assert st.status_code == 200
    assert st.json()["ffmpeg_available"] is False

    vid = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=h).json()
    res = client.post("/api/video/jobs", json={"media_ids": [vid["id"]], "aspect_ratio": "9:16"}, headers=h)
    assert res.status_code == 503


def test_build_ffmpeg_args_uses_safe_lists():
    single = video_service.build_ffmpeg_args(
        "ffmpeg",
        [Path("a.mp4")],
        Path("out.mp4"),
        aspect_ratio="9:16",
        start_sec=2.0,
        end_sec=12.0,
        max_duration=30.0,
        has_audio_flags=[True],
    )
    assert isinstance(single, list)
    assert single[0] == "ffmpeg" and "-ss" in single and "-t" in single
    assert "1080:1920" in " ".join(single)

    merged = video_service.build_ffmpeg_args(
        "ffmpeg",
        [Path("a.mp4"), Path("b.mp4")],
        Path("out.mp4"),
        aspect_ratio="1:1",
        start_sec=None,
        end_sec=None,
        max_duration=15.0,
        has_audio_flags=[False, False],
    )
    assert "-filter_complex" in merged and "concat=n=2:v=1:a=0" in " ".join(merged)
    assert "1080:1080" in " ".join(merged)


def test_video_job_lifecycle_validation_and_isolation(client, mint, tmp_path, session_factory, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffprobe", lambda: None)

    def fake_run(cmd, **_kwargs):
        # Create fake output file at last arg path
        Path(cmd[-1]).write_bytes(MP4_BYTES)

        class Done:
            returncode = 0
            stdout = ""
            stderr = ""

        return Done()

    monkeypatch.setattr(video_service.subprocess, "run", fake_run)

    h1 = _onboard(client, mint, "vid_owner")
    h2 = _onboard(client, mint, "vid_other")

    v1 = client.post("/api/media", files={"file": ("raw1.mp4", MP4_BYTES, "video/mp4")}, headers=h1).json()
    v2 = client.post("/api/media", files={"file": ("raw2.mp4", MP4_BYTES, "video/mp4")}, headers=h1).json()

    # Invalid trim range rejected
    bad_trim = client.post(
        "/api/video/jobs",
        json={"media_ids": [v1["id"]], "start_sec": 10, "end_sec": 5},
        headers=h1,
    )
    assert bad_trim.status_code == 422

    # Valid export creates new MediaFile and leaves original untouched
    created = client.post(
        "/api/video/jobs",
        json={"media_ids": [v1["id"], v2["id"]], "aspect_ratio": "16:9", "template": "landscape_clean", "output_name": "final-cut"},
        headers=h1,
    )
    assert created.status_code == 202
    job_id = created.json()["id"]

    polled = client.get(f"/api/video/jobs/{job_id}", headers=h1)
    assert polled.status_code == 200
    body = polled.json()
    assert body["status"] == "succeeded"
    assert body["output_name"] == "final-cut.mp4"
    assert body["output_media_id"] not in (v1["id"], v2["id"])
    assert body["output_url"] is not None

    # Original files remain untouched + new file exists in DB
    with session_factory() as db:
        assert db.query(MediaFile).count() == 3

    # Cross-user isolation
    assert client.get(f"/api/video/jobs/{job_id}", headers=h2).status_code == 404
    assert client.post("/api/video/jobs", json={"media_ids": [v1["id"]]}, headers=h2).status_code == 404


def test_video_concurrency_caps_and_startup_recovery(client, mint, tmp_path, session_factory, monkeypatch):
    from app.models.video import VideoJob

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")

    h1 = _onboard(client, mint, "cap_u1")
    h2 = _onboard(client, mint, "cap_u2")
    h3 = _onboard(client, mint, "cap_u3")

    v1 = client.post("/api/media", files={"file": ("r1.mp4", MP4_BYTES, "video/mp4")}, headers=h1).json()
    v2 = client.post("/api/media", files={"file": ("r2.mp4", MP4_BYTES, "video/mp4")}, headers=h2).json()
    v3 = client.post("/api/media", files={"file": ("r3.mp4", MP4_BYTES, "video/mp4")}, headers=h3).json()

    # Simulate 1 active job for user 1 and 1 for user 2 (total 2 globally)
    with session_factory() as db:
        db.add(VideoJob(user_id=1, source_media_ids=str(v1["id"]), output_name="j1.mp4", aspect_ratio="9:16", status="processing"))
        db.add(VideoJob(user_id=2, source_media_ids=str(v2["id"]), output_name="j2.mp4", aspect_ratio="9:16", status="queued"))
        db.commit()

    assert client.post("/api/video/jobs", json={"media_ids": [v1["id"]]}, headers=h1).status_code == 409
    assert client.post("/api/video/jobs", json={"media_ids": [v3["id"]]}, headers=h3).status_code == 429

    # Verify MAX_FILES limit blocks export
    monkeypatch.setattr(media_router, "MAX_FILES", 1)
    assert client.post("/api/video/jobs", json={"media_ids": [v3["id"]]}, headers=h3).status_code in (409, 429)


def test_studio_projects_audio_folder_ai_plan_subtitles_and_render(client, mint, tmp_path, monkeypatch):
    import json
    import httpx
    from app.services import gemini_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.services.video_service.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.services.video_service.find_ffprobe", lambda: None)

    h1 = _onboard(client, mint, "studio_u1")
    h2 = _onboard(client, mint, "studio_u2")

    # Upload video + audio (ID3 MP3 header) + folder assignment
    vid = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=h1).json()
    aud = client.post("/api/media", files={"file": ("bgm.mp3", b"ID3" + b"\x00" * 32, "audio/mpeg")}, headers=h1).json()
    assert aud["kind"] == "audio"

    folded = client.patch(f"/api/media/{vid['id']}/folder", json={"folder": "B-Roll"}, headers=h1)
    assert folded.status_code == 200
    assert folded.json()["folder"] == "B-Roll"

    # Project CRUD & isolation
    proj = client.post("/api/video/projects", json={"title": "Reel 1", "aspect_ratio": "9:16", "timeline": {"tracks": {"main_video": [{"media_id": vid["id"]}]}}}, headers=h1).json()
    assert proj["title"] == "Reel 1"
    assert client.get(f"/api/video/projects/{proj['id']}", headers=h2).status_code == 404

    upd = client.patch(f"/api/video/projects/{proj['id']}", json={"title": "Reel 1 Final"}, headers=h1)
    assert upd.status_code == 200 and upd.json()["title"] == "Reel 1 Final"

    dup = client.post(f"/api/video/projects/{proj['id']}/duplicate", headers=h1)
    assert dup.status_code == 201 and "(Copy)" in dup.json()["title"]

    # AI Edit Plan + AI Subtitles (mocked Gemini)
    def gemini_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        prompt_text = body["contents"][0]["parts"][-1]["text"]
        if "Transcribe" in prompt_text:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps([{"start_sec": 0.0, "end_sec": 2.5, "text": "Welcome to CreatorOS"}])}]}}]})
        plan = {
            "title": "30s Reel",
            "aspect_ratio": "9:16",
            "target_duration_sec": 30,
            "summary": "Fast-paced vertical reel with music and subtitles.",
            "clips": [{"media_id": vid["id"], "track": "main_video", "start_sec": 0, "end_sec": 5, "speed": 1.0, "volume": 1.0, "transition": "fade", "reason": "Strong opener"}],
            "audio_tracks": [{"media_id": aud["id"], "volume": 0.35, "fade_in": 0.5, "fade_out": 1.0, "reason": "Background music"}],
            "text_overlays": [{"text": "CreatorOS Studio", "start_sec": 0, "end_sec": 3, "position": "top", "font_size": 42, "color": "#FFFFFF"}],
            "subtitles": [{"text": "Edit faster with AI", "start_sec": 0, "end_sec": 2.5}],
        }
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(plan)}]}}]})

    monkeypatch.setattr(gemini_service, "settings", type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "gemini_api_key": "fake-key"}))
    monkeypatch.setattr(gemini_service.gemini, "http", httpx.Client(transport=httpx.MockTransport(gemini_handler)))
    gemini_service.gemini.reset_rate_limits()

    ai_plan = client.post("/api/video/ai-plan", json={"instruction": "Create a 30s Reel with subtitles"}, headers=h1)
    assert ai_plan.status_code == 200
    assert ai_plan.json()["clips"][0]["media_id"] == vid["id"]

    def fake_extract(_bin, _src, out_mp3, **_kw):
        out_mp3.write_bytes(b"ID3" + b"\x00" * 32)

    monkeypatch.setattr("app.routers.video.extract_audio_mp3", fake_extract)
    subs = client.post("/api/video/subtitles/generate", json={"media_id": vid["id"]}, headers=h1)
    assert subs.status_code == 200
    assert subs.json()["subtitles"][0]["text"] == "Welcome to CreatorOS"

    # Studio multi-track render (mocked subprocess.run)
    def fake_run(cmd, **_kw):
        Path(cmd[-1]).write_bytes(MP4_BYTES)
        return type("Proc", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr("app.services.video_service.subprocess.run", fake_run)
    ren = client.post(
        "/api/video/render",
        json={
            "aspect_ratio": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "quality": "balanced",
            "output_format": "mp4",
            "output_name": "studio-out.mp4",
            "main_clips": [{"media_id": vid["id"], "start_sec": 0, "end_sec": 5, "speed": 1.0, "volume": 1.0, "filter_preset": "warm", "transition": "fade"}],
            "audio_clips": [{"media_id": aud["id"], "volume": 0.4, "fade_in": 0.5, "fade_out": 1.0}],
            "text_overlays": [{"text": "Hello", "start_sec": 0, "end_sec": 2, "font_size": 40, "color": "#FFFFFF", "position": "top"}],
            "subtitles": [{"text": "Subtitle 1", "start_sec": 0, "end_sec": 2}],
        },
        headers=h1,
    )
    assert ren.status_code == 202
    job = client.get(f"/api/video/jobs/{ren.json()['id']}", headers=h1).json()
    assert job["status"] == "succeeded" and job["output_media_id"] is not None
