# 12 — Deployment and Operations

This document is the operator's view of the platform: what runs where, in which order it starts, every setting each process reads, and how each dependency fails.

## 1. Topology

Two backends, two frontends, one shared data tier. The ingestion project owns the data tier; the retrieval project is a pure consumer. The guardrails service and the scraper are separate applications; LiteLLM is external to this repository.

| Unit | Runs as | Host port | Owns |
|---|---|---|---|
| Ingestion API | host process or container `api` | 8007 | Sources, products, profiles, fanout triggers |
| Ingestion worker | host process or container `worker` | — | Sync, file-manager, pipeline and webscrape jobs |
| Ingestion pathway worker | host process or container `pathway-worker` | — | Pathway and knowledge pollers |
| Ingestion web | host process or container `web` | 5173 | React UI |
| Retrieval API | host process or container `rag-api` | 8001 | Chat, assistants, guardrails, evaluation, datasets |
| Retrieval eval worker | host process or container `eval-worker` | — | RAGAS metrics, offline runs, guard evaluation, synthesis |
| Retrieval web | host process or container `web` | 5174 | React UI |
| Guardrails service | host process from source, or container `guardrails-service` | 18000 | NeMo rails + Guardrails AI validators |
| Web scraper API/worker | host process, or `scraper` profile | 8000 | Crawl, scrape, page render |
| LiteLLM proxy | external container | 4000 | Every chat, embedding, rerank and judge call |
| Postgres, Redis, Qdrant, MinIO, OpenSearch, OTel collector | containers | see §4 | The shared data tier and telemetry |
| Grafana dashboards/alerts | host script `otel/grafana/apply.py` | — | Idempotently provisions dashboards and alert rules to an existing Grafana stack; not a runtime service |

The ingestion compose is the only file that declares infrastructure. The retrieval compose declares four services (`migrate`, `rag-api`, `eval-worker`, `web`) and joins the external network `rag-shared`.

## 2. Compose services and roles

`rag-ingestion-manager/docker-compose.yaml` declares 18 services:

| Group | Services | Role |
|---|---|---|
| Application | `migrate`, `api`, `worker`, `pathway-worker`, `web` | The ingestion project's own code. `migrate` exits `0`. |
| Data tier | `postgres`, `redis`, `qdrant`, `minio`, `opensearch`, `otel-collector` | Storage, queues, search, telemetry. Both projects read these. |
| Guardrails | `guardrails-service` | Built from `../guardrails-service`; publishes 18000. |
| Scraper (profile `scraper`) | `scraper-api`, `scraper-worker`, `scraper-migrate` | Container fallback for a deployment with no host checkout. |
| Unused (profile `extras`) | `neo4j`, `nifi`, `opensearch-dashboards` | Declared, not needed by any current path. |

`rag-retrieval-chat-manager/backend/docker-compose.yaml` declares four: `migrate`, `rag-api`, `eval-worker`, `web`. It owns no state; it reaches Postgres, Redis and Qdrant by service name over `rag-shared`, and everything else through `host.docker.internal`. The build contexts are the repository root because both Dockerfiles copy `shared-libs` and `shared-contracts`; compose builds one image per service, not per Dockerfile, so `api`, `migrate`, `worker` and `pathway-worker` become four images and must be rebuilt together.

## 3. External containers

Two services are not declared here: `litellm` on 4000 (the only model gateway; it requires `Authorization: Bearer sk-bot` unless the key changed) and `litellm_db` on 5433 (LiteLLM's own keys and spend). Start them from their own compose directory first. Qdrant is **not** external: one instance on 6333 holds `scrape_embeddings` and every `kp_*` collection. Arize AX, Langfuse and Grafana Cloud are optional external observability backends reached by the collector; their endpoints and credentials live in gitignored `otel/.env`. Phoenix Cloud is retired and is no longer an active Docker collector exporter.

## 4. Port map

| Port | Service | Notes |
|---|---|---|
| 8007 | Ingestion API | `GET /health` |
| 8001 | Retrieval API | `GET /health` |
| 5173 / 5174 | Ingestion / retrieval web | Open `127.0.0.1`, not `localhost` |
| 8000 | Scraper API | Only with `scraper` profile or host run |
| 18000 | Guardrails service | `GET /health-check`, `GET /catalog` |
| 4000 | LiteLLM | `GET /v1/model/info` with a bearer key |
| 5432 / 5433 | Postgres / LiteLLM DB | Databases `rag`, `ingestion`, `crawler` |
| 6379 | Redis | Queues and session memory |
| 6333 | Qdrant | Header `api-key: qdrant` |
| 9000 / 9001, 9200 / 9600 | MinIO API/console, OpenSearch REST/performance | Root `minioadmin` / `minioadmin`; OpenSearch single node, security disabled |
| 4317 / 4318 | OTel collector gRPC / HTTP | OTLP receivers |

## 5. Start order

LiteLLM and its database → infrastructure (`postgres redis qdrant minio opensearch otel-collector`) → guardrails service and the scraper → roles and both migrations → ingestion API, workers, frontend → retrieval API, eval worker, frontend. The retrieval service answers `503` on assistant routes while the ingestion API is down, because it resolves a pipeline by slug through `:8007`.

## 6. `scripts/dev.sh`

One foreground process per invocation. Read `.env` then `.env.local`; nothing is exported by the script.

| Subcommand | Process | Port / behaviour |
|---|---|---|
| `deps` | `docker compose up -d` for `postgres redis qdrant minio opensearch otel-collector` | Starts the data tier; stops a legacy `guardrails` container |
| `deps-stop` | `docker compose stop` for the same list | Keeps volumes |
| `status` | `docker ps` plus a TCP probe of 5432, 6379, 6333, 9200, 9000, 4000, 18000, 8007, then 8007, 8000, 8001, 5173, 5174 | Human-readable table |
| `ingestion-api` | `uv run ingestion-db-migrate`, then uvicorn on 8007 `--reload` | Migration runs first |
| `guardrails-service` | `uv sync --python 3.12 --inexact`, local env prep, then uvicorn on 18000 `--reload` | Runs from source; no image build |
| `ingestion-worker` | `uv run python -m apps.worker.main` | No reload |
| `ingestion-web` | `node node_modules/vite/bin/vite.js --port 5173` | Hot reload |
| `scraper-api` | `uv run crawler-db-migrate`, then uvicorn on 8000 `--reload` | Port 8000 must be free |
| `scraper-worker` | `rq worker crawl scrape scrape-page --worker-class rq.worker.SimpleWorker` | Shared working directory |
| `retrieval-api` | `uv run rag-db-migrate`, then uvicorn on 8001 `--reload` | Migration runs first |
| `retrieval-worker` | `python -m eval_worker.main` | Exactly one; initializes telemetry |
| `retrieval-web` | `node node_modules/vite/bin/vite.js --port 5174` | Hot reload |

On Windows run `sh scripts/dev.sh`, never `bash scripts/dev.sh`: `bash` resolves to the WSL launcher, which has no Docker and no `uv`.

## 7. The `uv sync` rule

| Project | Command |
|---|---|
| Retrieval backend | `uv sync --all-packages --python 3.12` — the root project has no dependencies, and `ragas` 0.4 needs Python ≤ 3.13 |
| Ingestion backend, scraper | `uv sync --all-packages` (scraper also runs `uv run playwright install chromium` once) |

A plain `uv sync` installs the root project only and leaves every workspace member missing.

## 8. Migrations

| Project | Host command | Container | Head today |
|---|---|---|---|
| Ingestion | `uv run ingestion-db-migrate` | `migrate` service | `021_structured_strategy` |
| Retrieval | `uv run rag-db-migrate` | `migrate` service | `022_guardrails_dataset_versions` |

Both wrappers run `alembic upgrade head`. Retrieval needs `016` for `guardrails_eval_runs.mode` and `pipeline_slug`, `017` for `golden_dataset_items.reference_contexts`, `018` for prompt libraries, `019` for Core/strategy dataset profiles, `020` for guard libraries, `021` for archive timestamps and `022` for guardrails dataset profiles/versions and upload columns. Ingestion `020`/`021` add the `adaptive`/`structured` strategy enums. Do not run a host migration and then start a stale container: the image does not contain the new revision and the stack refuses to start. A migration written after the last build needs `--build` for every service sharing the Dockerfile.

## 9. Settings matrix

### 9.1 Ingestion backend (`src/shared/config/settings.py`)

Reads `backend/.env` then `backend/.env.local`; a real environment variable wins. The compose services read `rag-ingestion-manager/.env` instead.

| Setting(s) | Default(s) / deployment |
|---|---|
| `database_url` | `postgresql://ingestion:ingestion@localhost:5432/ingestion`; compose `postgres:5432/ingestion` |
| `redis_url`, `file_manager_queue`, `pipeline_queue`, `sync_queue` | `redis://localhost:6379/0`, `file_manager:jobs`, `ingestion:pipeline:jobs`, `ingestion:sync:jobs`; compose `redis` |
| `storage_path`, `chunk_size_bytes` | `./storage` (`/app/storage` in compose), `5242880` |
| `qdrant_url`, `qdrant_api_key`, `qdrant_collection`, `qdrant_kp_url` | `http://localhost:6333` (compose `qdrant`), `qdrant`, `scrape_embeddings`, `""` falls back to `qdrant_url` |
| `litellm_base_url`, `openai_api_key` | `http://host.docker.internal:4000`, `sk-bot` |
| `embedding_model`, `multimodal_embedding_model` | **`nvidia-embed-nemo3.5-1B-multimodal` (2048)** for both; `.env` still names `nvidia-embed-textonly` / `nvidia-embed-multimodal`, both EOL |
| `sparse_embedding_model`, `embed_workers` | `Qdrant/bm25`, `4` |
| `sync_cron_year/month/day/week/dow`, `sync_cron_hour`, `sync_cron_minute`, `sync_cron_second` | `*`, `*/4`, `0`, `0` |
| `minio_endpoint`, `minio_access_key`, `minio_secret_key`, `minio_use_ssl`, `minio_bucket_prefix`, `minio_region` | `minio:9000`, `minioadmin`, `minioadmin`, `"false"`, `source`, `us-east-1` |
| `scraper_api_url`, `scraper_api_key`, `api_key` | `http://localhost:8000` (compose `scraper-api:8000`), `""`, `""` (auth off) |
| `webscrape_poll_seconds`, `webscrape_job_timeout_seconds`, `webscrape_max_seeds`, `webscrape_reconcile_minutes`, `webscrape_queue` | `5`, `1800`, `50`, `10`, `ingestion:webscrape:jobs` |
| `opensearch_url`, `opensearch_username`, `opensearch_password` | `http://opensearch:9200` (host `localhost:9200`), `""`, `""` |
| `neo4j_bolt_uri`, `neo4j_http_url`, `neo4j_user`, `neo4j_password`, `neo4j_auth_disabled` | `bolt://neo4j:7687`, `http://neo4j:7474`, `neo4j`, `password`, `True`; unused |
| `caption_model`, `summary_model` | `og-muse-ember-1.1-vision`, `og-muse-ember-1.1` (RAPTOR summaries) |
| `retrieval_service_url`, `retrieval_api_key` | `http://127.0.0.1:8001`, `""` (used when ingestion calls the retrieval service) |

### 9.2 Retrieval backend (`rag_shared/config.py`)

Reads `backend/.env` then `backend/.env.local`. `.env` holds container hostnames; `.env.local` is required for a host run.

| Setting(s) | Default(s) / deployment |
|---|---|
| `docker_network`, `database_url`, `redis_url` | `rag-shared`, `postgresql+psycopg://crawler:crawler@postgres:5432/rag` (host `localhost:5432/rag`), `redis://redis:6379/0` (host `localhost:6379/0`) |
| `rq_default_timeout`, `rq_eval_queue` | `3600`, `eval` |
| `qdrant_url`, `qdrant_api_key`, `qdrant_collection`, `qdrant_kp_url` | `http://qdrant:6333` (host `localhost:6333`), `qdrant`, `scrape_embeddings`, `""` falls back to `qdrant_url` |
| `opensearch_url`, `opensearch_username`, `opensearch_password` | `http://localhost:9200`, `""`, `""` |
| `ingestion_service_url`, `ingestion_database_url` | `http://127.0.0.1:8007` (container `host.docker.internal:8007`), `postgresql://ingestion:ingestion@localhost:5432/ingestion` |
| `ingestion_cache_ttl_s`, `ingestion_http_timeout_s` | `5.0`, `15.0` (pipeline-by-slug lookup uses 10 s); metadata cache TTL 0 disables it; retrieval result cache uses the same Redis and fails open |
| `guardrails_url`, `guardrails_timeout_s`, `guardrails_golden_dataset_path` | `http://localhost:18000`, `90.0` (`.env` `90.0`), `../../golden/guardrails-dataset.json` |
| `pipeline_base_url`, `rag_api_key` | `http://127.0.0.1:8001`, `""` |
| `litellm_base_url`, `openai_api_key` | `http://host.docker.internal:4000` (host `localhost:4000`), `sk-bot` |
| `embedding_model` | **`nvidia-embed-nemo3.5-1B-multimodal` (2048)** code default and in `backend/.env.example`; a local `.env` override that names the retired `nvidia-embed-textonly` must be updated |
| `sparse_embedding_model`, `default_retrieval_mode`, `retrieve_limit` | `Qdrant/bm25`, `hybrid`, `20` |
| `reranker_enabled`, `reranker_model`, `rerank_top_k` | `True`, `nvidia-nemotron-3.5-rerank-8b` (live proxy alias; `.env.example` and `backend/.env` match), `5` |
| `relevance_threshold` | `0.5` |
| `chat_model`, `vision_model`, `fusion_model` | `og-muse-ember-1.1`, `og-muse-ember-1.1-vision`, `og-muse-ember-1.1`; `.env.example` and the current `.env` match; a pipeline may override |
| `chat_max_tokens`, `chat_temperature` | `8192`, `0.2` |
| `ragas_judge_model`, `ragas_embedding_model`, `ragas_context_entity_recall_enabled`, `ragas_deep_judge_enabled`, `eval_row_concurrency` | `og-muse-ember-1.1`, `collab-embeddinggemma-2`, `False`, `False`, `4` (per-row judge client; lower only when the proxy cannot hold concurrent judge prompts); `backend/.env.example` sets `EVAL_ROW_CONCURRENCY=2` as an override |
| `prompt_git_root`, `prompt_git_author_name`, `prompt_git_author_email`, `prompt_template_max_bytes` | `data/prompt-repos` (bare Git repos shared by prompt and guard libraries), `RAG Platform`, `rag-platform@local`, `65536` |
| `ragas_enabled`, `chat_metrics_async`, `eval_worker_concurrency`, `eval_default_k` | `True`, `True`, `2`, `5` |
| `minio_endpoint`, `minio_access_key`, `minio_secret_key`, `minio_use_ssl`, `dataset_fabric_bucket` | `localhost:9000`, `minioadmin`, `minioadmin`, `False`, `dataset-fabric` |
| `api_host`, `api_port`, `api_key` | `0.0.0.0`, `8001`, `""` (auth off; `/health` public) |
| `otel_tracing_enabled`, `otel_service_name` | `True` (must stay true for real runs), `rag-platform` (`.env.example` `rag-api`; compose sets `rag-api` for the API and `eval-worker` for the worker) |
| `otel_exporter_otlp_endpoint`, `otel_console_export` | `http://otel:4318` (host `localhost:4318`), `False` |
| `otel_metrics_enabled`, `otel_logs_enabled` | `True`, `True`; each disables its OTLP signal independently and silently |

### 9.3 Guardrails service (`guardrails-service/config.py`, read from `.env.guardrails`)

| Setting | Default / deployment |
|---|---|
| `LITELLM_BASE_URL`, `LLM_API_KEY` | `http://host.docker.internal:4000`, `sk-bot` (falls back to `OPENAI_API_KEY`) |
| `GUARDRAIL_LLM_MODEL`, `GUARDRAIL_LLM_MAX_TOKENS`, `GUARDRAIL_LLM_TIMEOUT_S` | `og-muse-ember-1.1`, `4096`, `30`; `.env.guardrails` sets `og-muse-ember-1.1`, `4096`, `30`; retrieval client timeout is 90 s |
| `HF_TOKEN` | none; a dummy value is enough because Hub packages are installed at build time |

### 9.4 OTel collector (`otel/.env`)

| Setting(s) | Purpose |
|---|---|
| `OTEL_LOG_LEVEL`, `OTEL_DEBUG_VERBOSITY` | Collector log level; `basic` logs accepted spans |
| `OTEL_DEPLOYMENT_ENVIRONMENT`, `OTEL_SERVICE_NAMESPACE` | Resource attributes on every span |
| `ARIZE_OTLP_ENDPOINT`, `ARIZE_API_KEY`, `ARIZE_SPACE_ID` | Active Arize AX OTLP/gRPC endpoint, API key and space id; the exporter sends `authorization` and `arize-space-id` |
| `ARIZE_MODEL_ID`, `ARIZE_PROJECT_NAME` | Backend tracing (`backend/.env`) sets the `model_id`/`arize.project.name` resource attributes; the collector maps `ARIZE_PROJECT_NAME` to `openinference.project.name` for the Arize project |
| `LANGFUSE_OTLP_ENDPOINT`, `LANGFUSE_AUTH_HEADER` | Langfuse OTLP/HTTP endpoint and `Basic base64(public:secret)` |
| `FEEDBACK_OTLP_ENDPOINT`, `FEEDBACK_API_KEY` | rag-api trace receiver (`POST /otlp/v1/traces`); default `http://host.docker.internal:8001/otlp` |
| `GRAFANA_OTLP_ENDPOINT`, `GRAFANA_AUTH_HEADER` | Active Grafana Cloud OTLP gateway base URL (`/otlp`) and `Basic <base64(instanceId:token)>` header; used by `traces/grafana`, `metrics` and `logs` |
| `PHOENIX_*` | Legacy Phoenix Cloud/self-hosted variables; Phoenix Cloud is retired and the Docker collector does not reference these keys |

Grafana dashboard/alert provisioning uses shell variables `GRAFANA_URL` and `GRAFANA_API_TOKEN` (a service-account token with dashboards/folders/alert.rules write and datasources read) with `python otel/grafana/apply.py`; see `otel/grafana/README.md` for `--dry-run`, `--only dashboards|alerts`, datasource UID overrides and the optional `GRAFANA_ALERT_WEBHOOK_URL`. A `glc_…` grafana.com Cloud API key is rejected by the stack API. Collector credentials live in gitignored `otel/.env`; root `.env.grafana` is also gitignored.

### 9.5 Frontend

| Variable(s) | Frontend | Default in `src/api.ts` |
|---|---|---|
| `VITE_API_URL` | both | retrieval `http://127.0.0.1:8007`; ingestion `""` (same origin) |
| `VITE_RAG_API_URL`, `VITE_SCRAPER_URL` | both / ingestion | `http://127.0.0.1:8001` / `http://127.0.0.1:8000` |
| `VITE_KEYCLOAK_ENABLED`, `VITE_KEYCLOAK_URL`, `VITE_KEYCLOAK_REALM`, `VITE_KEYCLOAK_CLIENT_ID` | both | `true` / `http://localhost:8081` / `multi-rag` / `rag-web` |
| `VITE_LANGFUSE_TRACES_URL`, `VITE_PHOENIX_URL` | both / retrieval | Langfuse project trace URL / legacy "Open Phoenix" button URL; its default `https://app.phoenix.arize.com` is retired, so point it at Arize AX (or the desired trace UI) when configuring the deployment |

`VITE_API_URL` and `VITE_RAG_API_URL` are not interchangeable. Vite reads them at dev-server start, so set them in `environment:` or the shell, not at build time.

## 10. MinIO bucket rules

| Bucket / prefix | Created by | Rule |
|---|---|---|
| `source-<name>-<id8>` | Ingestion, on source create | One bucket per source, derived from `minio_bucket_prefix`. Delete source → empty and remove the bucket. |
| `local-<folder>` | Ingestion, legacy local source | Filesystem, not MinIO |
| `_pages/` prefix | Ingestion fanout | Rendered page images inside the source bucket; never a separate bucket |
| `dataset-fabric` | Retrieval eval-core, on first dataset write | Every uploaded, synthetic and validator dataset. Key `datasets/<kp>/<profile>/v<n>/<kind>/<file>` |

Never write a dataset into a source bucket: the ingestion service lists a product bucket whole, so the file would be parsed, chunked and fanned out. No source lists `dataset-fabric`.

## 11. Worker rules

| Worker | Queues | Rule |
|---|---|---|
| Ingestion worker | `file_manager:jobs`, `ingestion:pipeline:jobs`, `ingestion:sync:jobs`, `ingestion:webscrape:jobs` | One worker process per deployment; no hot reload; restart to pick up code |
| Ingestion pathway worker | Pathway/knowledge pollers | Same |
| Retrieval eval worker | `eval` | Exactly one. Several workers with different code versions produce inconsistent numbers. Start with `python -m eval_worker.main`: it initializes tracing, metrics and logs and selects `SimpleWorker` on Windows; the `rq worker` CLI bypasses telemetry. Drain stdout to a file or supervisor (a stalled pipe can block a run); `eval_row_concurrency` defaults to 4; restart after `eval_core` changes. |
| Scraper worker | `crawl`, `scrape`, `scrape-page` | `SimpleWorker` on Windows; API and worker must share a working directory because `SCRAPE_DATA_DIR` is relative |

Windows has no `os.fork()`. The default RQ worker dies on the first job; the eval worker's `python -m eval_worker.main` entry point selects `SimpleWorker` itself, while the scraper worker CLI still needs `--worker-class rq.worker.SimpleWorker`.

## 12. Observability

The retrieval API and the eval worker initialise OTLP/HTTP exporters to the collector on 4318 (`rag_shared.tracing.init_tracing`, `rag_shared.metrics.init_metrics`, `rag_shared.logs.init_logs`). `rag_api.main` does this in its lifespan; the eval worker does it in `eval_worker.main:run`, so start it with `python -m eval_worker.main`, not the `rq worker` CLI. The ingestion backend does not export OTLP. Each app exports three signals:

- **Traces**: `rag.*` spans for turns/sessions/metrics and `chat <model>` CLIENT spans emitted by `rag_shared.genai.llm_span` for text completions (GenAI attributes and `gen_ai.client.*` metrics). `HTTPXClientInstrumentor` nests downstream calls.
- **Metrics**: `rag.chat.duration`, `rag.stage.duration`, `rag.chat.chunks`, `rag.llm.errors`, `rag.guardrail.blocks`, `eval.row.duration`, `eval.run.duration`, `eval.rows.failed`, `eval.judge.failures`, `gen_ai.client.operation.duration` and `gen_ai.client.token.usage`; labels stay low-cardinality (no query/session/chunk ids).
- **Logs**: root logger lines via an OTLP handler that stamps trace/span ids; a filter redacts bearer tokens and credential pairs and truncates messages over 8000 characters. Prompts and answers are not logged as a rule. `OTEL_TRACING_ENABLED`, `OTEL_METRICS_ENABLED` and `OTEL_LOGS_ENABLED` each gate a signal independently.

The collector (`otel/otel-collector-config.yaml`) applies `memory_limiter`, resource attributes and `batch`, then fans out:

- `traces` → `debug`, Arize AX (OTLP/gRPC), Langfuse (full spans).
- `traces/grafana` → `attributes/redact` deletes `input.value`, `output.value`, `langfuse.trace.input`, `langfuse.trace.output`, `langfuse.observation.input`, `langfuse.observation.output`, `openinference.span.kind`, `rag.session.transcript`, `eval.effective_query`, `latency.effective_query`, `langfuse.observation.metadata.effective_query` and `eval.raw_ragas` → Grafana Cloud. Grafana shows latency, token counts, scores and metadata, never prompt or answer text.
- `traces/feedback` → `filter/rag_turns` keeps only spans named `rag.chat` and `rag.chat.stream` → rag-api `POST /otlp/v1/traces`.
- `metrics` and `logs` → `debug`, Grafana Cloud.

Arize AX takes OTLP/gRPC authenticated with `ARIZE_API_KEY` and `ARIZE_SPACE_ID`; its span resource carries `openinference.project.name` from `ARIZE_PROJECT_NAME`. Langfuse accepts OTLP/HTTP only, never gRPC. Grafana Cloud takes the redacted trace copy plus metrics and logs through one `otlp_http/grafana` exporter; a missing `GRAFANA_OTLP_ENDPOINT`/`GRAFANA_AUTH_HEADER` breaks that exporter, not the app. Phoenix Cloud is retired; the native host launcher derives the current Docker config and therefore uses the same active exporters.

Trace modes: `normalize_trace_mode` maps anything other than `test` to `prod`. The turn spans carry `deployment.environment` and `rag.trace_mode`, plus tags from `turn_tags` (test tag and session-memory tag). A `test` turn and a `prod` turn are separated in the trace backends by these attributes.

Tracing/metrics/log export is silent when disabled or when the endpoint is unreachable; nothing logs an error and no request fails. On a host run the endpoint must be `http://localhost:4318`, not `http://otel:4318`.

**Grafana dashboards and alerts.** `otel/grafana/` holds versioned dashboards and alert rules, applied against the Grafana HTTP API by `apply.py`:

| Asset | UID / group | Contents |
|---|---|---|
| `dashboards/rag-platform-overview.json` | `rag-platform-overview` | turns/s, turn and stage p95, chunks, LLM errors, guardrail blocks, trace-mode split, recent error logs, trace drill-down |
| `dashboards/genai-llm.json` | `rag-genai-llm` | tokens/s by model/type, completion p50/p95, calls/s, failures by `error.type`, avg input/output tokens, empty completions |
| `dashboards/offline-evaluation.json` | `rag-offline-evaluation` | eval runs and failed rows, row/run p50/p95, judge failures by metric/reason |
| `dashboards/traces.json` | `rag-traces` | Tempo TraceQL tables for recent/chat/LLM/test/prod/slow traces and async pipeline metrics spans; redaction legend |
| `alerts/rules.json` | rule group `rag-platform` | 7 rules: chat p95 warning/critical, LLM error spike, guardrail block spike, GenAI p95, failed eval rows, eval judge failures |

The metric dashboards use per-series delta queries (`clamp_min((metric - (metric offset ...)) or metric, 0)`) so the first exported sample counts, including after a process restart; per-second charts use a 1-minute delta divided by 60. Datasources are discovered from `/api/datasources` (Prometheus/Mimir required, Loki optional, Tempo required for the Traces panels; overrides `GRAFANA_PROM_DS_UID`, `GRAFANA_LOKI_DS_UID`, `GRAFANA_TEMPO_DS_UID`). Alert rules use the same delta pattern and default `noDataState: OK`, because idle traffic is not an incident; counter rules also have an `or vector(0)` fallback. Run `python otel/grafana/apply.py --dry-run` to validate files offline, `--only dashboards` or `--only alerts` to apply one group. Optional `GRAFANA_ALERT_WEBHOOK_URL` creates a contact point; notification policies are attached in Grafana. Dashboard upserts use `overwrite: true`; `X-Disable-Provenance` is sent for alert rules and contact points, not for dashboard upserts.

## 13. Health checks

| Target | Check | Expected |
|---|---|---|
| Ingestion and retrieval APIs | `curl -s http://127.0.0.1:8007/health`, `:8001/health` | `{"status":"ok"}` both |
| Guardrails | `curl -s http://127.0.0.1:18000/health-check`; `/catalog` | `{"status":"ok"}`; the installed guards |
| LiteLLM | `curl -s -H 'Authorization: Bearer sk-bot' http://localhost:4000/v1/model/info` | Served models |
| Qdrant, OpenSearch | `curl -s -H 'api-key: qdrant' http://localhost:6333/collections`; `curl -s http://localhost:9200/_cluster/health` | Collections (`401` without header); status green/yellow |
| MinIO, Postgres, Redis | `/minio/health/live`; `pg_isready -U ingestion -d ingestion`; `redis-cli ping` | `200`; accepting; `PONG` |
| All host processes | `sh scripts/dev.sh status` | Containers up, listed ports open |
| Grafana assets | `python otel/grafana/apply.py --dry-run` | Validates dashboard and alert JSON offline; apply needs `GRAFANA_URL` + a service-account `GRAFANA_API_TOKEN` and a Prometheus/Mimir datasource |

The retrieval container probe `scripts/check_deps.py` reads the resolved `Settings` and connects for real; a `401` from LiteLLM counts as reachable.

## 14. Backup and reset

| Store | Backup | Reset |
|---|---|---|
| Postgres | `pg_dump` each of `rag`, `ingestion`, `crawler` | Drop and recreate, then migrate |
| MinIO, Qdrant, OpenSearch | `mc mirror` the source buckets and `dataset-fabric`; Qdrant snapshots; OpenSearch snapshots | Remove buckets or delete `kp_*` collections/indexes, then re-sync |

`docker compose down` keeps named volumes (`pg_data`, `minio_data`, `qdrant_data`, `opensearch_data`, `file_storage`). `down -v` erases them. After an empty volume, `docker/postgres/init-crawler-db.sql` runs once and creates `rag` and `crawler`; `vector` is created by the fanout on first use. `rag-shared` is external and must be created once with `docker network create rag-shared`.

## 15. Failure modes

| Failure | Symptom | Detection | Response |
|---|---|---|---|
| Embedding model EOL | `Invalid model name`, or a Qdrant dimension error (`expected 384, got 2048`) when a fallback model is used | LiteLLM model list; fanout error | Set `EMBEDDING_MODEL` and `MULTIMODAL_EMBEDDING_MODEL` to `nvidia-embed-nemo3.5-1B-multimodal` (2048). Check any local `.env` override; a collection built with another size needs a new product or a rebuild. |
| Retired rerank alias | Chat rerank fails with a proxy 4xx; offline run creation replaces a retired alias from `/v1/model/info` and stores `rerank_model_replaced`, failing only if the fallback is unreachable | `RERANKER_ENABLED`, `RERANKER_MODEL`, run config | Use the live default `nvidia-nemotron-3.5-rerank-8b` or disable rerank; inspect `rerank_model_replaced` on the run |
| Proxy quota / judge failure | A wave of `500`/`503`; chat and metrics fail together; guard judge times out; judge metrics are skipped with `judge_timeout`/`judge_error` and counted in `judge_failures` / `judge_error_rate` | LiteLLM logs; metrics stay `pending`; Offline Evaluation KPI header shows judge failures | Wait for the quota to reset or switch chat/judge models; lower `eval_row_concurrency` (default 4) if concurrent judge calls overload the proxy; keep the judge-free `nonllm_context_*` pair |
| Structured RAG query failure | Structured answer returns `I could not query the structured data...`; route `structured_error` | Chat trace latency `structured_*`; generated SQL is rejected or DB error | Check product schema tables/`_structured_tables`, confirm the chat model returned a read-only SELECT, and verify `relational_pgvector` synced the files |
| Grafana exporter / token | Collector logs retry errors; dashboards/alerts are not updated on apply; app requests are unaffected | Collector log; `apply.py` output; failure alert rules | Fix `GRAFANA_OTLP_ENDPOINT`/`GRAFANA_AUTH_HEADER` (or `ARIZE_*`/`LANGFUSE_*`) in `otel/.env`; for apply use a Grafana service-account token, not a `glc_…` Cloud API key; confirm a Prometheus/Mimir datasource exists and Tempo is configured for the Traces dashboard |
| Dataset lacks gold passages | Coverage card warns "x of n rows have no reference contexts"; `nonllm_context_*` are absent with `no_reference_contexts` for those rows | `GET /evaluate/datasets/{id}/coverage`; run `skipped` | Re-import/generate rows with `reference_contexts`, or accept LLM-only context metrics; legacy `metadata.reference_context` was backfilled by migration 017 |
| `factual_correctness` is `0` or partial while judge health is clean | RAGAS bidirectional claim NLI sees claims in the answer absent from a terse `ground_truth_answer`, or reference claims omitted by the answer | Per-item claim verdicts; `judge_failures=0` / `judge_error_rate=0`; run items `generation_metrics.factual_correctness` | Author complete factual `ground_truth_answer` values supported by the source; do not treat parsed `0` as a judge error. Generated answer wording can vary between runs |
| Ingestion timeout / unreachable | Assistant routes `503`; a scrape job exceeds 1800 s; an RQ job exceeds 3600 s | `INGESTION_SERVICE_URL`; `webscrape_job_timeout_seconds`; `rq_default_timeout` | Restore `:8007`; raise the timeout only with a reason; re-queue the job |
| Guardrails unreachable | The turn is blocked; traces show `validation_passed: false` and `error` per guard; guard evaluation `infra_error_rate` rises | `:18000/health-check`; trace error fields | Restore the service. Guardrails fail closed by design: a service error blocks instead of silently passing. |
| Eval worker down / stalled | `metrics_status` stays `pending`; offline and guard runs stay `queued`; a run stalls after a row log line when stdout is not drained | `rq` queue depth; worker log/supervisor | Start exactly one worker with `python -m eval_worker.main` (initializes telemetry and picks `SimpleWorker` on Windows), with output drained to a log file; restart it after `eval_core` changes; do not raise `eval_row_concurrency` without a proxy concurrency check |

## Recreate checklist

- [ ] `rag-ingestion-manager` compose declares the data tier, guardrails, and the two optional profiles; retrieval compose declares only its four services and joins `rag-shared`.
- [ ] Ports match the table: 8007, 8001, 5173, 5174, 8000, 18000, 4000, 5432, 6379, 6333, 9000/9001, 9200/9600, 4317/4318.
- [ ] `scripts/dev.sh` exposes `deps`, `deps-stop`, `status`, `ingestion-api`, `ingestion-worker`, `ingestion-web`, `scraper-api`, `scraper-worker`, `retrieval-api`, `retrieval-worker`, `retrieval-web`, `guardrails-service`.
- [ ] Both `.env` files are read before `.env.local`; every default in §9 matches the two `Settings` classes.
- [ ] Migration heads are `021_structured_strategy` and `022_guardrails_dataset_versions`.
- [ ] Source buckets are `source-<name>-<id8>`; dataset files go only to `dataset-fabric`.
- [ ] The eval worker starts with `python -m eval_worker.main` (initializes telemetry and uses `SimpleWorker` on Windows), the scraper worker uses `--worker-class rq.worker.SimpleWorker` on Windows, both drain stdout to a file, and only one `eval` worker runs; `eval_row_concurrency` defaults to 4.
- [ ] Both retrieval processes initialize traces, metrics and logs; the collector has `traces`, `traces/grafana` (redacted), `traces/feedback`, `metrics` and `logs` pipelines; Arize AX, Langfuse and Grafana Cloud receive their signals with `test`/`prod` trace modes preserved; Phoenix Cloud is retired.
- [ ] `python otel/grafana/apply.py --dry-run` validates the four dashboards and rule group; applying uses a service-account token and discovered Prometheus/Mimir datasource, and alert rules keep `noDataState: OK`.
