"""Turns reminder plans into notifications at the right local time. Runs every 30 seconds from the scheduler."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.automation import Notification, ReminderPlan

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def run_due_reminders(db: Session, now_utc: datetime) -> int:
    """now_utc is naive UTC. A plan fires once per local day, at or after its time, on its chosen days.
    If the server was off at that minute it still fires later the same day."""
    fired = 0
    for plan in db.scalars(select(ReminderPlan).where(ReminderPlan.enabled.is_(True))):
        local = now_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(plan.timezone))
        if DAYS[local.weekday()] not in plan.days.split(","):
            continue
        hour, minute = (int(part) for part in plan.time_of_day.split(":"))
        if (local.hour, local.minute) < (hour, minute):
            continue
        today = local.date().isoformat()
        if plan.last_fired_on == today:
            continue
        db.add(Notification(user_id=plan.user_id, kind="upload_reminder", title="Time to make today's video",
                            body=f"Your plan: {plan.title}. Scheduled for {plan.time_of_day}."))
        plan.last_fired_on = today
        fired += 1
    db.commit()
    return fired
