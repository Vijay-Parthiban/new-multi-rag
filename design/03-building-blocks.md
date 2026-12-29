# 03 — Building Blocks

Purpose: decompose the monorepo into deployable applications, libraries and frontend modules, and
state the dependency direction that keeps ingestion a writer and retrieval a reader.

## 1. Repository tree

```
new-multi-rag/
  rag-ingestion-manager/
    backend/
      apps/api/                 FastAPI, port 8007, routers in apps/api/routes/
      apps/worker/              Redis list consumer + APScheduler cron
      apps/pathway_worker/      connector sync loop, MinIO listing
      src/file_manager/         directories, uploads, chunk assembly, local storage
      src/ingestion_service/    sync, parse, chunk, embed, fanout, purge
      src/shared/               settings, async DB, Redis queues, MinIO, auth
      alembic/versions/         ingestion migrations, head 021
    frontend/                   React 19 + Vite 6, port 5173
  rag-retrieval-chat-manager/
    backend/
      apps/rag-api/             FastAPI, port 8001, routes/rag_api/routes/
      apps/eval-worker/         RQ consumer on queue `eval`
      libs/shared/              rag_shared: settings, types, ingestion client, guardrail client, tracing, metrics, logs, GenAI spans
      libs/database/            rag_db: models, repositories, Alembic head 022
      libs/vector-core/         Qdrant, OpenSearch, pgvector, embedding clients
      libs/retrieval-core/      Retriever, KpRetriever, hit mapping
      libs/reranker-core/       LiteLLM reranker and no-op reranker
      libs/generation-core/     prompt builder, generator, vision generator
      libs/rag-core/            RAGPipeline, adaptive/structured strategies, session memory, result cache
      libs/eval-core/           datasets, metrics, RAGAS/DeepEval, strategy-aware synthesis, guards, coverage preview, model catalog
    frontend/                   React 19 + Vite 6, port 5174
  shared-libs/platform-common/  auth, embeddings, Qdrant store, SSRF, shared types
  shared-contracts/             Pydantic wire models and storage contracts for cross-project APIs
  guardrails-service/           FastAPI + NeMo Guardrails + Guardrails AI, port 18000
  otel/                         OpenTelemetry Collector config, host launcher, Grafana dashboards/alerts/apply.py
  golden/                       bundled golden datasets (RAG and guardrails)
  scripts/dev.sh                host processes, containers for dependencies
  design/                       this specification
```

## 2. Dependency direction

The arrows below are the only allowed import directions. An arrow that crosses a project boundary
is HTTP or a shared package, never a Python import of the other project.

```
shared-contracts ──▶ ingestion routes, rag-shared ingestion client, rag-core result cache, vector-core relational reader, rag-api knowledge proxy, e2e_kp_contract.py
shared-libs/platform-common ──▶ ingestion backend, rag_shared, vector-core

rag_shared ──▶ vector-core, retrieval-core, reranker-core, generation-core, rag-core, rag-db
vector-core ──▶ retrieval-core
retrieval-core ──▶ rag-core
reranker-core ──▶ rag-core
generation-core ──▶ rag-core
eval-core ──▶ rag-core, vector-core
rag-db ──▶ rag-api, eval-worker
eval-core ──▶ rag-api, eval-worker

rag-api ──HTTP──▶ ingestion API (pipeline lookup, knowledge proxy)
rag-api ──HTTP──▶ guardrails service
rag-api ──OTLP──▶ otel collector (traces, metrics, logs)
eval-worker ──OTLP──▶ otel collector (traces, metrics, logs)
eval-worker ──HTTP──▶ rag-api /api/assistants/{slug}/chat (pipeline guard mode)
```

`shared-contracts` is consumed by both backends: ingestion validates its Knowledge Product and
pipeline responses through the shared read models, and retrieval uses the typed `IngestionClient`
plus the store-contract constants (`STORE_CONTRACT_VERSION`, store field lists, `sync_version_key`).
`scripts/e2e_kp_contract.py` remains the HTTP wire-equality check.

Why the retrieval workspace exists: `eval-core` owns heavy optional dependencies (`ragas`,
`deepeval`, `deepeval` synthesizer, `datasets`, `pandas`, `scipy`). `rag-api` needs the contracts
but not the judge stack, and `eval-worker` needs both. Splitting `libs/*` lets each app declare
exactly what it imports, keeps `uv sync --all-packages` deterministic, and stops the API process
from loading judge libraries at startup. `vector-core` also isolates the shared `platform-common`
Qdrant client from the pipeline code.

Why `platform-common` exists: ingestion and retrieval embed the same text with the same model, read
the same Qdrant payload fields (`content`, `source_type`, `source_id`, `chunk_index`) and validate
the same API key. Duplicating those in two backends is how the two projects drift apart on a
payload rename.

## 3. Ingestion backend components

| Component | Responsibility | Key files | Depends on |
|---|---|---|---|
| `apps/api` | HTTP surface: uploads, files, directories, pipelines, sources, knowledge products, ingestion profiles; starts product and source pollers at lifespan | `apps/api/main.py`, `apps/api/routes/*.py` | `file_manager`, `ingestion_service`, `shared/db`, `shared/queue`, `shared/storage` |
| `apps/worker` | Blocks on four Redis lists in turn (`file_manager:jobs`, `ingestion:pipeline:jobs`, `ingestion:sync:jobs`, `ingestion:webscrape:jobs`); runs the APScheduler cron | `apps/worker/main.py`, `apps/worker/scheduler.py` | `run_job`, `run_pipeline_job`, `sync_pipeline`, `run_source_scrape_job` |
| `apps/pathway_worker` | Standalone connector loop; consumes `pathway_sync_queue` and syncs sources outside the API process | `apps/pathway_worker/main.py` | `pathway_sync` |
| `src/file_manager/core` | Directory and file CRUD, chunked upload assembly (`chunk_uploads`), duplicate detection by hash, local staging, job execution | `service.py`, `operations.py`, `chunks.py`, `storage.py`, `duplicates.py` | SQLAlchemy models, `shared/storage` |
| `clients/source_sync.py` | Decides which sources are due and triggers connector sync | `trigger_source_sync`, `sync_all_enabled_sources` | `pathway_sync` |
| `core/pathway_sync.py` | Connector → MinIO transfer, per-source pollers, local folder mirroring, kicks linked pipelines and products | `sync_source_from_pathway`, `_trigger_pipeline_syncs`, `start_minio_monitor` | connector adapters, queue, DB |
| `core/airbyte_connector.py`, `core/gdrive_sync.py`, `core/nifi_sync.py` | Connector adapters: Airbyte/Pathway, Google Drive service account, NiFi dataflow | same-named modules | `shared/storage`, external APIs |
| `core/webscrape.py` | `*_scrp.txt` manifest → crawl → one `.md` object per page in the same bucket | `run_source_scrape_job`, `scan_all_webscrape_sources` | scraper API, `shared/storage` |
| `core/knowledge_sync.py` | One poller per enabled product, Redis lock `knowledge:sync:lock:<id>`, status and last-sync bookkeeping, bumps `knowledge:sync:version:<product_id>` on changed files | `register_knowledge_poller`, `sync_knowledge_product`, `resolved_interval_seconds` | `universal_fanout`, Redis, DB |
| `core/universal_fanout.py` | The sync engine: diff by ETag/size, parse, chunk, embed, write every enabled destination with `store_contract_version`, purge changed/deleted objects, update the ledger | `execute_universal_fanout_sync`, `_chunk_pages`, `_embed_records`, `_write_*`, `_purge_*` | `page_yielder`, `text_splitter`, embeddings, stores |
| `core/page_yielder.py` | One iterator over PDF, DOCX, CSV, JSON, text and image sources producing `FilePage` records | `iter_file_pages`, `_iter_pdf_pages` | PyMuPDF, python-docx |
| `core/structured_loader.py` | Load structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) into the product Postgres schema as tables beside `chunks`, maintain `_structured_tables`, drop tables on purge | `load_structured_file`, `purge_structured_file`, `is_structured_file` | pandas, openpyxl, pyarrow, SQLAlchemy, Postgres |
| `utils/text_splitter.py` | The eight chunk strategies and their record shapes | `chunk_text`, `chunk_textual`, `chunk_parent_child`, `chunk_sentence_window`, `chunk_page` | none |
| `embeddings/client.py`, `embeddings/sparse_client.py` | Dense embeddings through LiteLLM (FastEmbed fallback) and BM25 sparse vectors | `EmbeddingClient` | `platform_common.embeddings` |
| `vector/qdrant_store.py`, `vector/filters.py`, `vector/search.py` | Qdrant writes and reads for the legacy per-pipeline collection | `QdrantVectorStore`, `search_document_chunks` | `platform_common.vector` |
| `core/indexer.py`, `core/pipeline_runner.py`, `core/sync_runner.py` | Legacy path: a Pipeline with its own `qdrant_collection`, indexed file-by-file | `FileIndexer.index_file`, `run_pipeline_job`, `sync_pipeline` | `vector`, `IndexedFile` ledger |
| `core/knowledge_events.py` | In-process publish/subscribe for fanout progress, replayed by the SSE route | `publish`, `subscribe` | asyncio |
| `src/shared` | Settings, async engine, Redis list helpers, MinIO client, API-key auth | `config/settings.py`, `db/session.py`, `queue/client.py`, `storage/s3_client.py` | `platform-common` |

## 4. Retrieval backend components

| Component | Responsibility | Key files | Depends on |
|---|---|---|---|
| `apps/rag-api` | HTTP surface for search, retrieve, rerank, generate, chat, assistants, evaluation, datasets, prompts, guardrails, knowledge proxy | `rag_api/main.py`, `rag_api/routes/*.py` | every `libs/*` |
| `routes/chat.py` | The canonical chat turn: guard phases, pipeline call, persistence, metrics enqueue | `chat`, `chat_stream`, `_run_guardrails`, `_persist_chat_turn` | `rag-core`, `rag-db`, `rag_shared` |
| `routes/assistants.py` | Slug resolution through the pooled typed `IngestionClient`; passes the resolved pipeline snapshot into trace/session-close; OpenAI-compatible façade | `_resolve_assistant`, `assistant_chat`, `assistant_openai_completions` | ingestion API via `rag_shared.ingestion_client`, `rag-core` |
| `routes/evaluate.py` | Offline evaluation: datasets, coverage preview, run creation with tiers, prompt resolution and LiteLLM model-role resolution, run detail/compare, leaderboard, aggregate, stage diagnosis | `create_eval_run`, `get_dataset_coverage`, `_build_run_response`, leaderboard/compare routes | `eval-core`, `rag-db`, RQ |
| `routes/prompt_libraries.py` | Git-backed prompt libraries per Knowledge Product: versions, snapshot edits, diff, activation/materialization | create library/version, template mutations, `activate_version` | `prompt_library_repository`, `prompt_git`, `prompt_templates` |
| `routes/guard_libraries.py` | Git-backed guard-config libraries per Knowledge Product: versions, config snapshot edits, diff, activation/materialization into `guardrails_configs` | create library/version, config mutations, `activate_guard_library_version` | `guard_library_repository`, `prompt_git`, `guardrails_repository` |
| `routes/guardrails_evaluate.py` | Guard golden datasets and guard runs in `service` and `pipeline` mode (page Both = two runs) | `create_guardrails_eval_run`, `_import_dataset` | `eval-core`, `rag-db`, RQ |
| `routes/synthetic_datasets.py`, `routes/uploaded_datasets.py` | Dataset Fabric profiles, versions, copy-on-write synthetic regeneration, uploaded/manual datasets | `create_version`, `regenerate_version_dataset`, `upload_version_dataset` | `eval-core`, `rag-db`, MinIO |
| `routes/dataset_profiles.py` | Dataset Fabric profiles over `golden_datasets` rows: preview, item edit, delete | `upload_dataset`, `store_snapshot` | `eval-core`, `rag-db` |
| `routes/dataset_validator.py` | Appends OTLP-collected conversations to a profile's active version | same module | `conversation_turns`, MinIO |
| `routes/knowledge.py` | Proxies ingestion Knowledge Product CRUD; validates the `shared_contracts` wire shape | same module | ingestion API, `shared-contracts` |
| `routes/guardrails.py` | Guard config CRUD/read (including active-version filtering by Knowledge Product), catalog, on-fail options, trace and stats listing | `create_config`, `list_configs`, `list_traces` | guardrails service, `rag-db` |
| `routes/otlp.py`, `session_close.py` | Collector receiver writing `conversation_turns`; shared end-of-session routine | `receive_traces`, `close_session` | `rag-db` |
| `apps/eval-worker` | RQ jobs: `run_evaluation`, `compute_chat_metrics`, `run_guardrails_evaluation`, `run_synthesis` | `eval_worker/tasks.py` | `eval-core`, `rag-core`, `rag-db` |
| `libs/shared` (`rag_shared`) | Settings, chunk types, pooled/validated `IngestionClient` with metadata TTL cache, guardrail client, prompt overrides, OTel traces/metrics/logs and GenAI client spans | `config.py`, `types.py`, `ingestion_client.py`, `guardrails_client.py`, `tracing.py`, `metrics.py`, `logs.py`, `genai.py` | `platform-common`, `shared-contracts` |
| `libs/database` (`rag_db`) | ORM models (including prompt/guard libraries), repositories per domain, sync session factory, Alembic env | `models/*.py`, `repositories/*.py`, `services/database.py` | `rag_shared` |
| `libs/vector-core` | Read-only Qdrant (`QdrantStore`), OpenSearch BM25 (`lexical.py`), pgvector (`relational.py`), embedding and sparse clients, RRF | `qdrant_store.py`, `search.py`, `lexical.py`, `relational.py` | `platform-common`, `rag_shared` |
| `libs/retrieval-core` | Chooses the store(s) per strategy; returns `RetrievedChunk` | `retriever.py`, `kp_retriever.py` | `vector-core` |
| `libs/reranker-core` | LiteLLM reranker and `NoopReranker`, selected by `rerank_enabled`/`rerank_model` | `litellm_reranker.py`, `build_reranker` | `rag_shared` |
| `libs/generation-core` | Prompt assembly, answer generation, streaming, vision chunks, query rewrite | `prompt_builder.py`, `generator.py`, `vision_generator.py` | `rag_shared` |
| `libs/rag-core` | `RAGPipeline` (retrieve → rerank → guard filter → grade → generate → review), Adaptive routing, Structured RAG, `SessionMemory`, strategy resolution, sync-versioned retrieval result cache | `pipeline.py`, `assistant.py`, `reflection.py`, `session_memory.py`, `adaptive.py`, `structured.py`, `result_cache.py` | retrieval/reranker/generation libs, psycopg, Redis |
| `libs/eval-core` | Dataset parsing/storage, retrieval/rerank/generation/chat/conversation/strategy-extension metrics, judge-free context metrics, RAGAS+DeepEval judges, attribution, statistics, strategy-aware synthesis (structured preset, per-context scaling, structured-source guard), guard scoring, coverage preview, LiteLLM model-role catalog | `runner.py`, `ragas_client.py`, `coverage.py`, `model_catalog.py`, `statistics.py`, `strategy_metrics.py`, `synthesis.py`, `synthesis_constants.py`, `synthesis_strategy.py`, `guardrails_runner.py` | `rag-core`, `vector-core`, `rag-shared`, judge libraries |

## 5. Shared and out-of-process components

| Component | Responsibility | Key files | Depends on |
|---|---|---|---|
| `shared-libs/platform-common` | API-key dependency factory, dense and image embedding client, BM25 sparse client, Qdrant store and payload filter, SSRF guard, shared search vocabulary | `auth.py`, `embeddings/*`, `vector/*`, `ssrf.py`, `types.py` | `openai`, `qdrant-client`, `fastembed` |
| `shared-contracts` | Wire models and store contracts: Knowledge Product CRUD, `PipelineRuntimeRead`, pipeline/trace config, search hit, source record; store field lists, `STORE_CONTRACT_VERSION`, `STRUCTURED_META_TABLE`, `sync_version_key`; used by both backends | `knowledge.py`, `pipelines.py`, `storage.py`, `search.py`, `sources.py` | `pydantic` |
| `guardrails-service` | `/validate` and `/validate-config`; builds NeMo rails and Guardrails AI validators per phase; returns per-rail results, masked chunks, repaired text | `server.py`, `nemo.py`, `config.py` | `nemoguardrails`, `guardrails-ai`, LiteLLM |
| `otel` | Collector fanning spans to Arize AX and Langfuse, a redacted trace copy, metrics and logs to Grafana Cloud, and chat-turn spans to rag-api; Grafana assets live in `otel/grafana/` | `otel-collector-config.yaml`, `run-local-collector.py`, `grafana/apply.py`, `grafana/dashboards/*.json`, `grafana/alerts/rules.json` | external backends |
| `golden` | Bundled evaluation inputs: `dataset.json`, `guardrails-dataset.json`, `guardrails_rail_matrix.json`, `guardrails_resume_qa.json` | same files | none |

## 6. Frontend module map

Both apps share one shape: `AppLayout.tsx` owns the sidebar, the persistent page switch and the
route guards; `api.ts` is the hand-written fetch client; `index.css` holds the tokens.

Retrieval frontend (`rag-retrieval-chat-manager/frontend/src`):

| Area | Pages / modules | Client |
|---|---|---|
| Overview | `HomePage.tsx` | `api.ts` |
| Chat and knowledge | `ChatPage.tsx`, `KnowledgeStorePage.tsx`, `KnowledgeProductPage.tsx`, `PipelinesPage.tsx`, `PromptsPage.tsx` | `api.ts` |
| Monitoring | `EvaluationsPage.tsx`, `EvalRunDetailPage.tsx` | `api.ts` |
| Dataset authoring | `DatasetValidatorPage.tsx`, `UploadedDatasetsPage.tsx`, `SyntheticDatasetPage.tsx`, `GoldenEvaluationsPage.tsx` | `api.ts` |
| Guardrails | `GuardrailsConfigPage.tsx` (Git guard libraries), `GuardrailsTracesPage.tsx`, `GuardrailsEvaluationPage.tsx` | `api.ts`, `guardrailsEvalApi.ts` |
| Fabric viewer (legacy routes) | `BrowsePage.tsx`, `DirectoryPage.tsx`, `FileViewerPage.tsx`, `UploadPage.tsx` | `api.ts` |
| Shared components | `AppLayout`, `Breadcrumb`, `PageHeader`, `Pager`, `RowDrawer`, `StatusBadge`, `TriadPanel`, `MarkdownMessage`, `Icons`, `visualizers/*`, `Sources/FileBrowser` | props only |
| Hooks and utils | `hooks/useProductEvents.ts` (SSE), `utils/format.ts`, `utils/guardLabels.ts`, `questionTypes.ts`, `hash.ts` | `api.ts` |

Ingestion frontend (`rag-ingestion-manager/frontend/src`):

| Area | Pages / modules | Client |
|---|---|---|
| Overview | `HomePage.tsx` | `api.ts` |
| Fabric viewer | `BrowsePage.tsx`, `DirectoryPage.tsx`, `FileViewerPage.tsx` | `api.ts` |
| Sources | `SourcesPage.tsx`, `SourceDetailPage.tsx`, `components/Sources/*` | `api.ts` |
| Profiles and products | `IngestionProfilesPage.tsx`, `KnowledgeStorePage.tsx`, `KnowledgeProductPage.tsx` | `api.ts` |
| Fanout UI | `components/knowledge/LiveFanoutTimeline.tsx`, `hooks/useProductEvents.ts` | SSE endpoint |
| Destinations | `components/DestinationConfigFields.tsx`, `ConfigFields.tsx`, `visualizers/*` | props only |

The ingestion frontend still contains unreferenced copies of the retrieval pages (chat,
evaluations, guardrails). They are not routed in its `AppLayout` and must not be treated as part of
the ingress UI.

## 7. Component interaction rules

1. Ingestion never imports retrieval code and retrieval never writes Qdrant, OpenSearch, pgvector
   or RedisVL chunk keys. The only shared write surface is `platform-common` helpers.
2. Retrieval resolves a pipeline by calling `GET /api/pipelines/by-slug/{slug}` on the ingestion
   API; it stores no copy of `pipelines`, `knowledge_products` or destinations.
3. Guardrail policy lives in `guardrails_configs` in the retrieval database; execution lives in
   `guardrails-service`. `rag_shared.guardrails_client` is the only caller.
4. Dataset bytes live in `dataset-fabric`; only `eval-core.dataset_storage` reads or writes them.
5. All long work leaves the request path through RQ (`eval` queue) or the ingestion Redis lists.
6. `eval-core` is imported by both `rag-api` (dataset routes) and `eval-worker` (runs); it is the
   only place metric definitions exist.
7. Prompt and guard libraries share `rag_shared.prompt_git`; activation materializes active rows,
   and runtime routes read materialized rows only.
8. Structured ingestion writes tables only through the relational destination and preserves the
   `chunks` table; retrieval-side Structured RAG executes generated read-only SQL only.

## Recreate checklist

- [ ] Two backends, two frontends, `guardrails-service`, `otel` and `golden` exist at the paths above.
- [ ] Retrieval is a uv workspace with `libs/*` and `apps/*`; `uv sync --all-packages` resolves it.
- [ ] `rag_shared` is the only library both apps import directly for settings and types.
- [ ] Ingestion owns parsing, chunking, embedding, structured table loading and every destination write.
- [ ] Retrieval reads stores only and resolves assistants over HTTP.
- [ ] `platform-common` is a path dependency of the ingestion backend and of `rag-shared`.
- [ ] Both backends and retrieval libs consume `shared-contracts` wire/store models, and `scripts/e2e_kp_contract.py` confirms the HTTP wire payload matches.
- [ ] `otel/grafana/apply.py --dry-run` validates the four dashboards and seven alert rules; collector pipelines match the active routes (Arize AX, Langfuse, Grafana Cloud, feedback), with `traces/grafana` redaction and `noDataState: OK` alerts.
- [ ] The ingestion frontend routes only the five ingress areas; the retrieval frontend routes the
      full NAV list in `AppLayout.tsx`.
- [ ] `routes/prompt_libraries.py` and `routes/guard_libraries.py` share `prompt_git.py`, and activation materializes active rows.
- [ ] `libs/rag-core/structured.py` and `adaptive.py` implement the two later assistant strategies; `core/structured_loader.py` loads structured tables.
