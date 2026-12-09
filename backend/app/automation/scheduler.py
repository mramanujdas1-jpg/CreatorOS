"""Background timer. Every 30 seconds it checks which reminder plans are due."""
from apscheduler.schedulers.background import BackgroundScheduler

from ..database import SessionLocal
from ..models.user import utcnow
from ..services.reminder_service import run_due_reminders
from ..services.video_service import process_next_video_job
from ..services.veo_service import process_next_veo_job


def _tick() -> None:
    db = SessionLocal()
    try:
        run_due_reminders(db, utcnow())
    finally:
        db.close()


def _video_tick() -> None:
    process_next_video_job()


def _veo_tick() -> None:
    process_next_veo_job()


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(_tick, "interval", seconds=30, id="reminders", max_instances=1, coalesce=True)
    scheduler.add_job(_video_tick, "interval", seconds=2, id="video-render-worker", max_instances=1, coalesce=True)
    scheduler.add_job(_veo_tick, "interval", seconds=2, id="veo-generation-worker", max_instances=1, coalesce=True)
    scheduler.start()
    return scheduler
