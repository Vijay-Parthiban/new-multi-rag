from __future__ import annotations

from eval_worker import main


class WorkerStub:
    instances: list["WorkerStub"] = []

    def __init__(self, queues, connection) -> None:
        self.queues = queues
        self.connection = connection
        self.worked = False
        WorkerStub.instances.append(self)

    def work(self, *, with_scheduler: bool) -> None:
        self.worked = with_scheduler is False


def test_run_initializes_telemetry_and_uses_simple_worker_on_windows(monkeypatch):
    events: list[str] = []

    monkeypatch.setattr("rag_shared.tracing.init_tracing", lambda: events.append("tracing"))
    monkeypatch.setattr("rag_shared.metrics.init_metrics", lambda: events.append("metrics"))
    monkeypatch.setattr("rag_shared.logs.init_logs", lambda: events.append("logs"))
    monkeypatch.setattr(
        "eval_worker.main.setup_logging", lambda: events.append("logging")
    )
    monkeypatch.setattr(
        "eval_worker.main.get_settings",
        lambda: type(
            "Settings",
            (),
            {"redis_url": "redis://localhost:6379/0", "rq_eval_queue": "eval"},
        )(),
    )
    monkeypatch.setattr(main.Redis, "from_url", lambda url: f"redis:{url}")
    monkeypatch.setattr("eval_worker.main.Worker", type("DefaultWorker", (), {}))
    monkeypatch.setattr("eval_worker.main.SimpleWorker", WorkerStub)
    monkeypatch.setattr(main.os, "name", "nt")
    WorkerStub.instances.clear()

    main.run()

    assert events == ["logging", "tracing", "metrics", "logs"]
    assert len(WorkerStub.instances) == 1
    worker = WorkerStub.instances[0]
    assert worker.queues == ["eval"]
    assert worker.connection == "redis:redis://localhost:6379/0"
    assert worker.worked is True


def test_run_uses_default_worker_off_windows(monkeypatch):
    used: list[object] = []

    monkeypatch.setattr("rag_shared.tracing.init_tracing", lambda: None)
    monkeypatch.setattr("rag_shared.metrics.init_metrics", lambda: None)
    monkeypatch.setattr("rag_shared.logs.init_logs", lambda: None)
    monkeypatch.setattr("eval_worker.main.setup_logging", lambda: None)
    monkeypatch.setattr(
        "eval_worker.main.get_settings",
        lambda: type(
            "Settings",
            (),
            {"redis_url": "redis://localhost:6379/0", "rq_eval_queue": "eval"},
        )(),
    )
    monkeypatch.setattr(main.Redis, "from_url", lambda url: "conn")
    monkeypatch.setattr(
        "eval_worker.main.Worker",
        type("DefaultWorker", (), {"__init__": lambda self, *a, **k: used.append("worker")}),
    )
    monkeypatch.setattr(
        "eval_worker.main.SimpleWorker",
        type("SimpleWorker", (), {"__init__": lambda self, *a, **k: used.append("simple")}),
    )
    monkeypatch.setattr(main.os, "name", "posix")

    # DefaultWorker has no work() yet; install it on the class before run.
    main.Worker.work = lambda self, *, with_scheduler: None
    main.run()

    assert used == ["worker"]
