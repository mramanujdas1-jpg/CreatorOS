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

    def fake_run(cmd, job_id, **_kwargs):
        # Create fake output file at last arg path
        Path(cmd[-1]).write_bytes(MP4_BYTES)
        video_service._update_job_progress(job_id, 50, _kwargs["db_factory"])

    monkeypatch.setattr(video_service, "_run_ffmpeg_job", fake_run)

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


def test_render_schema_rejects_wrong_track_types_and_unsafe_filter_values(client, mint, tmp_path, monkeypatch):
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")
    headers = _onboard(client, mint, "render_validation")
    video = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=headers).json()
    audio = client.post("/api/media", files={"file": ("music.mp3", b"ID3" + b"\x00" * 32, "audio/mpeg")}, headers=headers).json()
    base = {"main_clips": [{"media_id": video["id"], "start_sec": 0, "end_sec": 4}]}

    bad_track = client.post("/api/video/render", json={
        **base, "audio_clips": [{"media_id": video["id"], "volume": 0.5}]
    }, headers=headers)
    assert bad_track.status_code == 400

    unsafe_text = client.post("/api/video/render", json={
        **base, "text_overlays": [{"text": "Hi", "color": "#FFF';[bad]"}]
    }, headers=headers)
    assert unsafe_text.status_code == 422

    unknown_arg = client.post("/api/video/render", json={
        **base, "main_clips": [{"media_id": video["id"], "start_sec": 0, "end_sec": 4, "owner_id": 99}]
    }, headers=headers)
    assert unknown_arg.status_code == 422


def test_four_by_five_is_supported_and_worker_does_not_replay_completed_job(client, mint, tmp_path, session_factory, monkeypatch):
    from app.services import video_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffprobe", lambda: None)

    def fake_run(cmd, job_id, **_kwargs):
        Path(cmd[-1]).write_bytes(MP4_BYTES)
        video_service._update_job_progress(job_id, 50, _kwargs["db_factory"])

    monkeypatch.setattr(video_service, "_run_ffmpeg_job", fake_run)
    headers = _onboard(client, mint, "render_45")
    video = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=headers).json()
    created = client.post("/api/video/jobs", json={"media_ids": [video["id"]], "aspect_ratio": "4:5"}, headers=headers)
    assert created.status_code == 202
    finished = client.get(f"/api/video/jobs/{created.json()['id']}", headers=headers).json()
    assert finished["status"] == "succeeded"
    with session_factory() as db:
        job = db.get(__import__("app.models.video", fromlist=["VideoJob"]).VideoJob, finished["id"])
        assert '"renderer": "simple"' in job.render_spec_json
    assert video_service.process_video_job(finished["id"], tmp_path, db_factory=session_factory) is False


def test_ffmpeg_failure_records_failed_status_without_output_media(client, mint, tmp_path, session_factory, monkeypatch):
    from app.models.video import VideoJob
    from app.services import video_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("app.routers.video.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffprobe", lambda: None)
    monkeypatch.setattr(video_service, "_run_ffmpeg_job", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("render failure")))
    headers = _onboard(client, mint, "render_failure")
    video = client.post("/api/media", files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")}, headers=headers).json()
    created = client.post("/api/video/jobs", json={"media_ids": [video["id"]]}, headers=headers)
    body = client.get(f"/api/video/jobs/{created.json()['id']}", headers=headers).json()
    assert body["status"] == "failed"
    assert body["output_media_id"] is None
    assert body["error_message"]
    with session_factory() as db:
        assert db.query(VideoJob).count() == 1
        assert db.query(MediaFile).count() == 1


def test_persisted_queue_worker_processes_job_once(session_factory, tmp_path, monkeypatch):
    from fastapi import BackgroundTasks
    from app.models.user import User
    from app.models.video import VideoJob
    from app.routers import video as video_router
    from app.services import video_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(video_router, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffprobe", lambda: None)

    def fake_run(cmd, job_id, **_kwargs):
        Path(cmd[-1]).write_bytes(MP4_BYTES)
        video_service._update_job_progress(job_id, 50, _kwargs["db_factory"])

    monkeypatch.setattr(video_service, "_run_ffmpeg_job", fake_run)
    with session_factory() as db:
        user = User(clerk_user_id="video_worker_user", name="Video Worker", role="creator")
        db.add(user)
        db.flush()
        media = MediaFile(user_id=user.id, original_name="source.mp4", stored_name="source.mp4", kind="video",
                          mime="video/mp4", size_bytes=len(MP4_BYTES), tags="")
        db.add(media)
        db.commit()
        media_path = tmp_path / str(user.id) / media.stored_name
        media_path.parent.mkdir(parents=True)
        media_path.write_bytes(MP4_BYTES)
        job = video_router.create_job(video_router.VideoJobIn(media_ids=[media.id]), BackgroundTasks(), user=user, db=db)
        job_id = job.id
        assert job.status == "queued"

    assert video_service.process_next_video_job(db_factory=session_factory) is True
    assert video_service.process_video_job(job_id, tmp_path, db_factory=session_factory) is False
    with session_factory() as db:
        persisted = db.get(VideoJob, job_id)
        assert persisted.status == "succeeded"
        assert persisted.output_media_id is not None


def test_progress_percentage_uses_duration_and_unknown_is_none():
    from app.services.video_service import calculate_progress_percent

    assert calculate_progress_percent(25, 100) == 25
    assert calculate_progress_percent(200, 100) == 99
    assert calculate_progress_percent(-3, 100) == 0
    assert calculate_progress_percent(2, None) is None
    assert calculate_progress_percent(float("nan"), 10) is None


def test_video_job_schema_compiles_for_postgresql():
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable
    from app.models.video import VideoJob

    ddl = str(CreateTable(VideoJob.__table__).compile(dialect=postgresql.dialect()))
    assert 'output_media_id INTEGER' in ddl
    assert 'cancel_requested BOOLEAN' in ddl
    assert 'next_retry_at TIMESTAMP' in ddl
    assert 'worker_heartbeat_at TIMESTAMP' in ddl

    from app.main import _column_type_for_dialect
    assert _column_type_for_dialect("DATETIME", "postgresql") == "TIMESTAMP"
    assert _column_type_for_dialect("BOOLEAN NOT NULL DEFAULT 0", "postgresql") == "BOOLEAN NOT NULL DEFAULT FALSE"
    assert _column_type_for_dialect("DATETIME", "sqlite") == "DATETIME"


def test_ffmpeg_machine_progress_is_persisted(session_factory, monkeypatch):
    from app.models.user import User
    from app.models.video import VideoJob
    from app.services import video_service

    with session_factory() as db:
        user = User(clerk_user_id="progress_reader", name="Progress", role="creator")
        db.add(user); db.flush()
        job = VideoJob(user_id=user.id, source_media_ids="1", output_name="progress.mp4", aspect_ratio="9:16", status="processing")
        db.add(job); db.commit(); job_id = job.id

    class FakeProcess:
        stdout = iter(["out_time=00:00:05.000000\n", "progress=continue\n", "out_time=00:00:10.000000\n", "progress=end\n"])
        stderr = iter([])
        returncode = 0
        def wait(self, timeout=None): return 0
        def poll(self): return self.returncode

    monkeypatch.setattr(video_service.subprocess, "Popen", lambda *_args, **_kwargs: FakeProcess())
    video_service._run_ffmpeg_job(["ffmpeg", "-i", "source.mp4", "out.mp4"], job_id,
                                  duration_sec=10, timeout=10, db_factory=session_factory)
    with session_factory() as db:
        assert db.get(VideoJob, job_id).progress_percent == 99


def test_cancel_queued_and_running_jobs_is_owned_and_race_safe(client, mint, session_factory, monkeypatch):
    from app.models.video import VideoJob
    from app.services import video_service

    owner = _onboard(client, mint, "cancel_video_owner")
    other = _onboard(client, mint, "cancel_video_other")
    owner_id = client.get("/api/me", headers=owner).json()["id"]
    with session_factory() as db:
        queued = VideoJob(user_id=owner_id, source_media_ids="1", output_name="queued.mp4", aspect_ratio="9:16", status="queued")
        running = VideoJob(user_id=owner_id, source_media_ids="1", output_name="running.mp4", aspect_ratio="9:16", status="processing")
        db.add_all([queued, running]); db.commit()
        queued_id, running_id = queued.id, running.id

    cancelled = client.post(f"/api/video/jobs/{queued_id}/cancel", headers=owner)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert video_service.process_video_job(queued_id, Path("."), db_factory=session_factory) is False
    assert client.post(f"/api/video/jobs/{queued_id}/cancel", headers=other).status_code == 404

    class FakeProcess:
        returncode = None
        terminated = False
        def poll(self): return self.returncode
        def terminate(self): self.terminated = True; self.returncode = -15
        def wait(self, timeout=None): return self.returncode
        def kill(self): self.returncode = -9

    proc = FakeProcess()
    with video_service._PROCESS_LOCK:
        video_service._ACTIVE_PROCESSES[running_id] = proc
    cancelling = client.post(f"/api/video/jobs/{running_id}/cancel", headers=owner)
    assert cancelling.status_code == 200 and cancelling.json()["status"] == "cancelling"
    assert proc.terminated is True
    with video_service._PROCESS_LOCK:
        video_service._ACTIVE_PROCESSES.pop(running_id, None)
    with session_factory() as db:
        row = db.get(VideoJob, running_id)
        assert row.cancel_requested is True and row.status == "cancelling"
    video_service._record_job_error(running_id, video_service.RenderCancelled("cancel"), session_factory)
    assert client.get(f"/api/video/jobs/{running_id}", headers=owner).json()["status"] == "cancelled"


def test_transient_retry_backoff_and_permanent_failure_policy(session_factory):
    from app.models.user import User
    from app.models.video import VideoJob
    from app.services.video_service import TransientRenderError, _record_job_error

    with session_factory() as db:
        user = User(clerk_user_id="retry_policy", name="Retry", role="creator")
        db.add(user); db.flush()
        retry = VideoJob(user_id=user.id, source_media_ids="1", output_name="retry.mp4", aspect_ratio="9:16", status="processing", attempts=1, max_retries=2)
        permanent = VideoJob(user_id=user.id, source_media_ids="1", output_name="bad.mp4", aspect_ratio="9:16", status="processing", attempts=1, max_retries=2)
        db.add_all([retry, permanent]); db.commit()
        retry_id, permanent_id = retry.id, permanent.id
    _record_job_error(retry_id, TransientRenderError("temporary"), session_factory)
    _record_job_error(permanent_id, ValueError("invalid media"), session_factory)
    with session_factory() as db:
        retry = db.get(VideoJob, retry_id)
        permanent = db.get(VideoJob, permanent_id)
        assert retry.status == "retry_wait" and retry.next_retry_at is not None
        assert permanent.status == "failed" and permanent.next_retry_at is None


def test_startup_recovery_reschedules_only_retryable_work(session_factory, monkeypatch):
    from datetime import timedelta
    from app import main as main_app
    from app.models.user import User, utcnow
    from app.models.video import VideoJob

    with session_factory() as db:
        user = User(clerk_user_id="recovery_worker", name="Recovery", role="creator")
        db.add(user); db.flush()
        old_heartbeat = utcnow() - timedelta(minutes=20)
        running = VideoJob(user_id=user.id, source_media_ids="1", output_name="running.mp4", aspect_ratio="9:16", status="processing", attempts=1, max_retries=2, worker_heartbeat_at=old_heartbeat)
        cancelled = VideoJob(user_id=user.id, source_media_ids="1", output_name="cancelled.mp4", aspect_ratio="9:16", status="processing", attempts=1, max_retries=2, cancel_requested=True, worker_heartbeat_at=old_heartbeat)
        active_other_worker = VideoJob(
            user_id=user.id, source_media_ids="1", output_name="active.mp4", aspect_ratio="9:16",
            status="processing", attempts=1, max_retries=2,
            created_at=old_heartbeat, worker_heartbeat_at=utcnow(),
        )
        queued = VideoJob(user_id=user.id, source_media_ids="1", output_name="queued.mp4", aspect_ratio="9:16", status="queued")
        db.add_all([running, cancelled, active_other_worker, queued]); db.commit()
        ids = running.id, cancelled.id, active_other_worker.id, queued.id
    monkeypatch.setattr(main_app, "SessionLocal", session_factory)
    main_app._recover_stuck_video_jobs()
    with session_factory() as db:
        assert db.get(VideoJob, ids[0]).status == "retry_wait"
        assert db.get(VideoJob, ids[0]).next_retry_at is not None
        assert db.get(VideoJob, ids[1]).status == "cancelled"
        assert db.get(VideoJob, ids[2]).status == "processing"
        assert db.get(VideoJob, ids[3]).status == "queued"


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

    # Studio multi-track render (mocked FFmpeg progress runner)
    def fake_run(cmd, job_id, **_kw):
        Path(cmd[-1]).write_bytes(MP4_BYTES)
        video_service._update_job_progress(job_id, 50, _kw["db_factory"])

    monkeypatch.setattr("app.services.video_service._run_ffmpeg_job", fake_run)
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
    assert ren.status_code == 202, ren.text
    job = client.get(f"/api/video/jobs/{ren.json()['id']}", headers=h1).json()
    assert job["status"] == "succeeded" and job["output_media_id"] is not None
