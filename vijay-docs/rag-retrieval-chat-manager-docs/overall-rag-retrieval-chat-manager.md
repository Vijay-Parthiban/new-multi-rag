# Overall Architecture — RAG Retrieval & Chat Manager

## 1. System overview

`rag-retrieval-chat-manager` is the query, retrieval, rerank, generation, guardrail and evaluation
service of the `new-multi-rag` ecosystem. It reads the Knowledge Product stores written by
`rag-ingestion-manager`, reranks hits with a LiteLLM-hosted cross-encoder, generates answers with
LiteLLM chat/vision models, delegates safety checks to the external `guardrails-service` (which runs
the NeMo Guardrails engine), and runs Ragas-based evaluation both online (per chat message) and
offline (golden datasets).

Repository layout:

- `backend/` — uv workspace, Python >= 3.12: `libs/*` (eight libraries) plus `apps/rag-api` (HTTP
  API) and `apps/eval-worker` (RQ worker).
- `frontend/` — Vite + React single-page app.
- `guardrails-service/` (sibling, shared with the ingestion stack) — FastAPI + NeMo Guardrails.
- `otel/` — OpenTelemetry collector configuration.

## 2. Services and ports

| Process | Entrypoint | Port | Notes |
|---|---|---|---|
| rag-api | `rag_api.main:run` → uvicorn | `8001` | The API this frontend calls for chat, eval, prompts, guardrails, datasets |
| eval-worker | `python -m eval_worker.main` | none | Queue `eval`: chat metrics, RAG eval runs, guardrail runs, synthesis; entrypoint initializes tracing/metrics/logs and selects `SimpleWorker` on Windows |
| migrate | `rag-db-migrate` | none | Alembic to head before api/worker start; head is `022` |
| frontend (dev) | `vite` | `5174` | No dev proxy; the browser calls `8001` and `8007` directly, so those APIs must send CORS headers |
| rag-ingestion-manager | external | `8007` | Knowledge Products, pipelines, sources, uploads |
| guardrails-service | `server.py` | `18000` → container `8000` | NeMo Guardrails engine + Guardrails AI validators |
| LiteLLM proxy | host process | `4000` | Embeddings, rerank, chat, vision, judges |
| Qdrant | container | `6333` | One server for `scrape_embeddings` and every `kp_*` collection |
| OpenSearch | container | `9200` | BM25 index per Knowledge Product with a lexical destination |
| Postgres | container | `5432` | Database `rag`, role `crawler` |
| Redis | container | `6379` | RQ queue `eval` and per-session chat memory |
| MinIO | ingestion stack | — | Source buckets and the `dataset-fabric` bucket |
| otel-collector | container | `4317` / `4318` | OTLP gRPC/HTTP; full traces to Arize AX and Langfuse, a redacted trace copy plus metrics and logs to Grafana Cloud, chat-turn spans to rag-api; Phoenix Cloud retired; four dashboards/seven alert rules under `otel/grafana/` |
| web-scraper API | external | `8000` | Ingestion side; this service does not call it |

The retrieval side reaches ingestion only through `rag_shared.ingestion_client.IngestionClient`:
pooled sync/async `httpx` clients, `X-API-Key`, Pydantic validation against shared wire contracts,
and a 5 s metadata TTL cache (`INGESTION_CACHE_TTL_S`; `INGESTION_HTTP_TIMEOUT_S` default 15 s).
The resolved pipeline snapshot travels into trace and session-close, so a turn does not issue
repeated metadata reads. Non-image retrieval hits are cached in Redis under
`{cache_prefix}:ragcache:v1:{knowledge_product_id}:{sync_version}:{digest}`; the key includes
`STORE_CONTRACT_VERSION` and `knowledge:sync:version:{product_id}`, which ingestion increments on
file add/update/delete. Generation, guardrails and session memory always run per turn.

The frontend's two API bases:

```
API_URL      = VITE_API_URL      ?? http://127.0.0.1:8007   (ingestion)
RAG_API_URL  = VITE_RAG_API_URL  ?? http://127.0.0.1:8001   (this service)
```

Embeddings default to `nvidia-embed-nemo3.5-1B-multimodal` (2048 dimensions), the size the fanout
writes. The chat model is per pipeline.

## 3. Page map

Sidebar order (`components/AppLayout.tsx`, `NAV`):

| # | Label | Route | Doc |
|---|---|---|---|
| 1 | Overview | `/` | [01 — Overview Dashboard](./01-overview-dashboard.md) |
| 2 | Knowledge Store | `/knowledge-store` | [02 — Knowledge Store](./02-knowledge-store.md) |
| 3 | Pipelines | `/pipelines` | [06 — Pipelines and Assistant Endpoints](./06-pipelines.md) |
| 4 | Chat | `/chat` | [07 — Chat and Session Memory](./07-chat.md) |
| 5 | Prompts | `/prompts` | [08 — Prompts](./08-prompts.md) |
| 6 | Real Time Monitoring | `/evaluations` | [09 — Real Time Monitoring and Observability](./09-realtime-monitoring.md) |
| 7 | Dataset Validator | `/dataset-validator` | [10 — Dataset Validator](./10-dataset-validator.md) |
| 8 | Uploaded Datasets | `/uploaded-datasets` | [11 — Uploaded Datasets](./11-uploaded-datasets.md) |
| 9 | Synthetic Datasets | `/synthetic-datasets` | [12 — Synthetic Datasets](./12-synthetic-datasets.md) |
| 10 | Offline Evaluation | `/golden-evaluations` | [13 — Offline Evaluation](./13-offline-evaluation.md) |
| 11 | Performance Leaderboard | `/leaderboard` | [13 — Offline Evaluation](./13-offline-evaluation.md) (§ leaderboard) |
| 12 | Guardrails Dataset | `/guardrails/dataset` | [17 — Guardrails Dataset](./17-guardrails-dataset.md) |
| 13 | Guard Config | `/guardrails/config` | [14 — Guard Config](./14-guard-config.md) |
| 14 | Guard Traces | `/guardrails/traces` | [15 — Guard Traces](./15-guard-traces.md) |
| 15 | Guard Evaluation | `/guardrails/evaluation` | [16 — Guard Evaluation](./16-guard-evaluation.md) |

Routes without a sidebar entry:

| Route | Component | Doc |
|---|---|---|
| `/knowledge-store/:id` | `KnowledgeProductPage` | 02 |
| `/browse`, `/browse/:name`, `/browse/:name/view/:fileId` | `BrowsePage`, `DirectoryPage`, `FileViewerPage` | [03 — Browse and Files](./03-browse-and-files.md) |
| `/sources`, `/sources/:id` | `SourcesPage`, `SourceDetailPage` | [04 — Sources](./04-sources.md) |
| `/upload` | `UploadPage` | [05 — Upload](./05-upload.md) |
| `/golden-evaluations/runs/:runId` | `EvalRunDetailPage` | 13 |
| `/archived/:section` | `ArchivedPage` | archive views for prompts, guard configs/evals, validators, datasets and offline eval |

`AppLayout` keeps a top-level page mounted once first visited (`useMountedPages`) and toggles its
visibility, so component state (running uploads, form fields, in-progress runs) survives navigation
without every page fetching on first load. Dynamic routes
(`/browse/:name`, the viewer, `/sources/:id`, `/knowledge-store/:id`,
`/golden-evaluations/runs/:id`, `/archived/:section`) are matched by `useRouteParams` and mounted
per route.
`App.tsx` keeps legacy redirects only: `/directories*` → `/browse*`, and `/dataset-feedback` →
`/dataset-validator`.

## 4. Request flow

```
Browser ── POST /api/assistants/{slug}/chat/stream ──▶ rag-api :8001
                                                         │
  1. verify_request (Keycloak bearer + role policy, or service X-API-Key) │
  2. resolve slug ── GET {ingestion}/api/pipelines/by-slug/{slug} through pooled, validated `IngestionClient` (5 s metadata cache)
  3. resolve stores from the Knowledge Product destinations
  4. input guardrails  ── POST {guardrails}/validate (phase=input)
  5. rewrite a follow-up (when session memory has history)
  6. retrieve from Qdrant dense / OpenSearch BM25 / RRF fusion, route adaptively, or inspect the relational schema for Structured RAG
  7. rerank (LiteLLM /v1/rerank) and cut to top_k
  8. retrieval guardrails on the reranked passages (mask or block)
  9. generate (LiteLLM chat, plus vision/fusion when image chunks exist)
 10. output guardrails on the answer + passages
 11. persist session, message, trace; enqueue metrics on the eval queue
 12. SSE: status, token, done, session (or blocked / error)
```

Every stage is recorded: `chat_pipeline_traces` holds the query, the two chunk lists, the latency
map, the trace mode and the OTel ids; `guardrails_traces` gets one row per phase that ran. Metrics
are computed later by the worker, which emits a span parented under the turn's own span.

`POST /chat`, `POST /generate`, `POST /rerank` and `POST /retrieve` expose the same stages on the
legacy scrape collection; the assistant routes are the only path that reads Knowledge Product stores.

## 5. Stores, models and schema

| Area | Tables | Model |
|---|---|---|
| Chat | `chat_sessions`, `chat_messages`, `chat_pipeline_traces`, `chat_message_metrics` | `rag_db/models/chat.py` |
| Evaluation | `golden_datasets`, `golden_dataset_items`, `evaluation_runs`, `evaluation_run_items` | `rag_db/models/evaluation.py` |
| Dataset profiles | `dataset_profiles` | `rag_db/models/dataset_profile.py` |
| Synthetic datasets | `synthetic_dataset_profiles` (Fabric link), `synthetic_dataset_versions` | `rag_db/models/` |
| Collected turns | `conversation_turns` (one row per chat-turn span received over OTLP) | `rag_db/models/` |
| Guardrails | `guardrails_configs` (active materialized configs), `guardrails_traces`, `guardrails_dataset_profiles`, `guardrails_dataset_versions`, `guardrails_golden_datasets`, `guardrails_golden_dataset_items`, `guardrails_eval_runs`, `guardrails_eval_run_items` | `rag_db/models/guardrails.py` |
| Guard libraries | `guard_libraries`, `guard_library_versions` | `rag_db/models/guard_library.py` |
| Prompts | `prompt_libraries`, `prompt_library_versions`, `prompt_templates` (active materialized) | `rag_db/models/prompt.py`, `models/prompt_library.py` |

Repositories: `chat_repository.py`, `evaluation_repository.py`, `guardrails_repository.py`,
`guardrails_evaluation_repository.py`, `prompt_repository.py`, `prompt_library_repository.py`,
`guard_library_repository.py`, `dataset_profile_repository.py`,
`synthetic_dataset_repository.py`, `conversation_turn_repository.py`.

Migrations `001`–`022`: `001_initial_schema`, `002_guardrails_tables`, `003_prompt_templates`,
`004_trace_mode`, `005_soft_delete`, `006_golden_dataset_kind_and_turns`, `007_dataset_profiles`,
`008_conversation_turns`, `009_synthetic_datasets`, `010_synthetic_active_and_fabric`,
`011_profile_source_and_version_link`, `012_drop_profile_active`, `013_profile_pipeline_link`,
`014_version_datasets_profile`, `015_run_item_generated_turns`, `016_guardrails_eval_mode`,
`017_golden_dataset_reference_contexts`, `018_prompt_libraries`,
`019_dataset_profile_strategy`, `020_guard_libraries`, `021_archive_state`,
`022_guardrails_dataset_versions`.
`rag_db/models/__init__.py` imports every model, so `alembic/env.py` sees them all; a new model module
must be imported there or autogenerate misses its table.

`get_engine()` caches one engine per URL with `pool_size=5, max_overflow=10`. Calling
`create_engine()` per request used to drain Postgres `max_connections`.

MinIO usage: source buckets belong to the ingestion side; the `dataset-fabric` bucket holds every
dataset file under `datasets/<kp>/<profile>/v<version>/<kind>/<file>` and every guardrails dataset
under `guardrails_datasets/<profile>/v<version>/<file>`, so no ingestion source lists them and no
dataset is chunked into a Knowledge Product.

## 6. Evaluation stack

Three distinct loops share `eval_core` and the `eval` queue:

1. **Live chat metrics.** `compute_chat_metrics(message_id)` computes Ragas
   `context_precision`/`context_recall` against the generated answer as reference, `kendall_tau`
   (plus `mrr`/`ndcg` from a token-overlap heuristic) over the two chunk lists, and
   `faithfulness`/`answer_relevancy`. Results land in `chat_message_metrics` and surface on the
   Real Time Monitoring page.
2. **Offline RAG evaluation.** `run_evaluation(run_id)` scores a golden dataset through
   `RAGPipeline.chat`, so every evaluable strategy including `self_rag`, `corrective`, `adaptive`,
   `structured` and `image_vision` is measured. It resolves the pipeline's active prompt template
   and pins it on the run (`prompt_template_id`, `name`, `version_no`, `commit_sha`,
   `system_prompt`), pins pipeline `model_settings`, and for `image_vision` uses
   `knowledge_product.image_embedding_model`; it does **not** apply the pipeline's guardrails
   config. Runs accept
   `evaluation_tier` (`fast`/`standard`/`deep`). A paired run scores the Knowledge Product's
   source-filtered Core profile and one pipeline-linked strategy profile of the same source: the
   page clamps `Rows to test` to the smaller dataset and sends it as `sample_size`, each profile
   samples that count with the same seed, and rows are stored with `benchmark_scope`
   (`core` / `strategy`). Single-turn and multi-turn datasets produce separate runs with their
   own dataset names and metrics; multi-turn rows score the last answer plus conversation
   metrics. Rows carry retrieval
   (formula metrics at each k plus `mrr`/`map`), judge-free `nonllm_context_*` against
   `reference_contexts`, rerank (`mrr_*`, `ndcg*`, `kendall_tau`), judge metrics (context
   precision/recall, entity recall off by default, faithfulness, answer relevancy/correctness,
   similarity, factual correctness, BLEU/ROUGE/chrF), triad and
   `behavior_match`/`keypoint_coverage`, plus stage timings. A metric that cannot score is stored
   with a skip reason (including `no_reference_contexts`, `judge_timeout`/`judge_error`, and
   explicit `no_expected_*` strategy metadata skips); the aggregate carries per-metric coverage,
   p50/p95 for timings, `stderr_*`/`ci95_*` uncertainty and `judge_failures`/`judge_error_rate`.
   Strategy checks appear in the selected-run panel, full metrics, profile comparison and
   leaderboard comparison, with `Partial · reason` for partial rows and `not_recorded` for legacy
   runs. Judge/rerank aliases are resolved against LiteLLM `/v1/model/info` at run creation and
   replacements are recorded. Rows run concurrently (`eval_row_concurrency` default 4) with a
   per-row judge client. `GET /evaluate/datasets/{id}/coverage` reports per-family full/partial/none
   status and warnings before a run; synthetic regeneration is copy-on-write, structured profiles
   require a structured source (`NO_STRUCTURED_FILES`), and per-context scaling covers small
   corpora. `GET /evaluate/runs/{id}/compare` provides paired comparisons and
   `GET /evaluate/leaderboard` / `leaderboard/compare` feed the `/leaderboard` page.
3. **Guardrail evaluation.** `run_guardrails_evaluation(run_id)` scores a guardrail golden set in
   `service` mode (guards on the text) or `pipeline` mode (the real chat turn, read from its traces),
   with confusion, benign-pass, over-block, severity-weighted recall, mask correctness, infra-error,
   detection and unverified-flag metrics. The page's `Both` choice creates two sequential runs
   (`service` then `pipeline`); there is no stored `both` mode.
   Guardrails datasets can be grouped into profiles/versions on the Guardrails Dataset page
   (`/guardrails/dataset`): `guardrails_dataset_profiles` names profiles, `guardrails_dataset_versions`
   numbers versions, and an upload replaces the one dataset linked to that version in
   `guardrails_golden_datasets`. The Guardrails Dataset page stores files under
   `guardrails_datasets/<profile>/v<n>/<file>`; Guard Evaluation lists versioned datasets only
   (`versioned_only=true`); legacy unversioned seed/upload rows are hidden.

Datasets are authored in three places and all end in `golden_datasets` / `golden_dataset_items`:
manual uploads (Uploaded Datasets), DeepEval Synthesis (Synthetic Datasets), and approved pipeline
traces (Dataset Validator). The canonical row is
`question, ground_truth_answer, expected_sources, reference_contexts, turns, metadata`; `kind` is
always derived from the rows. Dataset Validator profile scoping follows the dataset profile's
`profile_type`: Core covers every pipeline on its Knowledge Product, strategy covers only the linked
pipeline; Synthetic/Manual tabs filter both Core and strategy profiles. Both single-turn and
multi-turn kinds always appear; an active version with no datasets is editable and the first trace
append for a kind creates that kind's dataset. Conversation detail requires `kind` and scopes
`added` to that kind. The Validator's preview, row-edit and dataset-delete routes accept the
synthetic/manual profile id through the dataset's `version_id` (or a legacy Fabric profile id when
`golden_datasets.profile_id` matches); deleting a version-scoped dataset refreshes the version row
count.

Deleting a Knowledge Product archives its pipeline-linked profiles, prompt/guard libraries and
datasets (`archived_at`) instead of discarding them. `/archived/:section` lists those records;
archived prompt/guard versions remain readable, and archived uploaded/synthetic profiles can be
permanently deleted from that view. The archive receiver is
`POST /api/internal/knowledge-products/{knowledge_product_id}/archive`.

## 7. Guardrails

Guard configs are versioned per Knowledge Product in bare Git libraries (`guard_libraries`,
`guard_library_versions`, migration 020). Creating/editing/deleting a config commits to the
selected version; activation materializes that version into `guardrails_configs`. The Pipelines
page's Guard Config dropdown reads only the active version for that Knowledge Product.

`routes/chat.py::_run_guardrails(config_id, phase, ...)` reads the materialized
`guardrails_configs` row and calls `rag_shared.guardrails_client.run_guardrails_phase`, which
POSTs the whole guard list to `{guardrails_url}/validate` in one request. A failed
`validation_passed` blocks the turn; a transport, judge or configuration problem fails closed
with `validation_passed: false` plus an error and blocks the turn. The streaming route buffers
tokens until output validation passes.

- Three phases: `input` before generation, `retrieval` on the reranked passages (mask in place or
  block), `output` on the answer with the passages as fact-check evidence.
- Nine guards: `ban_list`, `detect_pii`, `toxic_language` (validators, phase `both`) and
  `self_check_input`, `jailbreak_heuristics`, `template_scope` (input), `pii_retrieval` (retrieval),
  `self_check_output`, `self_check_facts` (output) as NeMo rails.
- A pipeline's prompt template becomes the `template_scope` policy even without a config.
- `on_fail` is `noop`, `exception` or `fix`; only `fix` rewrites text and continues, and only
  when the service reports a repair. Only `detect_pii` and `pii_retrieval` support `fix`. The
  guard evaluation's `derive_block` reads the same action to decide whether a row's config blocks
  at all.
- A blocked turn returns `GUARD_BLOCK_COPY`, stores a `route: "blocked"` latency payload and does not
  enqueue metrics.

## 8. HTTP endpoint inventory (rag-api)

| Method | Path |
|---|---|
| `GET` | `/health` |
| `POST` | `/otlp/v1/traces` (collector receiver; fills `conversation_turns`) |
| `GET` | `/search`, `POST /scrapes/query` |
| `POST` | `/retrieve`, `/rerank`, `/generate`, `/chat`, `/chat/stream` |
| `GET` | `/chat/messages/{id}/metrics`, `/chat/stats`, `/chat/sessions`, `/chat/sessions/{id}/messages` |
| `POST` | `/chat/sessions/{id}/close` |
| `DELETE` | `/chat/sessions/{id}`, `/chat/messages/{id}` |
| `POST` | `/evaluate/datasets`, `/evaluate/datasets/upload`, `/evaluate/datasets/huggingface` |
| `GET` | `/evaluate/datasets`, `/evaluate/datasets/{id}`, `/evaluate/datasets/{id}/coverage`, `/evaluate/datasets/{id}/runs` |
| `DELETE` | `/evaluate/datasets/{id}` |
| `GET` | `/evaluate/pipeline-defaults`, `/evaluate/runs/{id}`, `/evaluate/runs/{id}/items`, `/evaluate/runs/{id}/compare`, `/evaluate/datasets/{id}/runs`, `/evaluate/pipelines/{pipeline_slug}/runs`, `/evaluate/stats` |
| `GET` | `/evaluate/leaderboard`, `/evaluate/leaderboard/compare` |
| `POST` | `/evaluate/runs` |
| `GET` | `/api/prompt-libraries`, `/api/prompt-libraries/{id}`, `/api/prompt-libraries/archived`, `/api/prompt-libraries/archived/{library_id}/versions/{version_id}`, `/api/prompt-libraries/{id}/versions/{version_id}`, `/api/prompt-libraries/{id}/versions/{version_id}/diff` |
| `POST` | `/api/prompt-libraries`, `/api/prompt-libraries/{id}/versions`, `/api/prompt-libraries/{id}/versions/{version_id}/activate` |
| `DELETE` | `/api/prompt-libraries/{id}` (archived libraries only) |
| `POST`/`PUT`/`DELETE` | `/api/prompt-libraries/{id}/versions/{version_id}/templates[/{template_id}]` |
| `GET` | `/prompt-templates?knowledge_product_id=`; `GET` `/prompt-templates/{id}` |
| `GET`/`PUT` | `/prompts`, `/prompts/{id}` |
| `POST` | `/prompts/reset`, `/prompts/{id}/reset` |
| `GET` | `/api/guard-libraries`, `/api/guard-libraries/{id}`, `/api/guard-libraries/archived`, `/api/guard-libraries/archived/{library_id}/versions/{version_id}`, `/api/guard-libraries/{id}/versions/{version_id}`, `/api/guard-libraries/{id}/versions/{version_id}/diff` |
| `POST` | `/api/guard-libraries`, `/api/guard-libraries/{id}/versions`, `/api/guard-libraries/{id}/versions/{version_id}/activate` |
| `DELETE` | `/api/guard-libraries/{id}` (archived libraries only) |
| `POST`/`PUT`/`DELETE` | `/api/guard-libraries/{id}/versions/{version_id}/configs[/{config_id}]` |
| `GET` | `/guardrails/guards`, `/guardrails/on-fail-options` |
| `POST`/`GET` | `/guardrails/configs?knowledge_product_id=` (active version filters) |
| `GET`/`PUT`/`DELETE` | `/guardrails/configs/{id}` |
| `GET` | `/guardrails/traces`, `/guardrails/stats` |
| `GET`/`POST` | `/api/guardrails-datasets/profiles` |
| `GET`/`DELETE` | `/api/guardrails-datasets/profiles/{profile_id}` |
| `POST` | `/api/guardrails-datasets/profiles/{profile_id}/versions`, `/api/guardrails-datasets/versions/{version_id}/activate`, `/api/guardrails-datasets/versions/{version_id}/dataset` |
| `GET` | `/api/guardrails-datasets/versions/{version_id}/items` |
| `DELETE` | `/api/guardrails-datasets/versions/{version_id}`, `/api/guardrails-datasets/versions/{version_id}/dataset` |
| `POST` | `/guardrails-evaluate/datasets`, `/datasets/upload`, `/datasets/seed` |
| `GET` | `/guardrails-evaluate/datasets`, `/datasets/{id}/runs` |
| `DELETE` | `/guardrails-evaluate/datasets/{id}` |
| `POST` | `/guardrails-evaluate/runs` |
| `GET` | `/guardrails-evaluate/runs/{id}`, `/runs/{id}/items` |
| `GET`/`POST` | `/api/dataset-profiles` |
| `PATCH`/`DELETE` | `/api/dataset-profiles/{id}` |
| `POST` | `/api/dataset-profiles/{id}/datasets` |
| `GET` | `/api/dataset-profiles/{profile_id}/datasets/{dataset_id}` |
| `PATCH` | `/api/dataset-profiles/{profile_id}/datasets/{dataset_id}/items/{item_id}` |
| `DELETE` | `/api/dataset-profiles/{profile_id}/datasets/{dataset_id}` |
| `GET`/`POST` | `/api/synthetic-datasets/profiles`, `/profiles/{id}/versions` |
| `GET`/`PATCH`/`DELETE` | `/api/synthetic-datasets/profiles/{id}` |
| `DELETE` | `/api/synthetic-datasets/profiles/{id}/permanent` (archived profiles only) |
| `GET` | `/api/synthetic-datasets/strategy-presets`, `/api/synthetic-datasets/versions/{id}`, `/versions/{id}/items` |
| `POST` | `/api/synthetic-datasets/versions/{id}/activate`, `/versions/{id}/datasets`, `/versions/{id}/datasets/{kind}/regenerate` |
| `PATCH`/`DELETE` | `/api/synthetic-datasets/versions/{id}/datasets/{kind}` |
| `DELETE` | `/api/synthetic-datasets/versions/{id}` |
| `GET`/`POST` | `/api/uploaded-datasets/profiles`, `/profiles/{id}/versions` |
| `GET`/`DELETE` | `/api/uploaded-datasets/profiles/{id}` |
| `DELETE` | `/api/uploaded-datasets/profiles/{id}/permanent` (archived profiles only) |
| `POST` | `/api/uploaded-datasets/versions/{id}/activate`, `/versions/{id}/datasets` |
| `GET` | `/api/uploaded-datasets/versions/{id}/items` |
| `DELETE` | `/api/uploaded-datasets/versions/{id}`, `/versions/{id}/datasets/{kind}` |
| `POST` | `/api/internal/knowledge-products/{knowledge_product_id}/archive` |
| `PUT`/`GET` | `/api/dataset-validator/profiles/{id}/pipeline`, `/conversations` |
| `GET` | `/api/dataset-validator/profiles/{id}/conversations/{session_id}?kind={kind}` |
| `POST` | `/api/dataset-validator/profiles/{id}/rows` |
| `GET` | `/api/assistants/{slug}` |
| `POST` | `/api/assistants/{slug}/chat`, `/chat/stream` |
| `GET`/`DELETE` | `/api/assistants/{slug}/sessions/{session_id}` |
| `POST` | `/api/assistants/{slug}/sessions/{session_id}/close` |
| `POST` | `/v1/assistants/{slug}/chat/completions` |
| `GET`/`POST`/`PATCH`/`DELETE` | `/api/knowledge-products[...]` (proxy, unused by the frontend) |

All routes carry the app-level `verify_request` dependency. Browser requests send
`Authorization: Bearer <Keycloak access token>`; workers/internal calls send `X-API-Key` (or
`?api_key=`). Public paths are `/health`, `/docs`, `/openapi.json`, `/redoc` and
`/otlp/v1/traces`. `rag-viewer` can read and chat, `rag-editor` can write and run evaluations,
`rag-admin` can delete, archive and permanently delete. Browser API keys and `VITE_*_API_KEY`
are no longer used.

## 9. Operations

### Local run

```bash
cd rag-retrieval-chat-manager/backend
uv sync --all-packages

DATABASE_URL="postgresql+psycopg://crawler:crawler@localhost:5432/rag" uv run rag-db-migrate

DATABASE_URL="postgresql+psycopg://crawler:crawler@localhost:5432/rag" \
REDIS_URL="redis://localhost:6379/0" \
QDRANT_URL="http://localhost:6333" QDRANT_KP_URL="http://localhost:6333" \
OPENSEARCH_URL="http://localhost:9200" INGESTION_SERVICE_URL="http://localhost:8007" \
GUARDRAILS_URL="http://localhost:18000" LITELLM_BASE_URL="http://localhost:4000" \
  uv run uvicorn rag_api.main:app --host 0.0.0.0 --port 8001

# eval worker, same env. Initializes tracing, metrics and logs; selects SimpleWorker on Windows.
uv run python -m eval_worker.main

cd ../frontend && node node_modules/vite/bin/vite.js --force --host 0.0.0.0 --port 5174
```

### Checks

- `GET http://127.0.0.1:8001/health` → `{"status": "ok"}`.
- `GET http://127.0.0.1:8001/api/assistants/<slug>` → resolved configuration.
- `uv run pytest tests/unit -q` in `backend/`; read the current counts from the run.
- Restart the worker after changing `eval_core`: the RQ worker loads its modules once at startup.

## 10. Known gaps and limits

- `image_vision` is evaluable offline: LLM/non-LLM context metrics plus `context_relevance` and
  `response_groundedness` are skipped with `image_evidence_not_in_text_context`;
  reference/custom and visual-citation metrics still score. Optional strategy extension fields in
  row metadata drive route, SQL/result, citation and refusal metrics; absent expected fields are
  recorded as explicit `no_expected_*` skips, not zeroed. The Strategy checks panel, Full metrics
  details, profile comparison and Leaderboard comparison show strategy metrics by default;
  partial rows render `Partial · reason`, and legacy missing checks render `not_recorded`.
- A multi-turn run needs an enabled Redis destination on the pipeline's Knowledge Product; without
  one the run is stateless whatever the dataset kind, and the page refuses to start it.
- The OpenAI-compatible route is single-turn; multi-turn memory needs the `session_id` extension.
- `generate_stream()` streams a vision answer in one piece, because the vision and fusion passes
  report no progress.
- `Settings.chat_model` defaults to `og-muse-ember-1.1`; an assistant always carries an explicit
  `chat_model`, so the assistant path never reaches the service default.
- Reasoning patterns are `self_rag`, `corrective` and `adaptive`; Adaptive routing classifies
  questions and may answer directly or run iterative retrieval. `structured` RAG performs
  schema-guided read-only SQL over the product relational schema. GraphRAG is not implemented.
- `rag_mode`, `self_corrective_max_loops` and `router_enabled` remain in `EvalRunConfig` but are not
  `PipelineConfig` fields, so they have no effect.
- Offline runs share one `eval` queue with chat metrics and guardrail runs; more workers or separate
  queues are the upgrade path. `eval_row_concurrency` defaults to 4; drain the worker's stdout to a
  file/supervisor and restart it after `eval_core` changes.
- Offline evaluation applies and pins the pipeline's active prompt template, sampling settings and
  image-vision embedding model, and uses its configured retrieval strategy, stores and session
  memory; it does not apply the guardrails config. Guardrail behaviour is measured live or by
  Guard Evaluation.
- `ragas_context_entity_recall_enabled` defaults to false; the judge-free context pair scores
  `reference_contexts`. Synthetic rows do not emit `question_type`/`category` metadata, so the
  per-category aggregate is empty unless `additional_metadata` supplies a label. Synthetic profiles
  enforce `NO_STRUCTURED_FILES` for structured strategies and raise the effective per-context
  golden request when contexts are fewer than the target rows; structured result chunks match
  paged sources by name.
- The knowledge-products proxy (`routes/knowledge.py`) is reachable but unused: the frontend calls
  the ingestion API directly. Both backends import `shared-contracts`; wire compatibility is still
  checked by `scripts/e2e_kp_contract.py`.

## 11. Related documentation

- [01 — Overview Dashboard](./01-overview-dashboard.md)
- [02 — Knowledge Store](./02-knowledge-store.md)
- [03 — Browse and Files](./03-browse-and-files.md)
- [04 — Sources](./04-sources.md)
- [05 — Upload](./05-upload.md)
- [06 — Pipelines and Assistant Endpoints](./06-pipelines.md)
- [07 — Chat and Session Memory](./07-chat.md)
- [08 — Prompts](./08-prompts.md)
- [09 — Real Time Monitoring and Observability](./09-realtime-monitoring.md)
- [10 — Dataset Validator](./10-dataset-validator.md)
- [11 — Uploaded Datasets](./11-uploaded-datasets.md)
- [12 — Synthetic Datasets](./12-synthetic-datasets.md)
- [13 — Offline Evaluation](./13-offline-evaluation.md)
- [14 — Guard Config](./14-guard-config.md)
- [15 — Guard Traces](./15-guard-traces.md)
- [16 — Guard Evaluation](./16-guard-evaluation.md)
- [17 — Guardrails Dataset](./17-guardrails-dataset.md)
- [Running the complete platform](../two_project_run.md)
