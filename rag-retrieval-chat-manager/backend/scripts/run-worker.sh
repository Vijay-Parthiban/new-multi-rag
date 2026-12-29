#!/bin/sh
set -e

REDIS_URL="${REDIS_URL:-redis://redis:6379/0}"
QUEUE="${RQ_EVAL_QUEUE:-eval}"
export REDIS_URL RQ_EVAL_QUEUE="$QUEUE"

exec python -m eval_worker.main
