from pathlib import Path


def test_music_library_mood_filtering_and_notice(session_factory):
    from app.models.media import MediaFile
    from app.models.user import User
    from app.routers.video import music_library

    db = session_factory()
    u = User(clerk_user_id="vf_u", name="Creator", role="creator")
    db.add(u)
    db.commit()

    db.add_all([
        MediaFile(user_id=u.id, original_name="upbeat-pop.mp3", stored_name="a.mp3", kind="audio", mime="audio/mpeg", size_bytes=100, tags="upbeat"),
        MediaFile(user_id=u.id, original_name="chill-lofi.mp3", stored_name="b.mp3", kind="audio", mime="audio/mpeg", size_bytes=100, tags="chill"),
    ])
    db.commit()

    res = music_library(mood="upbeat", user=u, db=db)
    assert len(res["moods"]) >= 5
    assert [t["name"] for t in res["tracks"]] == ["upbeat-pop.mp3"]
    assert res["tracks"][0]["license"] == "Creator-uploaded audio — license not verified"
    assert "royalty-free" not in res["tracks"][0]["license"].lower()
    assert "no official API" in res["notice"]
    db.close()


def test_template_edit_queues_job_with_mood_audio(session_factory, monkeypatch):
    from fastapi import BackgroundTasks, HTTPException
    from app.models.media import MediaFile
    from app.models.user import User
    from app.routers import video as video_router

    db = session_factory()
    u = User(clerk_user_id="vf_u2", name="Creator 2", role="creator")
    db.add(u)
    db.commit()

    vid = MediaFile(user_id=u.id, original_name="clip.mp4", stored_name="c.mp4", kind="video", mime="video/mp4", size_bytes=1000, tags="")
    aud = MediaFile(user_id=u.id, original_name="bg.mp3", stored_name="bg.mp3", kind="audio", mime="audio/mpeg", size_bytes=200, tags="upbeat")
    db.add_all([vid, aud])
    db.commit()

    # Without FFmpeg -> 503
    monkeypatch.setattr(video_router, "find_ffmpeg", lambda: None)
    try:
        video_router.create_template_edit(
            video_router.TemplateEditIn(media_ids=[vid.id], template="vertical_30s", mood="upbeat"),
            BackgroundTasks(),
            user=u,
            db=db,
        )
        assert False
    except HTTPException as exc:
        assert exc.status_code == 503

    # With FFmpeg -> 202 queued VideoJob
    monkeypatch.setattr(video_router, "find_ffmpeg", lambda: "/usr/bin/ffmpeg")
    bg = BackgroundTasks()
    job = video_router.create_template_edit(
        video_router.TemplateEditIn(
            media_ids=[vid.id],
            template="vertical_30s",
            mood="upbeat",
            audio_media_id=aud.id,
            caption_text="3 Quick Tips",
        ),
        bg,
        user=u,
        db=db,
    )
    assert job.template == "vertical_30s"
    assert job.aspect_ratio == "9:16"
    assert job.status == "queued"
    assert len(bg.tasks) == 1
    db.close()


def test_video_editor_ui_uses_honest_audio_labels_not_trending_audio_api():
    root = Path(__file__).resolve().parents[2]
    html = (root / "frontend" / "pages" / "video-editor.html").read_text(encoding="utf-8")
    js = (root / "frontend" / "js" / "video-editor.js").read_text(encoding="utf-8")
    assert "Auto-Pick Trending Reel Audio" not in html
    assert "btn-trending-autoedit" not in js


def test_ai_edit_planner_checks_media_types_and_attached_frame_data(monkeypatch):
    import base64
    import json
    from app.services import gemini_service

    observed = []
    generated = {
        "title": "Frame-aware edit", "aspect_ratio": "4:5", "target_duration_sec": 12,
        "clips": [
            {"media_id": 1, "start_sec": "bad", "end_sec": 12},
            {"media_id": 2, "start_sec": 0, "end_sec": 4},
        ],
        "audio_tracks": [{"media_id": 1}, {"media_id": 2}],
        "text_overlays": [], "subtitles": [],
        "scene_analysis": [
            {"media_id": 1, "timestamp_sec": 5, "description": "A creator faces the camera.", "importance_score": 0.9, "importance_reason": "Clear opening moment."},
            {"media_id": 1, "timestamp_sec": 99, "description": "Invented timestamp.", "importance_score": 1.0},
        ],
        "highlight_suggestions": [
            {"media_id": 1, "start_sec": 4, "end_sec": 7, "reason": "Strong visual moment", "score": 0.85},
            {"media_id": 2, "start_sec": 4, "end_sec": 7, "reason": "Audio is not video", "score": 0.99},
        ],
    }
    monkeypatch.setattr(gemini_service.gemini, "_call", lambda parts, **_kwargs: (observed.extend(parts) or json.dumps(generated)))
    jpeg = b"\xff\xd8\xff\xd9"
    plan = gemini_service.gemini.plan_video_edit(
        instruction="Find useful moments", aspect_ratio="4:5",
        media_items=[{"id": 1, "kind": "video", "duration_sec": 10}, {"id": 2, "kind": "audio", "duration_sec": 20}],
        visual_samples=[
            {"media_id": 1, "timestamp_sec": 5, "jpeg_base64": base64.b64encode(jpeg).decode()},
            {"media_id": 99, "timestamp_sec": 5, "jpeg_base64": base64.b64encode(jpeg).decode()},
        ],
    )
    assert len([part for part in observed if "inline_data" in part]) == 1
    assert "Media ID 1 at 5.00 seconds" in observed[-1]["text"]
    assert [clip["media_id"] for clip in plan["clips"]] == [1]
    assert plan["clips"][0]["start_sec"] == 0
    assert [track["media_id"] for track in plan["audio_tracks"]] == [2]
    assert plan["aspect_ratio"] == "4:5"
    assert len(plan["scene_analysis"]) == 1
    assert plan["important_moments"][0]["timestamp_sec"] == 5
    assert len(plan["highlight_suggestions"]) == 1


def test_video_analysis_route_remains_on_gemini_not_hey_os_groq(session_factory, monkeypatch):
    from app.models.media import MediaFile
    from app.models.user import User
    from app.routers import video as video_router

    db = session_factory()
    user = User(clerk_user_id="video_provider_isolation", name="Creator", role="creator")
    db.add(user)
    db.flush()
    media = MediaFile(user_id=user.id, original_name="clip.mp4", stored_name="missing-clip.mp4", kind="video",
                      mime="video/mp4", size_bytes=1000, tags="")
    db.add(media)
    db.commit()

    observed = []
    result = {"title": "Gemini edit", "aspect_ratio": "9:16", "clips": [], "audio_tracks": [],
              "text_overlays": [], "subtitles": [], "scene_analysis": [], "highlight_suggestions": [],
              "important_moments": []}
    monkeypatch.setattr(video_router, "enforce_user_ai_limit", lambda *_a, **_kw: None)
    monkeypatch.setattr(video_router.gemini, "check_rate_limit", lambda _user_id: None)
    monkeypatch.setattr(video_router.gemini, "plan_video_edit", lambda **kwargs: (observed.append(kwargs) or result))
    monkeypatch.setattr(video_router, "settings", type("Settings", (), {"gemini_model": "gemini-test"})())
    monkeypatch.setattr("app.services.hey_os_groq_service.plan", lambda *_a: (_ for _ in ()).throw(AssertionError("video analysis must not use Groq")))

    response = video_router.generate_ai_edit_plan(
        video_router.AIPlanIn(instruction="Find highlights", media_ids=[media.id]), user=user, db=db,
    )
    assert response["model"] == "gemini-test"
    assert observed and observed[0]["instruction"] == "Find highlights"
    db.close()


def test_ffmpeg_scene_detection_uses_bounded_chunks_and_absolute_timestamps(tmp_path, monkeypatch):
    from app.services import video_service

    video = tmp_path / "scene.mp4"
    video.write_bytes(b"local sample")
    calls = []
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")

    def fake_run(args, **_kwargs):
        calls.append(args)
        return type("Completed", (), {"returncode": 0, "stderr": "pts_time:4.25\\n"})()

    monkeypatch.setattr(video_service.subprocess, "run", fake_run)
    times = video_service.detect_video_scene_timestamps(video, 125, chunk_seconds=60, max_scenes=12)
    assert len(calls) == 3
    assert all("-t" in args for args in calls)
    assert times == [4.25, 64.25, 124.25]
