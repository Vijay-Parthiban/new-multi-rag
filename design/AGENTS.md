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
  shared-contracts/          cross-project schemas
  otel/                      collector config (Phoenix, Langfuse exporters)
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
cd rag-retrieval-chat-manager/backend && uv run rq worker eval --url redis://localhost:6379/0 --worker-class rq.worker.SimpleWorker
cd rag-retrieval-chat-manager/frontend && npm install && node node_modules/vite/bin/vite.js --port 5174
```

Ports: ingestion API 8007, ingestion web 5173, retrieval API 8001, retrieval web 5174, guardrails
18000, LiteLLM 4000, Postgres 5432, Redis 6379, Qdrant 6333, MinIO 9000, OpenSearch 9200.

Windows: every RQ worker needs `--worker-class rq.worker.SimpleWorker`; the default calls
`os.fork()` and dies on the first job. Run exactly one `eval` worker.

## 3. Tests and checks

```bash
cd rag-retrieval-chat-manager/backend && uv run pytest tests/unit -q
cd rag-ingestion-manager/backend && uv run pytest -q
cd rag-retrieval-chat-manager/frontend && npx tsc -b        # typecheck; build is `npm run build`
cd rag-ingestion-manager/frontend && npx tsc -b
```

Known baseline (measured 2026-12-01): the retrieval unit suite runs 321 passed and 5 failed. The
failures are `test_dataset_upload::test_parse_golden_dataset_json`,
`test_golden_dataset::test_golden_dataset_file_structure`,
`test_sparse_client_cache::test_get_sparse_embedding_client_is_cached`, and two in
`test_stats.py` (`test_chat_stats_returns_metrics`, `test_get_chat_session_messages`). Do not
"fix" them as part of an unrelated change; report them. `design/13-testing-and-acceptance.md`
holds the full matrix.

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
- Every model call goes through LiteLLM (`litellm_base_url`); model names are proxy names.
- Migrations: one Alembic revision per change, linear, with a docstring explaining why. Retrieval
  heads are under `libs/database/alembic/versions`; ingestion under `alembic/versions`.
- A guardrail decision reads the config's `on_fail`. Do not add a second block rule.

## 5. Invariants that must survive a change

1. Ingestion writes, retrieval reads. Retrieval never mutates a vector store or a chunk table.
2. Per-product store names `kp_<slug>_<id8>`; no shared collection or index.
3. Dataset files go to `dataset-fabric` and never to a source bucket.
4. A metric with a missing input is absent with a `skipped` reason, never `0`.
5. `reference_context` is stored but not scored today; do not claim it is scored.
6. An evaluation row for a rail the config does not select is skipped, and a rail stopped by an
   earlier block is unverified, never a miss.
7. One `eval` worker; one `ingestion` worker process per deployment.

## 6. Definition of done

- The changed surface has a test or a reproducible command, and you ran it after the last edit.
- The relevant document in `design/` and `vijay-docs/` is updated when behaviour changes.
- No new dependency without a reason and a matching `pyproject.toml`/`package.json` entry.
- No secrets in code; settings live in `.env`, `.env.local`, `.env.guardrails`.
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
| Stand the stack up | `design/12-deployment-and-ops.md`, `vijay-docs/two_project_run.md` |
| Record a trade-off | `design/15-decisions.md` |
