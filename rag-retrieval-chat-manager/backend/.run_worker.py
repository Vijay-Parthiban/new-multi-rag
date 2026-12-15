"""Dev helper: run the RQ eval worker with the workspace venv and host env.

`dev.sh retrieval-worker` is the normal entrypoint, but it runs `uv run rq` in a terminal
whose stdout can stall. This launcher is what a supervised process starts instead: the venv
interpreter, the same worker class, and its output goes to the supervisor's log file.
"""

import sys

from rq.cli import main

sys.argv = [
    "rq",
    "worker",
    "eval",
    "--url",
    "redis://localhost:6379/0",
    "--worker-class",
    "rq.worker.SimpleWorker",
]
main()
