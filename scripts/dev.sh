#!/usr/bin/env bash
# dev.sh — run the app processes on the host, their dependencies in Docker.
#
# The apps hot-reload from source, so an edit to a backend or frontend file takes effect
# without rebuilding an image. The data tier stays in containers, because Postgres, Redis,
# Qdrant, MinIO and OpenSearch are not things you edit while working. Guardrails, like
# the scraper, moved to a host process so source edits take effect without an image build.
#
# Every subcommand runs ONE foreground process. Open a terminal per subcommand so each log
# stays readable and Ctrl-C stops only that process.
#
#   ./scripts/dev.sh deps              start every dependency container
#   ./scripts/dev.sh deps-stop         stop them again
#   ./scripts/dev.sh status            what is up, and whether the host ports answer
#
#   ./scripts/dev.sh ingestion-api     :8007
#   ./scripts/dev.sh ingestion-worker  source sync and fanout jobs
#   ./scripts/dev.sh ingestion-web     :5173
#
#   ./scripts/dev.sh scraper-api       :8000, runs crawler-db-migrate first
#   ./scripts/dev.sh scraper-worker    crawl, scrape and scrape-page queue consumers
#
#   ./scripts/dev.sh retrieval-api     :8001
#   ./scripts/dev.sh retrieval-worker  RAGAS evaluation jobs
#   ./scripts/dev.sh retrieval-web     :5174
#
#   ./scripts/dev.sh guardrails-service  :18000, runs from guardrails-service/ source
#
# The scraper reads `web-scrapper-workspace/.env` and then `.env.local`, which holds the
# localhost values for a host run. It never reads `docker compose` env.
#
# The backends read `.env.local` after `.env`, so no variables are exported here. See
# vijay-docs/two_project_run.md, section 4.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INGESTION="$ROOT/rag-ingestion-manager"
RETRIEVAL="$ROOT/rag-retrieval-chat-manager"
SCRAPER="$ROOT/web-scrapper-workspace"

# The dependency containers. The ingestion compose owns the data tier, so it is the file
# that declares them. `api`, `worker`, `pathway-worker`, `web`, the three scraper services
# and `guardrails-service` are deliberately absent: those are host processes this script
# runs.
DEP_SERVICES=(
  postgres redis qdrant minio opensearch otel-collector
)

# The retrieval project reaches three things inside the ingestion stack (Postgres, Redis,
# Qdrant) and four through host.docker.internal (LiteLLM, OpenSearch, the ingestion API,
# guardrails). On the host all seven are a published port on localhost, so the dependency
# list below is what has to be listening before a host run can work.
HOST_PORTS=(5432 6379 6333 9200 9000 4000 18000 8007)

usage() {
  sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 1
}

require_dir() {
  [ -d "$1" ] || { echo "missing directory: $1" >&2; exit 1; }
}

_DEV_PYTHON=""
detect_python() {
  if [ -n "$_DEV_PYTHON" ]; then
    return 0
  fi
  local candidate
  for candidate in python python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0)' >/dev/null 2>&1; then
      _DEV_PYTHON="$candidate"
      return 0
    fi
  done
  return 1
}

port_up() {
  local port="$1"
  if detect_python; then
    "$_DEV_PYTHON" - "$port" <<'PY' >/dev/null 2>&1
import socket
import sys
sock = socket.socket()
sock.settimeout(0.3)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
  else
    (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null
  fi
}

probe_ports() {
  if detect_python; then
    "$_DEV_PYTHON" - "$@" <<'PY'
import socket
import sys
for value in sys.argv[1:]:
    sock = socket.socket()
    sock.settimeout(0.3)
    try:
        sock.connect(("127.0.0.1", int(value)))
        print(f"{value} up")
    except OSError:
        print(f"{value} down")
    finally:
        sock.close()
PY
  else
    for value in "$@"; do
      if (exec 3<>"/dev/tcp/127.0.0.1/$value") 2>/dev/null; then
        echo "$value up"
      else
        echo "$value down"
      fi
    done
  fi
}

cmd_deps() {
  require_dir "$INGESTION"
  echo "Starting dependency containers from rag-ingestion-manager/docker-compose.yaml"
  ( cd "$INGESTION" && docker compose up -d "${DEP_SERVICES[@]}" )
  if docker ps --format '{{.Names}}' | grep -qx guardrails; then
    echo "Stopping container guardrails; run it on the host with: ./scripts/dev.sh guardrails-service"
    ( cd "$INGESTION" && docker compose stop guardrails-service )
  fi
  echo
  echo "LiteLLM is external to this repository. If chat or embeddings fail, start it from"
  echo "its own directory: cd ~/CursorProjects/docker-services/litellm && docker compose up -d"
  echo "Guardrails runs on the host now: ./scripts/dev.sh guardrails-service"
}

cmd_deps_stop() {
  require_dir "$INGESTION"
  ( cd "$INGESTION" && docker compose stop "${DEP_SERVICES[@]}" )
}

cmd_status() {
  echo "=== containers ==="
  docker ps --format "table {{.Names}}\t{{.Status}}" \
    | grep -E "NAME|rag-ingestion-manager-(postgres|redis|qdrant|minio|opensearch)|guardrails|litellm|^otel" \
    || echo "  none of the dependency containers are running"
  echo
  echo "=== host ports ==="
  probe_ports "${HOST_PORTS[@]}" | while read -r p state; do
    state="${state%$'\r'}"
    if [ "$state" = "up" ]; then
      printf "  %-6s up\n" "$p"
    else
      printf "  %-6s DOWN\n" "$p"
    fi
  done
  echo
  echo "=== the app processes (run these in their own terminals) ==="
  probe_ports 8007 8000 8001 5173 5174 | while read -r p state; do
    state="${state%$'\r'}"
    if [ "$state" = "up" ]; then
      printf "  %-6s up\n" "$p"
    else
      printf "  %-6s not running\n" "$p"
    fi
  done
}

cmd_ingestion_api() {
  require_dir "$INGESTION/backend"
  cd "$INGESTION/backend"
  # The migration is idempotent and cheap, so a host run always starts from the head.
  uv run ingestion-db-migrate
  exec uv run uvicorn apps.api.main:app --host 0.0.0.0 --port 8007 --reload
}

cmd_ingestion_worker() {
  require_dir "$INGESTION/backend"
  cd "$INGESTION/backend"
  # No --reload: this is a queue consumer, so a code change needs a restart. Ctrl-C then
  # run the subcommand again.
  exec uv run python -m apps.worker.main
}

cmd_ingestion_web() {
  require_dir "$INGESTION/frontend"
  cd "$INGESTION/frontend"
  [ -d node_modules ] || npm install
  # `npx vite` cannot spawn on Windows (os error 193). Calling the entry script through
  # node works on every platform.
  exec node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5173
}

cmd_scraper_api() {
  require_dir "$SCRAPER"
  cd "$SCRAPER"
  # The crawler DB migration is idempotent and cheap, so a host run starts from the head.
  uv run crawler-db-migrate
  exec uv run uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
}

cmd_scraper_worker() {
  require_dir "$SCRAPER"
  cd "$SCRAPER"
  # SimpleWorker for the same reason as the retrieval worker: the default worker calls
  # os.fork(), which Windows does not have, so it dies on the first job.
  # The working directory matters. SCRAPE_DATA_DIR is relative, and the API reads the
  # page artifacts this worker writes.
  exec uv run rq worker crawl scrape scrape-page \
    --url redis://localhost:6379/0 \
    --worker-class rq.worker.SimpleWorker
}

cmd_retrieval_api() {
  require_dir "$RETRIEVAL/backend"
  cd "$RETRIEVAL/backend"
  echo "[retrieval-api] Applying database migrations..."
  uv run rag-db-migrate
  if port_up 8001; then
    echo "[retrieval-api] Port 8001 is already in use. Stop the existing API process first." >&2
    exit 1
  fi
  echo "[retrieval-api] Migrations complete. Starting uvicorn on http://localhost:8001 (startup import can take 30-60s on Windows)..."
  exec uv run uvicorn rag_api.main:app --host 0.0.0.0 --port 8001 --reload
}

cmd_retrieval_worker() {
  require_dir "$RETRIEVAL/backend"
  cd "$RETRIEVAL/backend"
  # `SimpleWorker` is required on Windows: the default worker calls os.fork(), which
  # Windows does not have, and the process dies the moment a job arrives.
  exec uv run rq worker eval \
    --url redis://localhost:6379/0 \
    --worker-class rq.worker.SimpleWorker
}

cmd_retrieval_web() {
  require_dir "$RETRIEVAL/frontend"
  cd "$RETRIEVAL/frontend"
  [ -d node_modules ] || npm install
  exec node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5174
}

cmd_guardrails_service() {
  local service_dir="$ROOT/guardrails-service"
  require_dir "$service_dir"
  if port_up 18000; then
    echo "[guardrails-service] Port 18000 is already in use. Stop the container or process first." >&2
    exit 1
  fi
  cd "$service_dir"
  # Sync from the standalone pyproject; no Docker image is built. --inexact keeps the
  # spaCy model package installed by prepare_local.py in the same venv.
  uv sync --python 3.12 --inexact
  # The container env file points at host.docker.internal; on the host LiteLLM is localhost.
  # Parse KEY=VALUE lines instead of sourcing: the file uses CRLF line endings.
  if [ -f "$INGESTION/.env.guardrails" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      line="${line%$'\r'}"
      case "$line" in ''|'#'*) continue ;; esac
      key="${line%%=*}"
      value="${line#*=}"
      export "$key=$value"
    done < "$INGESTION/.env.guardrails"
  fi
  LITELLM_BASE_URL="${LITELLM_BASE_URL:-http://localhost:4000}"
  LITELLM_BASE_URL="${LITELLM_BASE_URL//host.docker.internal/localhost}"
  export LITELLM_BASE_URL
  export OTEL_SDK_DISABLED=true
  uv run --no-sync --python 3.12 python prepare_local.py
  echo "[guardrails-service] Starting uvicorn on http://localhost:18000"
  exec uv run --no-sync --python 3.12 uvicorn server:app --host 0.0.0.0 --port 18000 --reload
}

case "${1:-}" in
  deps)              cmd_deps ;;
  deps-stop)         cmd_deps_stop ;;
  status)            cmd_status ;;
  ingestion-api)     cmd_ingestion_api ;;
  ingestion-worker)  cmd_ingestion_worker ;;
  ingestion-web)     cmd_ingestion_web ;;
  scraper-api)       cmd_scraper_api ;;
  scraper-worker)    cmd_scraper_worker ;;
  retrieval-api)     cmd_retrieval_api ;;
  retrieval-worker)  cmd_retrieval_worker ;;
  retrieval-web)     cmd_retrieval_web ;;
  guardrails-service) cmd_guardrails_service ;;
  *)                 usage ;;
esac
