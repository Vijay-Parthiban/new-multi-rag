from __future__ import annotations

import os

from redis import Redis
from rq import SimpleWorker, Worker
from rag_shared.config import get_settings
from rag_shared.logging_config import setup_logging


def run() -> None:
    from rag_shared.logs import init_logs
    from rag_shared.metrics import init_metrics
    from rag_shared.tracing import init_tracing

    setup_logging()
    init_tracing()
    init_metrics()
    init_logs()
    settings = get_settings()
    redis_conn = Redis.from_url(settings.redis_url)
    # SimpleWorker avoids os.fork(), which Windows does not have. RQ's CLI worker bypasses
    # this function, so run the worker through this entry point to initialize telemetry.
    worker_class = SimpleWorker if os.name == "nt" else Worker
    worker = worker_class([settings.rq_eval_queue], connection=redis_conn)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    run()
