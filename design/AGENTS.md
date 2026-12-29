# AGENTS.md — operating rules for coding agents

This file is for coding agents working in `new-multi-rag`. It is the README for an agent: the
commands, the constraints that are not obvious from the code, and the definition of done. Start
with `design/README.md` and read `design/01` and `design/02` before changing structure.

## 1. Repository shape

```
new-multi-rag/
  rag-ingestion-manager/     backend (FastAPI, async SQLAlchemy) + frontend (React 19, Vite)
  rag-retrieval-chat-manager/ backend (uv workspace: apps + libs) + frontend
  guardrails-service/        FastAPI + NeMo Guardrails + Guardrails AI, runs in Docker
  shared-libs/platform-common/  embeddings, qdrant, auth, contracts shared by both backends
  shared-contracts/          cross-project wire schemas + storage contracts (consumed by both backends)
  otel/                      collector config (Arize AX, Langfuse, Grafana Cloud) and Grafana dashboards/alerts
  otel/grafana/              dashboards/, alerts/rules.json, apply.py, README.md
  golden/                    bundled golden datasets
  scripts/dev.sh             runs host processes, dependencies in Docker
  design/                    this specification
  vijay-docs/                per-page product documentation
```

Two backends, two frontends, one data tier. Ingestion writes stores; retrieval reads them.

## 2. Setup and commands

```bash
# dependencies (containers)
./scripts/dev.sh deps            # postgres redis qdrant minio opensearch otel guardrails
./scripts/dev.sh status

# ingestion
cd rag-ingestion-manager/backend && uv run ingestion-db-migrate
cd rag-ingestion-manager/backend && uv run uvicorn apps.api.main:app --port 8007 --reload
cd rag-ingestion-manager/backend && uv run python -m apps.worker.main
cd rag-ingestion-manager/frontend && npm install && node node_modules/vite/bin/vite.js --port 5173

# retrieval (the root project has no dependencies: --all-packages is required)
cd rag-retrieval-chat-manager/backend && uv sync --all-packages --python 3.12
cd rag-retrieval-chat-manager/backend && uv run rag-db-migrate
cd rag-retrieval-chat-manager/backend && uv run uvicorn rag_api.main:app --port 8001 --reload
cd rag-retrieval-chat-manager/backend && uv run python -m eval_worker.main
cd rag-retrieval-chat-manager/frontend && npm install && node node_modules/vite/bin/vite.js --port 5174
```

Ports: ingestion API 8007, ingestion web 5173, retrieval API 8001, retrieval web 5174, guardrails
18000, LiteLLM 4000, Postgres 5432, Redis 6379, Qdrant 6333, MinIO 9000, OpenSearch 9200.

Windows: the `eval_worker.main` entry point selects `SimpleWorker` (the default RQ worker
calls `os.fork()` and dies on the first job) and initializes tracing, metrics and logs.
Run exactly one `eval` worker.

## 3. Tests and checks

```bash
cd rag-retrieval-chat-manager/backend && uv run pytest tests/unit -q
cd rag-ingestion-manager/backend && PYTHONPATH=. uv run --extra dev python -m pytest -q tests
cd rag-retrieval-chat-manager/frontend && npx tsc -b        # typecheck; build is `npm run build`
cd rag-ingestion-manager/frontend && npx tsc -b
```

Current baseline (measured 2026-12-29): the retrieval unit suite collects **491 tests**
over 67 files and runs **488 passed, 3 failed** in 62.49 s. The three failures are
environment/test-fixture drift: two `test_ragas_client` assertions expect
`http://localhost:4000/v1` while the host `.env.local` resolves LiteLLM at
`http://127.0.0.1:4000/v1`, and `test_stats.py::test_get_chat_session_messages` receives a
`MagicMock` for `rerank_model`. The ingestion suite still has **89 passed** (measured
2026-12-24). Keep the rule: no new failure; report a regression, never hide it with baseline
drift. `design/13-testing-and-acceptance.md` holds the full matrix.

## 4. Code rules

- Python 3.12 (retrieval) and 3.11+ (ingestion). Type hints everywhere; Pydantic v2 models for
  request/response contracts; async SQLAlchemy in ingestion, synchronous `psycopg` sessions in
  retrieval. Never mix the two styles in one module.
- The retrieval backend is a uv workspace. A new library goes in `libs/<name>` with a
  `pyproject.toml`, is added to the workspace, and its `src` is added to `pythonpath` in the root
  `pyproject.toml` for tests.
- Frontend: React 19 + react-router 7 + Vite 6 + TypeScript strict. Plain CSS in `index.css` using
  the existing tokens (`--fg`, `--muted`, `--border`, `--surface`, `--accent`, `--success`,
  `--warning`, `--error`). No new UI framework.
- Every model call goes through LiteLLM (`litellm_base_url`); model names are proxy names. The
  offline evaluator resolves judge and rerank roles against `GET /v1/model/info` and records any
  replaced alias on the run.
- Migrations: one Alembic revision per change, linear, with a docstring explaining why. Retrieval
  heads are under `libs/database/alembic/versions` (head `022_guardrails_dataset_versions`);
  ingestion under `alembic/versions` (head `021_structured_strategy`).
- A guardrail decision reads the config's `on_fail`. Do not add a second block rule.
- Observability setup lives in `rag_shared/tracing.py`, `rag_shared/metrics.py`,
  `rag_shared/logs.py` and `rag_shared/genai.py`; both `rag-api` and `eval-worker` initialise
  traces, metrics and logs at startup. `eval-worker` must start through
  `python -m eval_worker.main`, which installs all three telemetry signals and selects
  `SimpleWorker` on Windows; `rq worker` bypasses that setup. The collector routes full traces to
  Arize AX and Langfuse, a redacted copy to Grafana Cloud, metrics and logs to Grafana Cloud, and
  chat-turn spans to `/otlp/v1/traces`. Grafana has four dashboards (Overview, GenAI / LLM,
  Offline Evaluation, Traces) and seven alert rules; metric panels use per-series delta queries so
  the first exported sample counts, and `noDataState` is `OK` for idle traffic.

## 5. Invariants that must survive a change

1. Ingestion writes, retrieval reads. Retrieval never mutates a vector store or a chunk table.
2. Per-product store names `kp_<slug>_<id8>`; no shared collection or index.
3. Dataset files go to `dataset-fabric` and never to a source bucket.
4. A metric with a missing input is absent with a `skipped` reason, never `0`.
5. `reference_contexts` is a real `golden_dataset_items` column and is scored by the judge-free
   `nonllm_context_recall` / `nonllm_context_precision` pair. `metadata.reference_context` is a
   legacy mirror only; do not collapse the list back into metadata or claim it is unscored.
6. An evaluation row for a rail the config does not select is skipped, and a rail stopped by an
   earlier block is unverified, never a miss.
7. One `eval` worker; one `ingestion` worker process per deployment. Start the eval worker with
   `python -m eval_worker.main` (it initialises telemetry and uses `SimpleWorker` on Windows);
   the scraper worker CLI still needs `--worker-class rq.worker.SimpleWorker` on Windows. Drain
   the worker's output to a file/supervisor (a stalled stdout pipe can block a run). Restart the
   worker after `eval_core` changes.
8. Offline evaluation uses the pipeline's retrieval strategy, stores, models, session memory and
   active prompt template; the run pins `prompt_template_id`, version and commit. It does not apply
   the pipeline's guardrails config; guardrails are scored by the separate Guard Evaluation flow.
9. Synthetic regeneration is copy-on-write: it creates a new dataset row and releases the previous
   version link, so completed evaluation runs stay attached to the previous dataset.
10. Prompt and guard-config libraries are one bare Git repo per Knowledge Product. Activating a
    version is the only way to change which version pipelines read; materialized
    `prompt_templates` / `guardrails_configs` rows are the runtime surface.
11. Structured ingestion preserves the `chunks` table. Structured files load as tables in the
    product schema with metadata in `_structured_tables`, and Structured RAG executes only a
    single generated read-only `SELECT`/`WITH` with a statement timeout and row cap. `.sql`
    source files are trusted ingestion input and execute as scripts in the product schema.
12. `eval_row_concurrency` defaults to 4 with a per-row judge client; keep one `eval` worker and
    lower concurrency only for a proxy that cannot hold concurrent judge prompts.
13. Retrieval reads ingestion metadata through `IngestionClient` (typed shared contracts, pooled
    clients, 5 s TTL cache); retrieval hits are cached only when non-image and only under the
    current `knowledge:sync:version:<kp>` + `STORE_CONTRACT_VERSION` key.
14. Dataset Validator always renders both single-turn and multi-turn kinds; an active version with
    no datasets can add a trace to create the chosen kind. Conversation detail requires `kind`
    and scopes `added` to that kind's active-version dataset; preview/edit/delete accept the
    synthetic/manual profile/version scope and version-scoped deletion refreshes the version counts.
15. Offline Evaluation auto-switches to an available dataset kind when the selected kind disappears
    on a pipeline/profile/source change. `factual_correctness` is strict bidirectional claim NLI
    over `ground_truth_answer`; keep complete factual references and inspect claims before treating
    a zero as a judge failure.

## 6. Definition of done

- The changed surface has a test or a reproducible command, and you ran it after the last edit.
- The relevant document in `design/` and `vijay-docs/` is updated when behaviour changes.
- No new dependency without a reason and a matching `pyproject.toml`/`package.json` entry.
- No secrets in code; settings live in `.env`, `.env.local`, `.env.guardrails`; collector credentials
  live in ignored `otel/.env`, and Grafana provisioning uses `GRAFANA_URL` / `GRAFANA_API_TOKEN`
  (root `.env.grafana` is gitignored).
- `npx tsc -b` passes in the affected frontend; the affected backend suite is green apart from the
  documented baseline.

## 7. Where to look first

| Task | Read |
|---|---|
| Add a page or route | `design/11-frontend-spec.md`, `vijay-docs/<project>/` page doc |
| Change an endpoint | `design/06-api-contracts.md` |
| Touch ingestion | `design/07-ingestion-spec.md` |
| Touch chat or retrieval | `design/08-retrieval-chat-spec.md` |
| Touch guardrails | `design/09-guardrails-spec.md` |
| Touch evaluation or datasets | `design/10-evaluation-spec.md` |
| Change observability or Grafana assets | `design/12-deployment-and-ops.md`, `otel/grafana/README.md` |
| Stand the stack up | `design/12-deployment-and-ops.md`, `vijay-docs/two_project_run.md` |
| Record a trade-off | `design/15-decisions.md` |
