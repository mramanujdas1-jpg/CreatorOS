"""Standalone scheduler/worker process for durable database-backed background jobs.

Run from ``backend`` with ``python -m app.worker`` under a process supervisor.
The API may set ``SCHEDULER_ENABLED=false`` when this worker is active.
"""
import logging
import signal
import threading

from .automation.scheduler import start_scheduler
from .database import Base, engine
from .main import _ensure_schema_columns

logger = logging.getLogger("creatoros.worker")


def run_worker(*, stop_event: threading.Event | None = None) -> None:
    """Initialize additive schema updates, then serve reminders and render jobs."""
    Base.metadata.create_all(engine)
    _ensure_schema_columns()

    stop_requested = stop_event or threading.Event()
    previous_handlers: dict[int, object] = {}

    def request_stop(_signum, _frame) -> None:
        stop_requested.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[signum] = signal.signal(signum, request_stop)

    scheduler = start_scheduler()
    logger.info("CreatorOS worker started")
    try:
        while not stop_requested.wait(1):
            pass
    finally:
        scheduler.shutdown(wait=True)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        logger.info("CreatorOS worker stopped")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_worker()


if __name__ == "__main__":
    main()
