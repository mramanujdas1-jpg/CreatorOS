"""Background timer. Every 30 seconds it checks which reminder plans are due."""
from apscheduler.schedulers.background import BackgroundScheduler

from ..database import SessionLocal
from ..models.user import utcnow
from ..services.reminder_service import run_due_reminders


def _tick() -> None:
    db = SessionLocal()
    try:
        run_due_reminders(db, utcnow())
    finally:
        db.close()


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(_tick, "interval", seconds=30, id="reminders", max_instances=1, coalesce=True)
    scheduler.start()
    return scheduler
