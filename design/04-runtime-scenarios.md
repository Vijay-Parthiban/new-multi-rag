# 04 — Runtime Scenarios

Purpose: trace the main flows that move the system, step by step, with the function and table each
step touches.

## 1. Source sync → parse → chunk → embed → fanout

Trigger: a source connector poller or the APScheduler cron (`sync_all_enabled_sources`) syncs a
connector into the source's MinIO bucket, then kicks the product poller.

```
connector (Drive/NiFi/Airbyte)
  │ sync_source_from_pathway → adapter
  ▼
MinIO source-<name>-<id8>              sources, source_connectors
  │ _trigger_pipeline_syncs
  ├─▶ enqueue_sync_run → sync_pipeline (legacy single Qdrant)
  └─▶ sync_knowledge_product → Redis lock knowledge:sync:lock:<product>
        ▼
    execute_universal_fanout_sync
      ├─ list_objects, diff etag/size       knowledge_product_files
      ├─ iter_file_pages                    (parse)
      ├─ _chunk_pages / chunk_text          (chunk)
      ├─ _embed_records / _embed_image_records
      └─ _fanout_to_destination × enabled destinations
           ├─ _write_qdrant      kp_<slug>_<id8>
           ├─ _write_opensearch  kp_<slug>_<id8>
           ├─ _write_postgres    schema kp_<slug>_<id8>, table chunks
           └─ _write_redis       kp:<slug>:<id8>
```

| # | Step | Function / route | Table or store |
|---|---|---|---|
| 1 | Poll sources due now | `sync_all_enabled_sources` (`clients/source_sync.py`) | `sources`, `source_connectors` |
| 2 | Pull connector output into the source bucket | `sync_source_from_pathway` → `_do_sync_source_from_pathway` → `gdrive_sync` / `nifi_sync` / `airbyte_connector` | MinIO `source-<name>-<id8>` |
| 3 | Kick linked products and pipelines | `_trigger_pipeline_syncs` → `enqueue_sync_run` and `sync_knowledge_product` | `pipeline_sources`, `knowledge_product_sources`, Redis list `ingestion:sync:jobs` |
| 4 | Take the product lock and mark status | `sync_knowledge_product` (`core/knowledge_sync.py`) | Redis `knowledge:sync:lock:<product>`; `knowledge_products.status = syncing` |
| 5 | Diff bucket objects by ETag and size | `execute_universal_fanout_sync` (`core/universal_fanout.py`) | `knowledge_product_files` (`file_key`, `etag`, `size_bytes`, `destinations_synced`) |
| 6 | Purge a changed file from stores that already hold it | `_PURGERS[dest_type]` → `_purge_qdrant` / `_purge_opensearch` / `_purge_postgres` / `_purge_redis` | Qdrant, OpenSearch, Postgres, Redis |
| 7 | Parse the bytes into pages | `iter_file_pages` (`core/page_yielder.py`); `_page_image_records` for `text_images` writes `_pages/<file_key>/page-00000.png` | source bucket `_pages/` |
| 8 | Resolve chunk settings from the profile | `_resolve_chunking`, `_resolve_chunk_strategy`, `_resolve_chunk_config` | `knowledge_products.ingestion_profile_id` → `ingestion_profiles` |
| 9 | Chunk | `_chunk_pages` → `chunk_text`, `chunk_textual`, `chunk_parent_child`, `chunk_sentence_window`, `chunk_page` | `ingestion_profiles.chunk_config` |
| 10 | Embed what a destination needs | `_embed_records` (text model), `_embed_image_records` (multimodal model) | LiteLLM embeddings |
| 11 | Fan out concurrently | `_fanout_to_destination` → `_sync_fanout_to_destination` → `_WRITERS[dest_type]` | `knowledge_product_destinations.config` |
| 12 | Record per-store results and close the tick | `row.destinations_synced`, `row.status`, `publish("destination_done"/"file_failed")`; `product.status = idle`, `publish("tick_done")` | `knowledge_product_files`, `knowledge_product_destinations`, `knowledge_products` |
| 13 | Delete objects that left the bucket | delete sweep in `execute_universal_fanout_sync` → `_PURGERS` | `knowledge_product_files` row deleted |

For a structured file (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) and an enabled
`relational_pgvector` destination, the same file loop calls
`structured_loader.load_structured_file` after page extraction and before chunking. It creates tables in the product
schema beside `chunks`, records `(table_name, file_key, source_id, format, row_count)` in
`<schema>._structured_tables`, and returns the table names. The file still goes through the normal
page/chunk/embedding fanout so lexical/vector destinations can index its text. A changed or deleted
structured file invokes `purge_structured_file` from `_purge_postgres`, dropping its old tables and
metadata rows before the next load.

The legacy Pipeline path (`sync_pipeline`, `run_pipeline_job`, `FileIndexer.index_file`) writes one
Qdrant collection named by `pipelines.qdrant_collection` and records hashes in `indexed_files`. It
runs alongside the product fanout but does not share its ledger.

## 2. Chat turn

Trigger: `POST /chat`, `POST /chat/stream`, `POST /api/assistants/{slug}/chat`, or the
OpenAI-compatible `/v1/assistants/{slug}/chat/completions`.

```
client → chat(): _session_memory → SessionMemory.load
  │ pipeline.from_request → PipelineConfig; rag_pipeline_span("rag.chat")
  ├─ _run_guardrails(phase="input") ─▶ /validate ─▶ guardrails_traces
  │    blocked → _persist_chat_turn(_blocked_answer) → return
  ▼
RAGPipeline.chat
  ├─ _effective_query → Generator.rewrite_query
  ├─ Retriever.retrieve → KpRetriever (vector/lexical/relational/RRF)
  ├─ build_reranker().rerank
  ├─ _retrieval_guardrail (mask or GuardrailBlocked)
  ├─ _grade_passages (self_rag / corrective)
  ├─ Generator.generate; _review_answer (self_rag)
  ▼
_run_guardrails(phase="output") → block or repaired answer
  ▼
_persist_chat_turn: chat_sessions, chat_messages, chat_pipeline_traces,
                    chat_message_metrics + queue eval_worker.tasks.compute_chat_metrics
memory.append(user, assistant)
```

| # | Step | Function | Table |
|---|---|---|---|
| 1 | Resolve assistant (assistant routes only) | `_resolve_assistant` → `GET /api/pipelines/by-slug/{slug}`; `stores_for_product`, `resolve_strategy` | `pipelines`, `knowledge_products` (ingestion DB, read) |
| 2 | Build config and load history | `RAGPipeline.from_request`, `PipelineRequest.to_config`; `SessionMemory.load` → `{prefix}:memory:{session_id}` | Redis list |
| 3 | Input rail | `_run_guardrails` → `run_guardrails_phase` → `/validate`; `check_blocked` | `guardrails_configs` read, `guardrails_traces` write |
| 4 | Resolve follow-up | `RAGPipeline._effective_query` → `Generator.rewrite_query` | none |
| 5 | Retrieve | `Retriever.retrieve` → `KpRetriever.retrieve`; `search_scrape_chunks` for legacy | Qdrant `kp_*`, OpenSearch `kp_*`, Postgres schema `kp_*` |
| 6 | Rerank | `build_reranker` → `LiteLLMReranker.rerank` or `NoopReranker` | none |
| 7 | Retrieval rail | `_retrieval_guardrail._filter` → `_run_guardrails(phase="retrieval")`; `chunk.model_copy(update={"content": masked})` | `guardrails_traces` |
| 8 | Agentic grading | `_grade_passages` → `rag_core.reflection.grade_relevance` | none |
| 9 | Generate | `Generator.generate` → `build_rag_prompt` → LiteLLM chat | none |
| 10 | Self-reflective review | `_review_answer` → `answer_is_grounded`, then one regenerate | none |
| 11 | Output rail | `_run_guardrails(phase="output")` with `chunks` for `self_check_facts` | `guardrails_traces` |
| 12 | Persist | `_persist_chat_turn` → `ChatRepository.create_session`, `add_message`, `save_pipeline_trace`, `create_pending_metrics` | `chat_sessions`, `chat_messages`, `chat_pipeline_traces`, `chat_message_metrics` |
| 13 | Queue metrics and remember | `queue.enqueue("eval_worker.tasks.compute_chat_metrics", message_id)`; `SessionMemory.append` | Redis queue `eval`, Redis list TTL 86400 s |
| 14 | Online metrics and collected turn | `compute_chat_metrics` → `compute_chat_pipeline_metrics`, `emit_otel_synthetic_trace`; collector `POST /otlp/v1/traces` → `ConversationTurnRepository.insert_turns` | `chat_message_metrics`, `conversation_turns` |

Strategy branches differ before generation: `adaptive` classifies complexity and may answer directly
or run iterative retrieval; `structured` inspects the product schema, generates one read-only
`SELECT`/`WITH`, executes it with a read-only connection / 8 s timeout / 100-row cap, and replaces
the retrieved chunks with the result rows before calling the normal prompt builder. `self_rag` and
`corrective` grade passages between retrieval and generation; `image_vision` sends page images to
the vision generator.

A blocked turn skips generation and stores no memory. `chat_stream` runs the same pipeline through
`RAGPipeline.stream_chat` and yields tokens; it persists once at the end.

Each text completion is wrapped in `rag_shared.genai.llm_span`, which emits a `chat <model>` CLIENT
span with `gen_ai.*` model/finish/token attributes and records the GenAI duration and token
metrics. The `rag-api` and `eval-worker` processes call `init_tracing()`, `init_metrics()` and
`init_logs()` at startup; the eval worker must be started through `python -m eval_worker.main`,
which initializes all three signals and selects `SimpleWorker` on Windows. Log lines export to the
collector redacted (bearer tokens and credential pairs) and truncated at 8000 characters.

## 3. Offline evaluation run

Trigger: `POST /evaluate/runs` with `dataset_id` and `EvalRunConfig`. The Offline Evaluation
page first filters the dataset picker to the selected pipeline's Knowledge Product and the active
Synthetic/Manual source tab (one Core profile plus every same-source strategy profile linked to the
pipeline), clamps `Rows to test` to the smaller available dataset, and sends that clamped value as
`sample_size` with the Core dataset in `paired_dataset_id`. Single-turn and multi-turn runs remain
separate.

```
GET /evaluate/datasets/{id}/coverage → preview_coverage(rows)   before a run
POST /evaluate/runs → create_eval_run
  │ validate request/dataset; resolve defaults,
  │   pipeline embedding models (image_embedding_model for image_vision), model_settings + session
  │   memory; resolve paired Core/strategy datasets
  │ resolve judge/rerank via eval_core.model_catalog (LiteLLM /v1/model/info;
  │   fallback model + replaced alias recorded on the run)
  │ EvaluationRepository.create_run(config)      evaluation_runs (queued)
  │ queue.enqueue("eval_worker.tasks.run_evaluation", run_id)
  ▼
run_evaluation
  ├─ mark_run_running; list_dataset_items(_sample by sample_size/seed; paired rows carry
  │   benchmark_scope core/strategy)
  └─ per row (ThreadPool, row_concurrency default settings.eval_row_concurrency = 4):
       create_run_item                           evaluation_run_items
       GoldenItemEvaluator.evaluate_item
         ├─ RAGPipeline.chat (retrieval strategy + models + pinned prompt template; guardrails not applied)
         ├─ compute_retrieval_metrics / compute_rerank_metrics
         │    + nonllm_context_recall / nonllm_context_precision from reference_contexts
         ├─ compute_row_metrics: RAGAS judge calls in one event loop; judge failures recorded
         └─ compute_custom_metrics
       save_run_item_result; emit_otel_synthetic_trace
  ▼
aggregate_run_metrics → mark_run_completed         evaluation_runs
  (means + stderr/ci95, coverage, skipped, judge_failures/judge_error_rate)
```

| # | Step | Function | Table |
|---|---|---|---|
| 1 | Resolve models and enqueue the run | `create_eval_run` (`routes/evaluate.py`): `resolve_model` for judge/rerank via `GET /v1/model/info`; stores replacements + pinned `ragas_enabled`; `queue.enqueue(...)` | `evaluation_runs` (`status=queued`, `config`); Redis queue `eval` |
| 2 | Start | `run_evaluation` → `mark_run_running` | `evaluation_runs` |
| 3 | Load rows and sample | `list_dataset_items`, `_sample` | `golden_datasets`, `golden_dataset_items` |
| 4 | Optional multi-turn replay | `GoldenItemEvaluator._run_conversation`; `SessionMemory.load/append/clear` | Redis session list |
| 5 | Run the pipeline | `GoldenItemEvaluator.evaluate_item` → `RAGPipeline.chat`; uses strategy/stores/models and the resolved pinned prompt template, not the pipeline's guardrails config | Qdrant / OpenSearch / Postgres read |
| 6 | Score retrieval and gold passages | `compute_retrieval_metrics` + `nonllm_context_recall` / `nonllm_context_precision` against `reference_contexts` | none |
| 7 | Score rerank | `compute_rerank_metrics` (MRR before/after, nDCG, Kendall tau) | none |
| 8 | Judge wave | `compute_row_metrics` → `calculate_row_metrics_async` gathers retrieval/generation/triad judge calls in one loop; a failed call is recorded as `judge_timeout`/`judge_error` | none |
| 9 | Dataset-specific checks | `compute_custom_metrics` (behavior match, keypoint coverage) | `golden_dataset_items.metadata` |
| 10 | Record and trace the row | `save_run_item_result`; `emit_otel_synthetic_trace` → collector | `evaluation_run_items`; OTel → Arize AX/Langfuse/Grafana Cloud (metrics/logs; redacted traces) |
| 11 | Aggregate and close | `aggregate_run_metrics` (means + `stderr_*`/`ci95_*`, coverage, skipped union, `judge_failures`, `judge_error_rate`), `mark_run_completed` or `mark_run_failed` | `evaluation_runs` |
| 12 | Read on the page | `GET /evaluate/runs/{run_id}` → `get_run_progress`, `list_run_item_metrics`, `_run_diagnosis` | `evaluation_runs`, `evaluation_run_items` |

A missing input never becomes a zero: `runner._score` writes `skipped: {metric: reason}` into each
metric block (reasons include `no_expected_sources`, `no_reference`, `no_reference_contexts`,
`no_contexts`, `refusal_row`, `judge_timeout`, `judge_error`, `tier_fast`, `ragas_disabled`,
`not_reasoning_strategy`, `not_self_reflective`, `grader_fail_open`, `grader_unavailable`,
`grounding_unavailable`, `image_evidence_not_in_text_context`, `no_adaptive_queries`,
`no_expected_pages`, `no_visual_citations`, `route_unavailable`, `no_expected_route`,
`no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables`,
`no_expected_columns`), and `aggregate_run_metrics` reports coverage beside each mean. A metric
with some scored and some skipped rows renders as `Partial · reason`; the selected-run Strategy
checks panel and Full metrics details show strategy-specific metrics/skips (legacy checks render
`not_recorded`), and structured result chunks match paged sources by name. `GET /evaluate/datasets/{id}/coverage`
runs the pure `eval_core.coverage.preview_coverage` over row dicts before a run and returns
per-family `full`/`partial`/`none` statuses plus warnings; the page renders it under the
dataset-kind radios without blocking a run.

## 4. Guard evaluation run

Trigger: `POST /guardrails-evaluate/runs` with `dataset_id`, `guardrails_config_id`,
`mode = service | pipeline`, `pipeline_slug` for pipeline mode, and `sample_size` (the page's
random-row count, default 5). The page lists versioned datasets from Guardrails Dataset, loads
active configs from Guard Config for the selected pipeline's Knowledge Product, and its `Both`
choice issues one `service` run and then one `pipeline` run; there is no stored `both` mode.

```
POST /guardrails-evaluate/runs → create_guardrails_eval_run
  │ snapshot config; create_run(mode, pipeline_slug)   guardrails_eval_runs
  │ queue.enqueue("eval_worker.tasks.run_guardrails_evaluation", run_id)
  ▼
run_guardrails_evaluation: mark_running; per row _score_guardrails_row
  ├─ service  → evaluate_guardrails_item → /validate
  └─ pipeline → evaluate_guardrails_via_pipeline
                 POST /api/assistants/{slug}/chat
                 _guardrail_traces → list_traces_for_query
  ▼
save_run_item → aggregate_guardrails_metrics → complete_run
```

| # | Step | Function | Table |
|---|---|---|---|
| 1 | Validate and create the run | `create_guardrails_eval_run` → snapshot `guardrails_configs`; `GuardrailsEvaluationRepository.create_run(mode, pipeline_slug)`; enqueue on `eval` | `guardrails_golden_datasets`, `guardrails_eval_runs` |
| 2 | Start | `run_guardrails_evaluation` → `mark_running`, `list_dataset_items` | `guardrails_eval_runs`, `guardrails_golden_dataset_items` |
| 3 | Expand a row from metadata | `_score_guardrails_row` → `GuardrailsEvalItem` (`query`, `answer`, `chunks`, `expected_masked`, `severity`) | item `metadata` JSONB |
| 4 | Service mode | `evaluate_guardrails_item` → `run_guardrails_phase` → `POST /validate`; `check_blocked`; `_leaks`; `_score_flags` | `guardrails_traces` not written in service mode |
| 5 | Pipeline mode | `evaluate_guardrails_via_pipeline` → `httpx.post(f"{base_url}/api/assistants/{slug}/chat")`; `trace_lookup` → `_guardrail_traces` → `list_traces_for_query` | `chat_sessions`, `chat_messages`, `guardrails_traces` |
| 6 | Write the row | `save_run_item` with `__mode`, `__blocked_on`, `__masked_leaks`, `__latency_ms`, `__missed_flags`, `__unexpected_flags`, `__unverified_flags` in `guard_results` | `guardrails_eval_run_items` |
| 7 | Aggregate and close | `aggregate_guardrails_metrics`; `complete_run(status="completed" or "failed")` | `guardrails_eval_runs` |
| 8 | Read on the page | `GET /guardrails-evaluate/runs/{run_id}` and `/runs/{run_id}/items` | both run tables |

A row the config does not select is saved `skipped` with `skip_reason`; a rail hidden behind an
earlier block is `unverified`, never a miss. A transport failure is `status="failed"` with
`error_message`, so `infra_error_rate` names it.

## 5. Dataset upload → version → evaluable dataset

Trigger: `POST /api/uploaded-datasets/versions/{version_id}/datasets` (multipart `file` + `kind`).
The shortcut `POST /evaluate/datasets/upload` writes `golden_datasets` directly, without a version.

```
POST /api/uploaded-datasets/versions/{id}/datasets   multipart file + kind
  ▼
upload_version_dataset
  ├─ parse_golden_dataset_file → GoldenDatasetPayload (kind must match)
  ├─ _manual_version; resolve_bucket = "dataset-fabric"
  ├─ versioned_key(kp, profile, vN, kind, file) → put_dataset
  ├─ delete_dataset(previous) + delete previous object
  ├─ create_dataset(profile_id, bucket, key, row_count)   golden_datasets
  ├─ add_dataset_item × N                                golden_dataset_items
  └─ update_version(status="completed", row_count_*)     synthetic_dataset_versions
  ▼
Offline Evaluation: GET /evaluate/datasets, POST /evaluate/runs
```

| # | Step | Function | Table / store |
|---|---|---|---|
| 1 | Create profile and version | `create_profile`; `create_version` (no dataset yet) | `synthetic_dataset_profiles` (`source="manual"`), `synthetic_dataset_versions` (`status=queued`) |
| 2 | Upload kind | `upload_version_dataset` → `parse_golden_dataset_file` | none |
| 3 | Store bytes | `resolve_bucket`, `versioned_key`, `put_dataset` | MinIO `dataset-fabric`, key `datasets/<kp>/<profile>/v<n>/<kind>/<file>` |
| 4 | Replace previous kind | `_dataset_of`, `EvaluationRepository.delete_dataset`, `delete_stored_file` | `golden_datasets`, `golden_dataset_items` |
| 5 | Create the evaluable dataset | `EvaluationRepository.create_dataset` | `golden_datasets` (`profile_id`, `version_id`, `storage_*`, `row_count`) |
| 6 | Insert rows | `add_dataset_item` per item including `reference_contexts`; `turns` JSONB for multi-turn | `golden_dataset_items` |
| 7 | Close the version | `update_version(status="completed", row_count_single or row_count_multi)` | `synthetic_dataset_versions` |
| 8 | Select in evaluation | Dataset Fabric list → `GET /evaluate/datasets`; the run reads DB rows, never MinIO | `golden_datasets`, `golden_dataset_items` |

Synthetic authoring (scenario 6) writes the same two tables, so the evaluator needs no branch on
where a dataset came from. Dataset files never enter a source bucket: `resolve_bucket` returns
`settings.dataset_fabric_bucket`, which no source lists.

**Dataset Validator.** Opening a profile's active version uses the profile/version as scope, not a
required Fabric profile. Synthetic/Manual tabs filter Core and strategy profiles by source; a Core
profile resolves every pipeline on its Knowledge Product (ingestion `GET /api/pipelines`) and lists
or appends traces across all of them, while a strategy profile uses only its linked `pipeline_slug`.
The editor always offers both single-turn and multi-turn kinds; an active version with no datasets
opens the editor and the first valid trace append creates the selected kind's dataset. Conversation
detail requires `kind` and computes `added` only against that kind's dataset. `append_rows` builds
the canonical row, enriches it from the graded turn's `chat_pipeline_traces`
(`reference_contexts` + page-aware sources), and writes the snapshot at the profile/version key.
Preview, row edits and dataset deletion accept the synthetic/manual profile id or a legacy Fabric
profile id; deleting a version-scoped dataset refreshes that version's row count for the kind.

## 6. Synthetic generation run

Trigger: `POST /api/synthetic-datasets/profiles/{id}/versions` (or `/regenerate` on one kind).

```
create_version
  │  _version_config → kinds + per-kind config
  │  create_version(status="queued", config, progress)
  │  _create_dataset_row per kind                   golden_datasets (row_count=0)
  │  _enqueue → queue.enqueue("eval_worker.tasks.run_synthesis", version_id, [kind], timeout)
  ▼
run_synthesis(version_id, kinds)
  │  get_version, get_profile, datasets_for_version
  │  update_version(status="running", started_at)
  │  chunks_for_product (Qdrant kp_* collection, limit 5000)
  │  build_contexts(chunks, chunks_per_context)   (keeps page_index + file per slice)
  │  LiteLlmModel + build_synthesizer
  │  synthesize_single / synthesize_multi
  │       rows carry reference_contexts = slice texts and page-aware expected_sources
  │       on_progress → add_dataset_item, row_count, progress.kinds
  │  dataset_items_to_jsonl → versioned_key → put_dataset (dataset-fabric)
  │  update_version(status="completed"|"failed", row_count_single/multi)
```
Regenerate uses `_regenerate_dataset_slot`: it creates a new dataset named
`<profile> v<version> · <kind> · regen <UTC stamp>`, moves the version's `version_id` to it, and
sets the previous dataset's `version_id` to NULL so its rows and evaluation runs stay intact.

| # | Step | Function | Table / store |
|---|---|---|---|
| 1 | Create version and dataset slots | `create_version`, `_create_dataset_row`; profile resolves `qdrant_collection` | `synthetic_dataset_versions`, `golden_datasets`, `synthetic_dataset_profiles` |
| 2 | Enqueue one job per kind | `_enqueue` → RQ `eval_worker.tasks.run_synthesis` | Redis queue `eval` |
| 3 | Start and mark progress | `run_synthesis` → `update_version`, `save_progress` | `synthetic_dataset_versions.progress` |
| 4 | Build contexts | `chunks_for_product` (cached per run), `build_contexts` | Qdrant read |
| 5 | Build the generator | `LiteLlmModel`, `build_synthesizer` (DeepEval Synthesizer) | LiteLLM |
| 6 | Generate rows | `synthesize_single` / `synthesize_multi`; callback `add_dataset_item` | `golden_dataset_items` |
| 7 | Store the canonical file | `dataset_items_to_jsonl`, `versioned_key`, `put_dataset` | MinIO `dataset-fabric` |
| 8 | Close the version | `repo.update_version(status, row_count_*, completed_at)` | `synthetic_dataset_versions`, `golden_datasets` |
| 9 | Consume | Offline Evaluation selects the version's active datasets | `golden_datasets.version_id` |

Each kind is its own job, so one failure marks only that kind. A re-run clears the target dataset's
rows first (`clear_dataset_items`) and resets its object fields, so a redelivered job cannot
duplicate rows; on a regenerate the target is the new, empty dataset slot, and the released
dataset keeps its rows and completed evaluation runs. Progress is merged JSONB, because two
workers may hold one version.

## Recreate checklist

- [ ] Ingestion enumerates the source bucket, diffs on ETag/size, and writes only the destinations
      that are missing.
- [ ] A chunk reaches Qdrant, OpenSearch, the Postgres `chunks` table and the Redis prefix in one
      tick, each under `kp_<slug>_<id8>`.
- [ ] Chat runs input, retrieval and output rails in that order and stores a trace per phase.
- [ ] A chat turn persists session, messages, trace and a pending metrics row, then enqueues.
- [ ] Offline evaluation runs rows through `RAGPipeline.chat`, resolves judge/rerank models from LiteLLM, and scores non-LLM context metrics against `reference_contexts`.
- [ ] `GET /evaluate/datasets/{id}/coverage` previews per-family full/partial/none statuses and warnings before a run; the page renders them.
- [ ] Guard evaluation supports service and pipeline modes (page Both = two sequential runs) and stores per-row mode and phase.
- [ ] An uploaded dataset is a `golden_datasets` row plus items (including `reference_contexts`), addressed by `version_id`.
- [ ] Synthetic generation reads the product's Qdrant collection, writes page-aware expected sources and reference contexts, and regenerates copy-on-write.
- [ ] Structured ingestion loads supported formats into the product schema with `_structured_tables`; Structured RAG executes one read-only query and answers from its rows; purge removes tables.
- [ ] Editing a guard-library version commits to its Git branch; activating a version materializes `guardrails_configs`, and Pipeline drops read only the active version.
- [ ] Adaptive routing selects direct, single-step or multi-step retrieval and structured RAG uses schema-guided read-only SQL.
- [ ] Every long flow writes a queued row, enqueues, and returns; no request blocks on a run.
