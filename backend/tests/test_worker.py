import threading

from app import worker


def test_standalone_worker_initializes_schema_and_shuts_down_cleanly(monkeypatch):
    calls = []

    class FakeScheduler:
        def shutdown(self, *, wait):
            calls.append(("shutdown", wait))

    monkeypatch.setattr(worker.Base.metadata, "create_all", lambda _engine: calls.append(("create_all", True)))
    monkeypatch.setattr(worker, "_ensure_schema_columns", lambda: calls.append(("schema_upgrade", True)))
    monkeypatch.setattr(worker, "start_scheduler", lambda: (calls.append(("scheduler_started", True)) or FakeScheduler()))
    stop = threading.Event()
    stop.set()

    worker.run_worker(stop_event=stop)

    assert calls == [
        ("create_all", True),
        ("schema_upgrade", True),
        ("scheduler_started", True),
        ("shutdown", True),
    ]
