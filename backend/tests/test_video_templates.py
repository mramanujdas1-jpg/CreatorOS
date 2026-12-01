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
    assert "Royalty-Free" not in html
    assert "Creator-uploaded — license not verified" in html
    assert "Trend Ideas (Apply by Hand)" in html
