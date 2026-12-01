from datetime import datetime

from app.models.automation import Notification
from app.services.reminder_service import run_due_reminders
from conftest import auth

ALL_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def signed_in(client, mint, sub="user_1", role="creator"):
    token = mint(sub=sub)
    client.post("/api/me/onboard", json={"name": sub, "role": role}, headers=auth(token))
    return auth(token)


def plan(client, headers, **changes):
    body = {"title": "Daily vlog", "time_of_day": "08:00", "days": ALL_DAYS, "timezone": "Asia/Kolkata", **changes}
    return client.post("/api/automation/plans", json=body, headers=headers)


def test_plan_validation(client, mint):
    h = signed_in(client, mint)
    assert plan(client, h).status_code == 201
    assert plan(client, h, time_of_day="25:00").status_code == 422
    assert plan(client, h, time_of_day="8:00").status_code == 422
    assert plan(client, h, days=[]).status_code == 422
    assert plan(client, h, days=["funday"]).status_code == 422
    assert plan(client, h, timezone="Mars/Base").status_code == 422
    assert plan(client, h, title="").status_code == 422


def test_plan_limit(client, mint):
    h = signed_in(client, mint)
    for _ in range(10):
        assert plan(client, h).status_code == 201
    assert plan(client, h).status_code == 409


def test_reminder_fires_once_per_day_at_local_time(client, mint, session_factory):
    h = signed_in(client, mint)
    plan(client, h)  # 08:00 in India = 02:30 UTC
    with session_factory() as db:
        assert run_due_reminders(db, datetime(2026, 12, 1, 2, 0)) == 0    # 07:30 local, too early
        assert run_due_reminders(db, datetime(2026, 12, 1, 2, 31)) == 1   # 08:01 local
        assert run_due_reminders(db, datetime(2026, 12, 1, 9, 0)) == 0    # same local day, already fired
        assert run_due_reminders(db, datetime(2026, 12, 2, 2, 31)) == 1   # next day fires again
    notes = client.get("/api/notifications", headers=h).json()
    assert len(notes) == 2 and notes[0]["kind"] == "upload_reminder" and notes[0]["read_at"] is None


def test_days_and_disabled_plans_respected(client, mint, session_factory):
    h = signed_in(client, mint)
    plan(client, h, days=["mon"])  # 1 Dec 2026 is a Tuesday
    created = plan(client, h, days=ALL_DAYS).json()
    client.patch(f"/api/automation/plans/{created['id']}", json={"enabled": False}, headers=h)
    with session_factory() as db:
        assert run_due_reminders(db, datetime(2026, 12, 1, 5, 0)) == 0


def test_notifications_are_private_and_can_be_read(client, mint, session_factory):
    a, b = signed_in(client, mint, "user_a"), signed_in(client, mint, "user_b")
    plan(client, a)
    with session_factory() as db:
        run_due_reminders(db, datetime(2026, 12, 1, 5, 0))
    assert len(client.get("/api/notifications", headers=a).json()) == 1
    assert client.get("/api/notifications", headers=b).json() == []
    assert client.post("/api/notifications/read-all", headers=a).status_code == 204
    assert client.get("/api/notifications", headers=a).json()[0]["read_at"] is not None


def test_plans_cannot_be_touched_by_other_users(client, mint):
    a, b = signed_in(client, mint, "user_a"), signed_in(client, mint, "user_b")
    pid = plan(client, a).json()["id"]
    assert client.get("/api/automation/plans", headers=b).json() == []
    assert client.patch(f"/api/automation/plans/{pid}", json={"enabled": False}, headers=b).status_code == 404
    assert client.delete(f"/api/automation/plans/{pid}", headers=b).status_code == 404
    assert client.delete(f"/api/automation/plans/{pid}", headers=a).status_code == 204


def test_approval_flow(client, mint):
    h = signed_in(client, mint)
    d = client.post("/api/drafts", json={"title": "Day 1 vlog", "caption": "Hello", "platform": "youtube"}, headers=h).json()
    assert d["status"] == "pending_approval" and d["note"] is None
    assert client.get("/api/notifications", headers=h).json()[0]["kind"] == "review_request"
    ok = client.post(f"/api/drafts/{d['id']}/decision", json={"decision": "approve"}, headers=h).json()
    assert ok["status"] == "approved" and "Publishing is not available yet" in ok["note"]
    assert client.post(f"/api/drafts/{d['id']}/decision", json={"decision": "reject"}, headers=h).status_code == 409
    r = client.post("/api/drafts", json={"title": "x", "platform": "youtube"}, headers=h).json()
    assert client.post(f"/api/drafts/{r['id']}/decision", json={"decision": "reject"}, headers=h).json()["status"] == "rejected"


def test_drafts_are_private_and_validated(client, mint):
    a, b = signed_in(client, mint, "user_a"), signed_in(client, mint, "user_b")
    did = client.post("/api/drafts", json={"title": "Mine", "platform": "instagram"}, headers=a).json()["id"]
    assert client.get("/api/drafts", headers=b).json() == []
    assert client.post(f"/api/drafts/{did}/decision", json={"decision": "approve"}, headers=b).status_code == 404
    assert client.post("/api/drafts", json={"title": "x", "platform": "myspace"}, headers=a).status_code == 422
    assert client.post("/api/drafts", json={"title": "", "platform": "tiktok"}, headers=a).status_code == 422


def test_draft_versions_are_private_restorable_and_saved_before_edits(client, mint):
    owner, other = signed_in(client, mint, "draft_history_owner"), signed_in(client, mint, "draft_history_other")
    created = client.post("/api/drafts", json={
        "title": "Original title", "caption": "Original caption", "hashtags": "#first",
        "article_url": "https://example.com/original", "platform": "linkedin",
    }, headers=owner).json()
    draft_id = created["id"]
    assert client.get(f"/api/drafts/{draft_id}/versions", headers=owner).json() == []

    first_edit = client.patch(f"/api/drafts/{draft_id}", json={"caption": "Updated caption"}, headers=owner)
    assert first_edit.status_code == 200
    second_edit = client.patch(f"/api/drafts/{draft_id}", json={"title": "Updated title", "hashtags": "#second"}, headers=owner)
    assert second_edit.status_code == 200
    versions = client.get(f"/api/drafts/{draft_id}/versions", headers=owner)
    assert versions.status_code == 200
    assert [row["version_number"] for row in versions.json()] == [2, 1]
    assert versions.json()[1]["caption"] == "Original caption"
    assert versions.json()[0]["caption"] == "Updated caption"

    assert client.get(f"/api/drafts/{draft_id}/versions", headers=other).status_code == 404
    assert client.post(
        f"/api/drafts/{draft_id}/versions/{versions.json()[0]['id']}/restore", json={}, headers=other
    ).status_code == 404

    restored = client.post(
        f"/api/drafts/{draft_id}/versions/{versions.json()[1]['id']}/restore", json={}, headers=owner
    )
    assert restored.status_code == 200
    assert restored.json()["title"] == "Original title"
    assert restored.json()["caption"] == "Original caption"
    after_restore = client.get(f"/api/drafts/{draft_id}/versions", headers=owner).json()
    assert [row["version_number"] for row in after_restore] == [3, 2, 1]
    assert after_restore[0]["title"] == "Updated title"
    assert client.post(f"/api/drafts/{draft_id}/decision", json={"decision": "approve"}, headers=owner).status_code == 200
    assert client.post(
        f"/api/drafts/{draft_id}/versions/{after_restore[1]['id']}/restore", json={}, headers=owner
    ).status_code == 409


def test_auto_prepare_draft_with_video_trends_and_edit_caption(client, mint, tmp_path, session_factory, monkeypatch):
    import json
    from pathlib import Path
    import httpx
    from app.routers import media as media_router
    from app.services import gemini_service, reminder_service, trend_service, video_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(reminder_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(video_service, "find_ffprobe", lambda: None)

    def fake_ffmpeg(cmd, **_kwargs):
        Path(cmd[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24)
        return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(video_service.subprocess, "run", fake_ffmpeg)
    monkeypatch.setattr(trend_service, "fetch_youtube_trends", lambda _db, _u: (["Desk setup 2026"], "YouTube popular videos (region: US)"))
    monkeypatch.setattr(reminder_service, "fetch_youtube_trends", lambda _db, _u: (["Desk setup 2026"], "YouTube popular videos (region: US)"))

    updated_settings = type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "gemini_api_key": "fake-key"})
    monkeypatch.setattr(gemini_service, "settings", updated_settings)
    monkeypatch.setattr(
        gemini_service.gemini,
        "http",
        httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "title": "Auto Vlog",
                "hooks": ["Hook 1"],
                "script": "Script",
                "caption": "AI prepared caption",
                "hashtags": ["vlog", "studio"],
            })}]}}]
        }))),
    )

    h = signed_in(client, mint, "auto_user")
    up = client.post("/api/media", files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24, "video/mp4")}, headers=h).json()
    client.patch(f"/api/media/{up['id']}", json={"tags": "vlog, desk"}, headers=h)

    res = plan(client, h, auto_prepare=True, preferred_tags="vlog", platform="youtube", template="vertical_30s")
    assert res.status_code == 201

    with session_factory() as db:
        assert run_due_reminders(db, datetime(2026, 12, 1, 5, 0), async_prepare=False, db_factory=session_factory) == 1

    drafts = client.get("/api/drafts", headers=h).json()
    assert len(drafts) == 1
    d = drafts[0]
    assert d["status"] == "pending_approval"
    assert d["caption"] == "AI prepared caption"
    assert d["hashtags"] == "#vlog #studio"
    assert "YouTube popular videos (region: US)" in d["trend_note"]
    assert d["video_url"] is not None

    edited = client.patch(f"/api/drafts/{d['id']}", json={"caption": "Edited by creator"}, headers=h).json()
    assert edited["caption"] == "Edited by creator"
    approved = client.post(f"/api/drafts/{d['id']}/decision", json={"decision": "approve"}, headers=h).json()
    assert approved["status"] == "approved"
    assert approved["video_url"] is not None


def test_auto_prepare_cooldown_and_unavailable_trends(client, mint, tmp_path, session_factory, monkeypatch):
    from app.models.automation import ContentDraft
    from app.routers import media as media_router
    from app.services import gemini_service, reminder_service

    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(reminder_service, "find_ffmpeg", lambda: None)
    monkeypatch.setattr(gemini_service, "settings", type(gemini_service.settings)(**{**gemini_service.settings.__dict__, "gemini_api_key": ""}))

    h = signed_in(client, mint, "cool_user")
    up = client.post("/api/media", files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24, "video/mp4")}, headers=h).json()

    with session_factory() as db:
        for i in range(3):
            db.add(ContentDraft(user_id=1, title=f"D{i}", caption="c", platform="youtube", media_file_id=up["id"]))
        db.commit()

    plan(client, h, auto_prepare=True)
    with session_factory() as db:
        assert run_due_reminders(db, datetime(2026, 12, 1, 5, 0), async_prepare=False, db_factory=session_factory) == 1
    assert len(client.get("/api/drafts", headers=h).json()) == 3
    notes = client.get("/api/notifications", headers=h).json()
    assert "cooldown" in notes[0]["title"].lower()
