from datetime import datetime

from conftest import auth


def _onboard(client, mint, sub: str, role: str, name: str):
    headers = auth(mint(sub))
    res = client.post("/api/me/onboard", json={"name": name, "role": role}, headers=headers)
    assert res.status_code in (201, 409)
    return headers


def test_autopilot_settings_pause_all_and_history(client, mint):
    creator = _onboard(client, mint, sub="ap_c", role="creator", name="Creator AP")
    seller = _onboard(client, mint, sub="ap_s", role="seller", name="Seller AP")

    # Seller gets 403
    assert client.get("/api/automation/autopilot", headers=seller).status_code == 403
    assert client.put("/api/automation/autopilot/pause-all", json={"paused": True}, headers=seller).status_code == 403

    # Default settings
    res = client.get("/api/automation/autopilot", headers=creator)
    assert res.status_code == 200
    body = res.json()
    assert body["paused_all"] is False
    assert {p["platform"] for p in body["platforms"]} == {"youtube", "instagram", "facebook", "linkedin"}

    # Reject unsupported controlled actions (e.g. auto_comment on LinkedIn or Instagram)
    bad = client.put(
        "/api/automation/autopilot/linkedin",
        json={"mode": "controlled", "allowed_actions": ["auto_comment"]},
        headers=creator,
    )
    assert bad.status_code == 400

    # Update YouTube to manual and pause all
    ok = client.put(
        "/api/automation/autopilot/youtube",
        json={"mode": "manual", "allowed_actions": []},
        headers=creator,
    )
    assert ok.status_code == 200 and ok.json()["mode"] == "manual"

    paused = client.put("/api/automation/autopilot/pause-all", json={"paused": True}, headers=creator)
    assert paused.status_code == 200 and paused.json()["paused_all"] is True

    # History recorded
    hist = client.get("/api/automation/autopilot/history", headers=creator)
    assert hist.status_code == 200
    assert len(hist.json()) >= 2


def test_scheduler_respects_autopilot_pause_and_modes(session_factory):
    from app.models.automation import AutopilotLog, Notification, ReminderPlan
    from app.models.user import User
    from app.services.reminder_service import run_due_reminders

    db = session_factory()
    user = User(clerk_user_id="ap_sched", name="Sched", role="creator", autopilot_paused=True)
    db.add(user)
    db.commit()

    plan = ReminderPlan(
        user_id=user.id,
        title="YT Plan",
        time_of_day="00:00",
        days="mon,tue,wed,thu,fri,sat,sun",
        timezone="UTC",
        platform="youtube",
        auto_prepare=False,
        enabled=True,
    )
    db.add(plan)
    db.commit()

    # Paused: skips firing, does NOT set last_fired_on, and deduplicates skipped log on repeated ticks
    fired = run_due_reminders(db, datetime(2026, 12, 1, 12, 0), async_prepare=False)
    assert fired == 0
    assert db.query(Notification).count() == 0
    db.refresh(plan)
    assert plan.last_fired_on is None
    run_due_reminders(db, datetime(2026, 12, 1, 12, 1), async_prepare=False)
    logs = db.query(AutopilotLog).all()
    assert len(logs) == 1 and logs[0].status == "skipped"

    # Unpause on the same day: plan is still eligible, fires once, and second tick does not duplicate
    user.autopilot_paused = False
    db.commit()
    fired2 = run_due_reminders(db, datetime(2026, 12, 1, 12, 2), async_prepare=False)
    assert fired2 == 1
    assert db.query(Notification).count() == 1
    assert run_due_reminders(db, datetime(2026, 12, 1, 12, 3), async_prepare=False) == 0
    assert db.query(Notification).count() == 1
    db.close()


def test_controlled_upload_reminder_and_paused_linkedin_dedup(session_factory, monkeypatch):
    from app.models.automation import AutopilotLog, AutopilotSetting, ContentDraft, Notification, ReminderPlan
    from app.models.user import User
    from app.services import reminder_service

    db = session_factory()
    user = User(clerk_user_id="ap_ctrl", name="Ctrl", role="creator", autopilot_paused=False)
    db.add(user)
    db.commit()

    # 1. Controlled mode with upload_reminder disabled -> no Notification, logged as skipped
    setting = AutopilotSetting(user_id=user.id, platform="youtube", mode="controlled", allowed_actions="prepare_draft")
    plan = ReminderPlan(
        user_id=user.id,
        title="YT Controlled",
        time_of_day="00:00",
        days="mon,tue,wed,thu,fri,sat,sun",
        timezone="UTC",
        platform="youtube",
        auto_prepare=False,
        enabled=True,
    )
    db.add_all([setting, plan])
    db.commit()

    assert reminder_service.run_due_reminders(db, datetime(2026, 12, 1, 12, 0), async_prepare=False) == 1
    assert db.query(Notification).count() == 0
    assert db.query(AutopilotLog).filter_by(action="upload_reminder", status="skipped").count() == 1

    # 2. Controlled mode with upload_reminder enabled -> creates Notification
    setting.allowed_actions = "upload_reminder,prepare_draft"
    plan.last_fired_on = None
    db.commit()
    assert reminder_service.run_due_reminders(db, datetime(2026, 12, 1, 12, 5), async_prepare=False) == 1
    assert db.query(Notification).count() == 1

    # 3. Paused scheduled LinkedIn post: repeated ticks do not flood history; publishes after resume
    user.autopilot_paused = True
    draft = ContentDraft(
        user_id=user.id,
        title="LI Launch",
        caption="Hello",
        platform="linkedin",
        status="approved",
        publish_status="scheduled",
        scheduled_for=datetime(2026, 12, 1, 11, 0),
    )
    db.add(draft)
    db.commit()

    reminder_service.run_due_reminders(db, datetime(2026, 12, 1, 12, 10), async_prepare=False)
    reminder_service.run_due_reminders(db, datetime(2026, 12, 1, 12, 11), async_prepare=False)
    held_logs = db.query(AutopilotLog).filter_by(action="publish_scheduled_post", status="skipped").all()
    assert len(held_logs) == 1

    published_calls = []
    def fake_publish(db_arg, d, u, media_dir):
        published_calls.append(d.id)
        d.publish_status = "published"
        return d

    monkeypatch.setattr(reminder_service, "publish_linkedin_draft", fake_publish)
    user.autopilot_paused = False
    db.commit()
    reminder_service.run_due_reminders(db, datetime(2026, 12, 1, 12, 12), async_prepare=False)
    assert published_calls == [draft.id]
    assert db.query(AutopilotLog).filter_by(action="publish_scheduled_post", status="executed").count() == 1
    db.close()


def test_auto_prepare_claims_render_job_before_global_worker_can_pick_it(session_factory, tmp_path, monkeypatch):
    from app.models.automation import ReminderPlan
    from app.models.media import MediaFile
    from app.models.user import User
    from app.models.video import VideoJob
    from app.services import reminder_service, video_service

    with session_factory() as db:
        user = User(clerk_user_id="autoprepare_claim_user", name="Creator", role="creator")
        db.add(user)
        db.flush()
        plan = ReminderPlan(
            user_id=user.id, title="Weekly short", time_of_day="12:00", days="mon,tue,wed,thu,fri,sat,sun",
            timezone="UTC", platform="youtube", auto_prepare=True, template="vertical_30s",
        )
        media = MediaFile(
            user_id=user.id, original_name="source.mp4", stored_name="source.mp4", kind="video",
            mime="video/mp4", size_bytes=100, tags="creator footage",
        )
        db.add_all([plan, media])
        db.commit()
        plan_id, user_id, media_id = plan.id, user.id, media.id

    monkeypatch.setattr(reminder_service, "fetch_youtube_trends", lambda *_args: ([], ""))
    monkeypatch.setattr(reminder_service.gemini, "generate_draft", lambda **_kwargs: {
        "title": "A creator tip", "caption": "A useful tip", "hashtags": ["creator"],
    })
    monkeypatch.setattr(reminder_service, "find_ffmpeg", lambda: "ffmpeg")
    queue_results = []

    def fake_run(job_id, _media_dir, **kwargs):
        with kwargs["db_factory"]() as db:
            render = db.get(VideoJob, job_id)
            assert render.status == "processing"
            assert render.attempts == 1
        queue_results.append(video_service.process_next_video_job(db_factory=session_factory))
        with kwargs["db_factory"]() as db:
            render = db.get(VideoJob, job_id)
            render.status = "succeeded"
            db.commit()

    monkeypatch.setattr(reminder_service, "run_video_job", fake_run)
    draft_id = reminder_service.prepare_draft_job(
        plan_id, user_id, media_id, tmp_path, db_factory=session_factory,
    )
    assert draft_id is not None
    assert queue_results == [False]
