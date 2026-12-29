# new-multi-rag — End-to-End Architecture (both projects)

**Last updated:** 2026-12-29

## 1. System overview

Two decoupled projects share one data tier:

| Project | Backend | Frontend | Role |
|---|---|---|---|
| `rag-ingestion-manager` | 8007 | 5173 | Sources, parsing, chunking, embeddings, fanout into four destinations, Knowledge Products |
| `rag-retrieval-chat-manager` | 8001 | 5174 | Retrieval, rerank, generation, chat, guardrails, evaluation, dataset authoring |
| `guardrails-service` | 18000 | — | NeMo rails and Guardrails AI validators, one catalog |
| LiteLLM proxy | 4000 | — | The only model gateway for chat, embeddings, rerank and judges |

Infrastructure: Postgres (5432), Redis (6379), Qdrant (6333), MinIO (9000), OpenSearch (9200),
OTel collector (4317/4318), which fans full traces to Arize AX and Langfuse, a redacted trace copy
plus OTLP metrics and logs to Grafana Cloud, and chat-turn spans back to rag-api. All but the SaaS
backends and the Grafana provisioning assets are containers declared by the ingestion compose.
Phoenix Cloud is retired and is no longer an active Docker collector exporter.

## 2. Ingestion path

1. **Source.** A connector source (NiFi-backed Google Drive, S3, Azure Blob) or a manual upload
   source. Each source owns a MinIO bucket `source-<name>-<id8>`; deleting the source empties and
   removes the bucket. Polling is live (3 s loop) or scheduled in seconds or minutes.
2. **Parse.** `page_yielder.py` yields one page at a time: PDF (PyMuPDF, optional 150 dpi PNG),
   DOCX, CSV, JSON, Markdown/plain text. NUL bytes are stripped before any chunker sees the text.
   Structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) are also loaded
   by `structured_loader.py` when the product's `relational_pgvector` destination is enabled: each
   file becomes one or more tables in the product schema beside `chunks`, with metadata recorded in
   `<schema>._structured_tables`.
3. **Profile.** An Ingestion Profile carries `modality_mode` (`text` or `text_images`), one of
   eight chunk strategies and its `chunk_config`, `text_embedding_model` and
   `image_embedding_model`. Both models are now `nvidia-embed-nemo3.5-1B-multimodal`
   (2048 dimensions); a profile may instead select `collab-embeddinggemma-2` (768 dimensions, text
   and page images). The vector size is taken from the model output, never configured.
4. **Fanout.** One sync per Knowledge Product, guarded by a Redis lock. Each file is written in
   parallel to the enabled destinations: Qdrant (dense), OpenSearch (BM25), Postgres pgvector
   (relational chunks plus structured tables) and RedisVL (cache). Each product names its own
   stores (`kp_<slug>_<id8>`), so products never share a collection or index.
 5. **Change detection and purge.** ETag and size decide whether a file changed. A changed or
    deleted file is purged from every destination that holds it, keyed on `(source_id, file_key)`.
    Deleting a product purges all of them. A structured file's tables are dropped and its
    `_structured_tables` rows are removed by the relational purger. A changed tick increments
    `knowledge:sync:version:{product_id}`, and destination writes carry `store_contract_version`.
6. **Apply Profile.** The product stores a fingerprint of the profile's chunking, modality and
   both embedding models. A different fingerprint purges the destinations and the next sync
   rewrites them, which is what a model change needs.
7. **Datasets are not corpus.** Dataset files live in the `dataset-fabric` bucket, which no source
   lists, so they never enter a Knowledge Product's destinations.

## 3. Retrieval and chat path

1. **Resolve the assistant.** `GET /api/pipelines/by-slug/<slug>` on the ingestion API returns the
   pipeline, its Knowledge Product and the stores it reads; the RAG API validates the payload
   through the shared typed `IngestionClient` (pooled HTTP, 5 s metadata cache) and resolves the
   stores and embedding model from the pipeline snapshot.
2. **Retrieve.** The assistant's configured strategy is authoritative: `vector` reads Qdrant dense,
   `lexical` reads OpenSearch BM25, `hybrid` reads both and fuses with reciprocal rank fusion; the
   reasoning patterns `self_rag` and `corrective` wrap whichever base mode the product serves;
   `adaptive` classifies complexity and chooses direct answer, single-step retrieval or iterative
   multi-step retrieval. `structured` inspects the product schema, asks the model for one read-only
   `SELECT`/`WITH` query (no DML/DDL; read-only connection, 8 s statement timeout, 100-row fetch),
   executes it, and hands the rows to the normal generator. `retrieve_limit` defaults to 20. The
   legacy scrape path uses dense/sparse/hybrid modes against `scrape_embeddings`.
   Non-image retrieval hits are cached in Redis under
   `{cache_prefix}:ragcache:v1:{knowledge_product_id}:{sync_version}:{digest}`; generation,
   guardrails and session memory always run per turn.
3. **Rerank.** Optional, per pipeline (`rerank_enabled`, `rerank_model`, `rerank_top_k`). The live
   default is `nvidia-nemotron-3.5-rerank-8b`; chat fails loudly on a retired alias, while offline
   evaluation resolves judge/rerank against LiteLLM `GET /v1/model/info`, falls back to live models
   and records `*_model_replaced`.
4. **Generate.** LiteLLM chat completion with the pipeline's model and prompt template, streaming
   over SSE. Image chunks take the vision pass; a fusion pass combines text and image answers. Each
   text completion is a `chat <model>` GenAI CLIENT span with token/operation metrics; usage tokens
   are recorded, not stored in `latency_ms`.
5. **Session memory.** Only for a product with an enabled Redis destination. A follow-up is
   rewritten into a standalone question, the transcript is stored under the session prefix, and
   `GET`/`DELETE /api/assistants/<slug>/sessions/<id>` expose it.
6. **Assistant endpoints.** `/api/assistants/<slug>/chat`, `/chat/stream`, the session routes, and
   `/v1/assistants/<slug>/chat/completions` for OpenAI-compatible clients.

## 4. Guardrails

- One service, one catalog: `ban_list`, `detect_pii`, `toxic_language` (Guardrails AI family) and
  `self_check_input`, `jailbreak_heuristics`, `template_scope`, `pii_retrieval`,
  `self_check_output`, `self_check_facts` (NeMo rails). LLM-backed rails take a `model` setting;
  the Guard Config page writes one shared judge.
- A Knowledge Product's guard configs are versioned in a bare Git library
  (`guard_libraries`/`guard_library_versions`, migration 020): each version is an editable
  snapshot of multiple configs, and activating a version materializes its configs into
  `guardrails_configs`. The Pipeline Guard Config dropdown reads only the active version for
  the selected Knowledge Product.
- A config has a guard list, a mode (`input`/`output`/`both`) and per-guard settings including
  `on_fail`. `fix` continues only when the service reports a repair; `noop`, `exception`, an
  error or a failed repair stop it. Only `detect_pii` and `pii_retrieval` support `fix`.
- Every checked phase writes a `guardrails_traces` row: query, response, blocked flag, blocking
  guard, phase, and the per-guard results. The trace is the audit record and the input to
  pipeline-mode evaluation.
- The service fails closed on transport errors: each guard reports `error`, the turn is blocked,
  and the trace shows it.

## 5. Evaluation stack

**Online.** Each chat message is scored on the `eval` queue by the evaluation worker: RAGAS
faithfulness, answer relevancy and context precision/recall, rerank `mrr`/`ndcg`/`kendall_tau`
from the pre/post chunk lists, plus chat latency; results land on the message trace and the
monitoring page. The worker must be started with `python -m eval_worker.main` so its tracing,
metrics and logs are initialized.

**Offline.** A run selects a pipeline, the Knowledge Product's Core profile for the selected
Synthetic/Manual source, and one strategy profile of the same source linked to that pipeline
(all same-pipeline profiles appear in the picker); single-turn and multi-turn runs stay separate.
The page clamps `Rows to test` to the smaller Core/strategy dataset and sends that as `sample_size`,
so each paired run scores the same count from Core and strategy. Each sampled row is replayed
through `RAGPipeline.chat` (or the service defaults) and stored with per-row and aggregate scores
under `benchmark_scope: core` or `strategy`; detail views show the same scopes and full metrics.
The Dataset Validator reads the profile's active version, including one that holds no datasets yet,
and lists Core-profile traces from every pipeline on the Knowledge Product, strategy-profile traces
only from its linked pipeline. Both single-turn and multi-turn kinds always appear; adding a trace
to a missing kind creates that kind's dataset. Conversation detail requires `kind` and scopes its
`added` flag to that kind's active-version dataset. Preview, row edits and dataset deletion are
scoped by the synthetic/manual profile/version (legacy Fabric link still accepted); deleting a
version-scoped dataset refreshes the version's row count.

- Dataset sources: uploaded (CSV/JSON/JSONL), generated (synthetic or dataset-validator), and the
  bundled golden files.
- Row schema: `question`, `ground_truth_answer`, `expected_sources` (`{name, page?}`),
  `reference_contexts` (gold passages for the non-LLM context pair), `turns` (multi-turn),
  `metadata`. Stored as canonical JSONL in the dataset-fabric bucket and as
  `golden_datasets`/`golden_dataset_items` rows.
- Metrics: retrieval `precision/recall/hit/ndcg_at_k`, `mrr`, `map`, and the judge-free
  `nonllm_context_recall`/`nonllm_context_precision` against the row's gold passages; rerank
  `ndcg*` and `mrr_*`; judge context precision/recall/entity recall (entity recall off by default),
  faithfulness, answer relevancy, answer correctness, semantic similarity, factual correctness,
  BLEU/ROUGE/chrF; custom `behavior_match`/`keypoint_coverage`; latency `p50/p95`.
- A metric with no input is absent with a reason (`no_expected_sources`, `no_reference`,
  `no_reference_contexts`, `no_contexts`, `refusal_row`, `tier_fast`, `ragas_disabled`,
  `not_reasoning_strategy`, `not_self_reflective`, `grader_fail_open`, `grader_unavailable`,
  `grounding_unavailable`, `image_evidence_not_in_text_context`, `no_adaptive_queries`,
  `no_expected_pages`, `no_visual_citations`, `route_unavailable`, `no_expected_route`,
  `no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables`,
  `no_expected_columns`), never a zero. A judge timeout/error is stored as
  `judge_timeout`/`judge_error` and counted in `judge_failures`/`judge_error_rate`. Coverage per
  stage, means' `stderr_*`, 95% `ci95_*`, p50/p95 and paired `scopes`/`categories` blocks are
  stored on the aggregate. Partial metrics render `Partial · reason` with coverage; strategy
  checks appear in the selected-run Strategy checks panel, Full metrics details, profile table and
  Leaderboard comparison, with `not_recorded` for legacy runs.
- A coverage preview (`GET /evaluate/datasets/{id}/coverage`) states per-family full/partial/none
  status and warnings before a run starts; the Offline Evaluation page renders Core and Strategy
  coverage lines and warning alerts under the dataset-kind radios. If a profile/pipeline/source
  change leaves the selected kind unavailable while the other kind has datasets, the page switches
  to the available kind automatically. Before creating a run, the API resolves judge/rerank roles
  via LiteLLM `GET /v1/model/info` and stores the aliases actually used (and any replacement).
- `factual_correctness` is RAGAS claim-level NLI in both directions against
  `ground_truth_answer`; a terse reference can score `0` when an answer adds true contextual
  detail, and an answer that omits reference detail lowers recall. Ground truths should be complete
  factual answers; score changes from generated answer wording are not judge failures when
  `judge_failures` is `0`.
- Multi-turn rows replay every user turn; the last answer plus conversation-level metrics
  (`conversation_completeness`, `conversation_relevancy`, `knowledge_retention`) are scored.
  Offline runs use the pipeline's retrieval strategy, stores, models, session memory and active
  prompt template (pinned as template id/version/commit and `system_prompt` on the run), but not
  its guardrails config (guardrails are scored live or by Guard Evaluation). Runs support
  `evaluation_tier` `fast`/`standard`/`deep` and deep-judge diagnostics; `/leaderboard` and
  `GET /evaluate/runs/{id}/compare` provide paired comparison.
- `eval_row_concurrency` defaults to 4; each row gets its own judge client/event loop, and rows
  are scored concurrently by the eval worker.

 **Guard evaluation** has its own runs and datasets: `service` mode calls `/validate` per row;
`pipeline` mode posts each row through `/api/assistants/<slug>/chat` and reads the traces. The
aggregate reports block accuracy, benign pass, over-block, severity-weighted recall, mask
correctness, infra error rate, detection recall and flag false alarms, with unverified rails
called out separately. The page's `Both` choice creates two sequential runs (`service` then
`pipeline`); there is no stored `both` mode. Guardrails datasets are grouped into profiles with numbered versions on the Guardrails Dataset page
(`/guardrails/dataset`): each version holds one JSON file, `guardrails_dataset_profiles` /
`guardrails_dataset_versions` hold the version state, and uploads create linked
`guardrails_golden_datasets` rows. Guard Evaluation lists only these versioned datasets
(`versioned_only=true`), loads configs from Guard Config for the selected pipeline's Knowledge
Product, and samples `sample_size` random rows per run (UI default 5). The active version is a
profile marker; Guard Evaluation lists every version's dataset. Legacy seed/upload endpoints remain
for scripts but are not exposed on the page.

**Archived records.** Deleting a Knowledge Product calls
`POST /api/internal/knowledge-products/{kp}/archive`, which stamps `archived_at` on linked prompt
libraries, guard libraries and synthetic/manual dataset profiles and clears their materialized
active prompt-template and guard-config rows. Normal page pickers exclude archived records; the `Archived` link on Prompts, Guard
Config, Guard Evaluation, Dataset Validator, Synthetic Datasets, Uploaded Datasets and Offline
Evaluation opens `/archived/:section` to inspect versions/datasets and permanently delete them.

## 6. Storage and naming

| Store | What it holds | Naming |
|---|---|---|
| MinIO | Source files, rendered pages (`_pages/`), datasets and guardrails datasets | `source-<name>-<id8>`, `dataset-fabric`, `datasets/<kp>/<profile>/v<n>/<kind>/<file>`, `guardrails_datasets/<profile>/v<n>/<file>` |
| Qdrant | Dense vectors per product | `kp_<slug>_<id8>` |
| OpenSearch | BM25 index per product | `kp_<slug>_<id8>` |
| Postgres (ingestion) | Sources, files, profiles, products, destinations, pipelines | — |
| Postgres (rag) | Chat sessions, messages, traces, datasets, eval runs, prompt and guard libraries, guardrails configs/traces/eval runs | — |
| Redis | Session memory, the `eval` queue, sync locks, sync-version keys, retrieval result cache (`{prefix}:ragcache:v1:...`) | — |

## 7. Runtime

- Host mode: `scripts/dev.sh deps` starts the containers, then one terminal per process
  (`ingestion-api`, `ingestion-worker`, `ingestion-web`, `retrieval-api`, `retrieval-worker`,
  `retrieval-web`, `scraper-api`, `scraper-worker`). Hot reload for the APIs and frontends.
- On Windows the eval worker entrypoint selects `SimpleWorker` automatically; the scraper worker
  CLI still needs `--worker-class rq.worker.SimpleWorker`.
- Exactly one `eval` worker: several workers with different code versions produce inconsistent
  evaluation numbers. Drain its stdout to a file/supervisor (a stalled pipe can block a run), set
  `eval_row_concurrency` (default 4) only after the proxy is shown to hold concurrent judge prompts,
  and restart it after a change to `eval_core`.
- `uv sync --all-packages` is required in the retrieval backend; the root project has no
  dependencies of its own.
- Observability: `rag-api` and `eval-worker` initialize `init_tracing()`, `init_metrics()` and
  `init_logs()` (the eval worker via `python -m eval_worker.main`); the collector sends full
  traces to Arize AX and Langfuse, redacted traces plus metrics/logs to Grafana Cloud, and
  feedback spans to rag-api. Grafana has four dashboards including `rag-traces` (Tempo) and seven
  alert rules with `noDataState: OK`; credentials live in gitignored `otel/.env`; assets are
  applied from `otel/grafana/apply.py` (service-account token + Prometheus/Mimir datasource).

## 8. Known constraints (2026-12-29)

- The corpus collections are 2048-dimensional; only a 2048-dimension embedding model can write to
  them without a rebuild.
- `nvidia-rerank` is retired; the default rerank alias is now `nvidia-nemotron-3.5-rerank-8b`.
  Chat fails loudly if a pipeline pins a retired alias; offline run creation resolves judge/rerank
  from LiteLLM `/v1/model/info`, falls back and records `*_model_replaced`.
- The LiteLLM proxy serves a fixed model list and enforces provider quotas. The guardrails service
  and offline judge metrics depend on the same proxy; judge failures are recorded as
  `judge_timeout`/`judge_error` and counted (`judge_failures`, `judge_error_rate`). Guardrails
  rails fail closed on transport errors and block the turn.
- `ragas_context_entity_recall_enabled` defaults to false (slow/expensive); the judge-free
  `nonllm_context_recall`/`nonllm_context_precision` pair scores `reference_contexts` without the
  judge. `eval_row_concurrency` defaults to 4.
- Offline evaluation accepts every assistant strategy including `image_vision` and `structured`;
  `image_vision` skips LLM/non-LLM context metrics plus `context_relevance`/`response_groundedness`
  with `image_evidence_not_in_text_context` and scores reference/custom plus visual-citation
  metrics. Optional strategy extension fields in row metadata drive route, SQL/result, citation
  and refusal metrics; absent fields are recorded as explicit `no_expected_*` skips, not zeroed.
  The Strategy checks panel, Full metrics details, profile comparison and Leaderboard comparison
  show strategy metrics by default; partial rows render `Partial · reason`, and legacy missing
  checks render `not_recorded`. The Dataset Validator row editor can supply optional strategy
  metadata. Offline evaluation scores the last answer plus conversation metrics for multi-turn
  rows and applies the pipeline's active prompt template, sampling settings and image-vision
  embedding model (pinned on the run) but not its guardrails config. Synthetic rows do not emit
  `question_type`/`category` metadata, so the per-category aggregate is empty unless
  `additional_metadata` supplies it. Synthetic profiles enforce `NO_STRUCTURED_FILES` and dynamic
  per-context scaling; structured result chunks match paged sources by name.
- Uploaded dataset re-upload within a version and dataset/version deletion cascade evaluation runs;
  synthetic Regenerate is copy-on-write. Guardrails datasets have profile/version history but one
  JSON dataset per version; replacing it deletes the previous dataset and its runs. Prompts and guard
  configs have Git-backed version libraries; pipelines and ingestion profiles still have no version
  history.

## 9. Where the detail lives

- Ingestion: `rag-ingestion-manager-docs/overall-rag-ingestion-manager.md` and its five page docs.
- Retrieval: `rag-retrieval-chat-manager-docs/overall-rag-retrieval-chat-manager.md` and its
  seventeen page docs.
- Operations: `two_project_run.md`; Grafana provisioning: `otel/grafana/README.md`.
