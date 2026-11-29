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
