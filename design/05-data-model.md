# 05 — Data Model

Purpose: document every relation in the two Postgres databases, the enums and statuses that drive
behaviour, the migration discipline, and the naming of the non-SQL stores.

## 1. Two databases, one owner each

| Database | Owner | Access style | Default URL |
|---|---|---|---|
| `ingestion` | ingestion backend | async SQLAlchemy 2 (`asyncpg`) | `postgresql://ingestion:ingestion@localhost:5432/ingestion` |
| `rag` | retrieval backend | sync SQLAlchemy 2 (`psycopg`) | `postgresql+psycopg://crawler:crawler@localhost:5432/rag` |

Retrieval never opens the ingestion database with its own engine; it reads ingestion state over
`GET /api/pipelines/by-slug/{slug}` and the Knowledge Product proxy. `golden/dataset.json` and the
other bundled files are inputs, not tables.

## 2. Ingestion database

### 2.1 File manager (upload path)

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `directories` | A named upload folder; a source also gets one so its files share the file pipeline | `id`, `name` unique, `created_at` | 1-N `files`, 1-N `sync_jobs` |
| `files` | One stored object, its hash and its processing state | `id`, `directory_id` FK, `original_name`, `stored_name`, `relative_path`, `mime_type`, `size_bytes`, `content_hash`, `client_content_hash`, `hash_verified`, `duplicate_of_file_id` self-FK, `status`, `error_message` | N-1 `directories`; referenced by `sync_jobs.file_id`, `chunk_uploads.target_file_id`, `indexed_files.file_id` |
| `sync_jobs` | A queued upload/append/rename/delete operation | `id`, `directory_id` FK, `file_id` FK nullable, `operation`, `payload` JSONB, `status`, `error_message`, `created_at`, `completed_at` | N-1 `directories`, N-1 `files` |
| `chunk_uploads` | Resumable multipart upload staging: which chunks arrived | `id`, `directory_name`, `file_name`, `total_chunks`, `total_size`, `received_chunks` JSONB, `mime_type`, `client_content_hash`, `target_file_id` FK, `operation` | N-1 `files` |
| `indexed_files` | Legacy per-pipeline ledger: which content hash a pipeline already indexed | `id`, `pipeline_id` FK, `file_id` FK, `source_id` FK, `file_key`, `content_hash`, `indexed_at`; unique (`pipeline_id`, `content_hash`) | N-1 `pipelines`, `files`, `sources` |

### 2.2 Sources and connector state

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `sources` | One external origin and its dedicated MinIO bucket | `id`, `name` unique, `minio_bucket` unique, `config` JSONB, `connector_type` (legacy), `connector_monitor_mode`, `connector_sync_interval_minutes/seconds`, `pipeline_monitor_mode`, `pipeline_sync_interval_minutes`, `sync_interval_minutes`, `enabled`, `last_sync_at`, `status`, `total_files`, `total_size_bytes`, `webscrape_enabled/max_depth/max_pages`, `error_message` | 1-N `source_connectors` (cascade), 1-N `source_scrape_files` (cascade), 1-N `pipeline_sources`, `knowledge_product_sources` |
| `source_connectors` | One connector feeding a source (Drive + Slack into one bucket) | `id`, `source_id` FK cascade, `connector_type`, `config` JSONB, `monitor_mode`, `sync_interval_minutes`, `sync_interval_seconds`, `enabled`, `last_sync_at`, `status`, `error_message` | N-1 `sources` |
| `source_scrape_files` | Webscrape ledger for one `*_scrp.txt` manifest | `id`, `source_id` FK cascade, `file_key`, `etag`, `size_bytes`, `status`, `seeds_planned`, `pages_scraped`, `generated_keys` JSONB, `error_message`, `completed_at`; unique (`source_id`, `file_key`) | N-1 `sources` |
| `pipeline_sources` | M2M link between a legacy Pipeline and a Source with per-link monitoring | `id`, `pipeline_id` FK cascade, `source_id` FK cascade, `monitor_mode` nullable, `sync_interval_minutes`; unique (`pipeline_id`, `source_id`) | N-1 `pipelines`, `sources` |
| `knowledge_product_sources` | M2M link between a Knowledge Product and a Source | `id`, `knowledge_product_id` FK cascade, `source_id` FK cascade; unique pair | N-1 `knowledge_products`, `sources` |

### 2.3 Knowledge Products, destinations and profiles

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `knowledge_products` | The isolation unit: sources in, destinations out, one sync ledger | `id`, `name` unique, `description`, `enabled`, `monitor_mode` (live/scheduled), `sync_interval_seconds`, `sync_interval_minutes`, `ingestion_profile_id` FK SET NULL, `pipeline_fingerprint`, `status`, `error_message`, `last_sync_at` | 1-N `knowledge_product_sources`, `knowledge_product_destinations`, `knowledge_product_files` (all cascade); 1-N `pipelines`; N-1 `ingestion_profiles` |
| `knowledge_product_destinations` | One enabled or paused store with its connection and index settings | `id`, `knowledge_product_id` FK cascade, `destination_type`, `enabled`, `config` JSONB, `status`, `last_sync_at`, `error_message`; unique (`knowledge_product_id`, `destination_type`) | N-1 `knowledge_products` |
| `knowledge_product_files` | Fanout ledger: per object, per source, which destinations succeeded | `id`, `knowledge_product_id` FK cascade, `source_id` FK cascade, `file_key`, `etag`, `size_bytes`, `content_hash`, `status`, `pages_indexed`, `destinations_synced` JSONB, `error_message`, `last_synced_at`; unique (`knowledge_product_id`, `source_id`, `file_key`) | N-1 `knowledge_products`, `sources` |
| `ingestion_profiles` | Reusable chunking, modality, embedding models and destination set | `id`, `name` unique, `description`, `enabled`, `chunk_size` 1000, `chunk_overlap` 120, `modality_mode` (text/text_images), `chunk_strategy` (recursive), `text_embedding_model`, `image_embedding_model`, `chunk_config` JSONB | 1-N `ingestion_profile_destinations` (cascade); referenced by `knowledge_products` |
| `ingestion_profile_destinations` | Destination template held by a profile; copied into a product at creation | `id`, `ingestion_profile_id` FK cascade, `destination_type`, `enabled`, `config` JSONB; unique (`ingestion_profile_id`, `destination_type`) | N-1 `ingestion_profiles` |

### 2.4 Legacy pipelines

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `pipelines` | A chat assistant or a legacy ingestion pipeline | `id`, `name` unique, `description` unique, `rag_strategy`, `embedding_model`, `sparse_embedding_model`, `modality`, `directory_names` JSONB, `chunk_size`, `chunk_overlap`, `qdrant_collection` unique nullable, `web_scraper_enabled`, `scraper_seed_url/max_depth/max_pages/mode`, `knowledge_product_id` FK SET NULL, `slug` unique nullable, `prompt_template_id` (no FK), `guardrails_config_id` (no FK), `chat_model`, `retrieve_limit` 20, `rerank_enabled` true, `rerank_top_k` 5, `rerank_model`, `model_settings` JSONB, `strategy_config` JSONB | N-1 `knowledge_products`; 1-N `pipeline_runs`, `pipeline_sources` |
| `pipeline_runs` | One legacy indexing execution and its counters | `id`, `pipeline_id` FK, `status`, `files_total`, `files_processed`, `pages_indexed`, `points_upserted`, `scraper_crawl_job_id`, `scraper_scrape_job_id`, `error_message`, `started_at`, `completed_at` | N-1 `pipelines` |

`pipelines.prompt_template_id` and `guardrails_config_id` deliberately have no foreign key: both
rows live in the retrieval database, and the ingestion database must not depend on it.

## 3. Retrieval database

### 3.1 Chat and online metrics

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `chat_sessions` | One conversation, soft-deletable | `id`, `created_at`, `source_type`, `source_id`, `metadata` JSONB, `deleted_at` | 1-N `chat_messages` |
| `chat_messages` | One user or assistant turn | `id`, `session_id` FK, `role`, `content`, `created_at`, `deleted_at` | N-1 `chat_sessions`; 1-1 `chat_pipeline_traces`, 1-1 `chat_message_metrics` |
| `chat_pipeline_traces` | What the turn retrieved, reranked and how long each stage took | `id`, `chat_message_id` FK unique, `query`, `retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`, `generation_model`, `prompt_template_id`, `prompt_version_no`, `prompt_commit_sha`, `retrieved_chunks` JSONB, `reranked_chunks` JSONB, `latency_ms` JSONB, `trace_mode` (`test`/`prod`), `otel_trace_id`, `otel_span_id` | N-1 `chat_messages` |
| `chat_message_metrics` | RAGAS scores for one assistant message, computed asynchronously | `id`, `chat_message_id` FK unique, `faithfulness`, `answer_relevancy`, `context_precision`, `context_recall`, `mrr`, `ndcg`, `kendall_tau`, `raw_ragas` JSONB, `status` (pending/completed/failed), `error_message`, `computed_at` | N-1 `chat_messages` |
| `conversation_turns` | One chat turn as the OTel Collector delivered it, for Dataset Validator | `id`, `trace_id`, `span_id`, `session_id`, `pipeline_slug`, `trace_mode`, `question`, `answer`, `message_id` (no FK), `blocked`, `chunks_used`, `model`, `started_at`, `created_at`; unique (`trace_id`, `span_id`) | none (deliberately detached) |

### 3.2 Dataset authoring

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `dataset_profiles` | Dataset Fabric profile: purpose plus the pipeline it grades | `id`, `name` unique, `description`, `pipeline_slug` indexed, `pipeline_name`, `knowledge_product_id` string, `knowledge_product_name` | 1-N `golden_datasets`; referenced by `synthetic_dataset_profiles.fabric_profile_id` |
| `synthetic_dataset_profiles` | Authoring profile for one Knowledge Product; `source` separates generated from uploaded profiles and `profile_type` selects Core or pipeline-linked strategy profile; archiving stamps `archived_at` when its Knowledge Product is deleted | `id`, `name`, `source` (`synthetic`/`manual`), `profile_type` (`core`/`strategy`), `description`, `knowledge_product_id` string indexed, `knowledge_product_name`, `qdrant_collection`, optional `fabric_profile_id` FK SET NULL, `pipeline_slug`, `pipeline_name`, `pipeline_strategy`, `archived_at` nullable; unique (`name`, `source`); partial unique `(knowledge_product_id, source)` where `profile_type = 'core'` (`uq_synthetic_profile_core`) | 1-N `synthetic_dataset_versions` (cascade); optional N-1 `dataset_profiles` |
| `synthetic_dataset_versions` | One generation or upload slot; holds config, progress and row counts | `id`, `profile_id` FK cascade, `version_no`, `description`, `status` (queued/running/completed/failed), `config` JSONB, `progress` JSONB, `fabric_profile_id` FK SET NULL, `error_message`, `is_active`, `row_count_single`, `row_count_multi`, `started_at`, `completed_at`; unique (`profile_id`, `version_no`) | N-1 `synthetic_dataset_profiles`; 1-N `golden_datasets` |

### 3.3 Golden datasets and evaluation

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `golden_datasets` | One evaluable dataset, uploaded or generated | `id`, `name` unique, `description`, `kind` (`single_turn`/`multi_turn`), `profile_id` FK indexed, `storage_bucket`, `storage_key`, `original_filename`, `source_format`, `row_count`, `version_id` FK SET NULL indexed | N-1 `dataset_profiles`; N-1 `synthetic_dataset_versions`; 1-N `golden_dataset_items`, `evaluation_runs` |
| `golden_dataset_items` | One question row, its reference answer, expected sources, gold passages and turns | `id`, `dataset_id` FK, `question`, `ground_truth_answer`, `expected_sources` JSONB, `reference_contexts` JSONB non-null default `[]` (migration 017), `turns` JSONB nullable, `metadata` JSONB | N-1 `golden_datasets`; 1-N `evaluation_run_items` |
| `evaluation_runs` | One offline run with its resolved config and aggregate | `id`, `dataset_id` FK, `status` (queued/running/completed/failed), `config` JSONB, `aggregate_metrics` JSONB, `started_at`, `completed_at` | N-1 `golden_datasets`; 1-N `evaluation_run_items` |
| `evaluation_run_items` | One row's retrieved chunks, per-stage metrics and answer | `id`, `run_id` FK, `dataset_item_id` FK, `status` (pending/completed/failed), `retrieved_chunks` JSONB, `retrieval_metrics` JSONB, `reranked_chunks` JSONB, `rerank_metrics` JSONB, `generated_answer`, `generation_metrics` JSONB, `generated_turns` JSONB, `error_message` | N-1 `evaluation_runs`, `golden_dataset_items` |

### 3.4 Guardrails

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `guard_libraries` | One Git-backed guard-config repository per Knowledge Product; archiving stamps `archived_at` | `id`, `knowledge_product_id` unique indexed, `knowledge_product_name`, `archived_at` nullable, timestamps | 1-N `guard_library_versions` |
| `guard_library_versions` | Editable `v<N>` guard-config snapshot index with a separate active pointer | `id`, `library_id` FK cascade, `version_no`, `commit_sha`, `tag` (`v<N>`), `message`, `author`, `config_count`, `change_summary` JSONB, `is_active`, `created_at`; unique `(library_id, version_no)`, `(library_id, commit_sha)`, partial unique active version | N-1 `guard_libraries` |
| `guardrails_configs` | Materialized active guard config: named guard list, per-guard settings and phase mode; shared judge choice is stored as each model-taking guard's `settings[guard].model` | `id`, `name`, `slug`, `description`, `guards` JSONB, `settings` JSONB, `mode` (`input`/`output`/`both`), `is_active`, `knowledge_product_id` nullable (null = legacy global) | 1-N `guardrails_traces`; referenced by `guardrails_eval_runs`; replaced on guard-library activation and active-version edits |
| `guardrails_traces` | The verdicts one phase wrote for one turn or one eval row | `id`, `config_id` FK SET NULL, `chat_message_id` (no FK), `query`, `response`, `blocked`, `blocked_by_guard`, `blocked_on`, `guard_results` JSONB | N-1 `guardrails_configs` |
| `guardrails_dataset_profiles` | Named guardrails upload profile (independent of a Knowledge Product) | `id`, `name` unique, `description`, `created_at`, `updated_at` | 1-N `guardrails_dataset_versions` (cascade) |
| `guardrails_dataset_versions` | Numbered slot in a guardrails dataset profile; at most one JSON dataset file | `id`, `profile_id` FK cascade, `version_no`, `description`, `status` (`empty`/`completed`/`failed`), `is_active`, `row_count`, `created_at`; unique (`profile_id`, `version_no`) | N-1 profile; 1 dataset |
| `guardrails_golden_datasets` | A labelled guard dataset; versioned uploads carry the profile/version links and storage metadata | `id`, `name` unique, `description`, `profile_id` FK SET NULL indexed, `version_id` FK SET NULL indexed, `storage_bucket`, `storage_key`, `original_filename`, `source_format`, `row_count`, `created_at` | optionally N-1 profile/version; 1-N items and runs (cascade) |
| `guardrails_golden_dataset_items` | One labelled text with phase and expected outcome; pipeline extras live in `metadata` | `id`, `dataset_id` FK cascade, `text`, `phase`, `expected_blocked`, `expected_guard`, `category`, `metadata` JSONB | N-1 `guardrails_golden_datasets` |
| `guardrails_eval_runs` | One guard run with a config snapshot, mode, optional pipeline and sampled row count | `id`, `dataset_id` FK cascade, `config_id` FK cascade, `status`, `mode` (`service`/`pipeline`), `pipeline_slug`, `config_snapshot` JSONB (includes `sample_size`), `aggregate_metrics` JSONB, `error_message`, `started_at`, `completed_at` | N-1 dataset and config; 1-N items (cascade) |
| `guardrails_eval_run_items` | Per-row expected vs actual, guard correctness and reserved extras | `id`, `run_id` FK cascade, `dataset_item_id` (no FK), `status`, `skipped`, `skip_reason`, `expected_blocked`, `expected_guard`, `actual_blocked`, `actual_guard`, `correct_block`, `correct_guard`, `guard_results` JSONB (`__mode`, `__blocked_on`, `__masked_leaks`, `__latency_ms`, `__missed_flags`, `__unexpected_flags`, `__unverified_flags`), `error_message` | N-1 `guardrails_eval_runs` |

### 3.5 Prompts

| Table | Purpose | Key columns | Relationships |
|---|---|---|---|
| `prompt_libraries` | One Git-backed prompt repository per Knowledge Product; archiving stamps `archived_at` | `id`, `knowledge_product_id` unique indexed, `knowledge_product_name`, `archived_at` nullable, timestamps | 1-N `prompt_library_versions` |
| `prompt_library_versions` | Editable `v<N>` snapshot index: each version owns a Git branch `version-v<N>` and moving tag, with a separate active pointer | `id`, `library_id` FK cascade, `version_no`, `commit_sha` (latest commit for the version), `tag`, `message`, `author`, `template_count`, `change_summary` JSONB, `is_active`, `created_at`; unique `(library_id, version_no)` and `(library_id, commit_sha)`; partial unique active per library | N-1 `prompt_libraries` |
| `prompt_templates` | The active materialized system messages a pipeline can attach; legacy global rows keep `knowledge_product_id = NULL` | `id`, `name` (unique per Knowledge Product/global scope), `description`, `content`, `knowledge_product_id`, `slug`, timestamps | none; `pipelines.prompt_template_id` names it by UUID; active-version edits and activation replace the Knowledge Product's rows from that version's Git snapshot |

## 4. Enums and status strings

Ingestion uses real Postgres enums (`values_callable=_enum_values`):

| Enum | Values |
|---|---|
| `FileStatus` | `processing`, `synced`, `failed`, `deleted`, `duplicate` |
| `JobStatus` | `pending`, `processing`, `success`, `failed` |
| `JobOperation` | `upload`, `append`, `rename`, `delete` |
| `RagStrategy` | `naive`, `sparse`, `hybrid`, `multimodal`, `metadata`, `vector`, `lexical`, `self_rag`, `corrective`, `adaptive`, `image_vision`, `structured` |
| `IndexModality` | `text`, `image` |
| `SourceMonitorMode` | `live`, `scheduled` |
| `IngestionModality` | `text`, `text_images` |
| `ChunkStrategy` | `recursive`, `fixed`, `sentence`, `section`, `layout`, `context_aware`, `parent_child`, `contextual`, `page_level`, `sentence_window` |

The chunk-strategy catalogue offers eight (`recursive`, `fixed`, `section`, `context_aware`,
`parent_child`, `contextual`, `page_level`, `sentence_window`); `sentence` and `layout` stay valid
so an old profile still reads and re-syncs. Assistant strategies are the eight:
`vector`, `lexical`, `hybrid`, `self_rag`, `corrective`, `adaptive`, `image_vision`, `structured`.
Relational destinations additionally create structured-file tables in the product schema beside
`chunks`; `<schema>._structured_tables` stores `(table_name, file_key, source_id, format,
row_count, loaded_at)` and is the retrieval side's table-to-source map.

Retrieval stores statuses as `String`, not enums: run `queued|running|completed|failed`, run item
`pending|completed|failed`, guard item `completed|failed|skipped`, version
`queued|running|completed|failed`, dataset kind `single_turn|multi_turn`, profile source
`synthetic|manual`, guard run mode `service|pipeline` (the page's `Both` choice creates two runs;
no `both` mode is stored), trace mode `test|prod`. Evaluation run `config` JSONB also records
resolved `judge_model` / `rerank_model` aliases, resolved model `image_embedding_model` for
`image_vision`, pinned pipeline `model_settings`, `*_model_replaced` values and pinned
`ragas_enabled`; aggregate JSONB carries `judge_failures`, `judge_error_rate`, coverage,
per-stage `skipped` maps (which may coexist with `mean_*` for partially scored metrics), explicit
`no_expected_*` strategy skip reasons, `categories`, `scopes` (paired `core`/`strategy`
breakdowns) and `stderr_*` / `ci95_*` keys beside the means.

## 5. Relationships at a glance

```
dataset_profiles 1─N golden_datasets 1─N golden_dataset_items
                         ▲  │                 │
                         │  └─N evaluation_runs 1─N evaluation_run_items
                         │
synthetic_dataset_profiles 1─N synthetic_dataset_versions 1─N golden_datasets

chat_sessions 1─N chat_messages 1─1 chat_pipeline_traces
                                1─1 chat_message_metrics
conversation_turns (standalone; message_id is a soft pointer)

guard_libraries 1─N guard_library_versions
guardrails_configs 1─N guardrails_traces
prompt_libraries 1─N prompt_library_versions
guardrails_dataset_profiles 1─N guardrails_dataset_versions 1─N guardrails_golden_datasets
guardrails_golden_datasets 1─N guardrails_golden_dataset_items
guardrails_golden_datasets 1─N guardrails_eval_runs 1─N guardrails_eval_run_items
guardrails_configs        1─N guardrails_eval_runs

sources 1─N source_connectors
sources 1─N source_scrape_files
sources N─M pipelines          via pipeline_sources
sources N─M knowledge_products via knowledge_product_sources

knowledge_products 1─N knowledge_product_destinations
knowledge_products 1─N knowledge_product_files
knowledge_products 1─N pipelines
ingestion_profiles 1─N ingestion_profile_destinations
ingestion_profiles 1─N knowledge_products (SET NULL)

directories 1─N files
directories 1─N sync_jobs
pipelines   1─N pipeline_runs
pipelines   1─N indexed_files (legacy ledger)
```

Deletes: product destinations, product files and product source links cascade with the product.
Source connectors and scrape rows cascade with the source. Guard datasets cascade to their items
and runs; guard runs cascade to their items. `EvaluationRepository.delete_dataset` explicitly
deletes the dataset's runs, run items and items first, then the dataset row. Uploading a new dataset
over an existing kind inside a version calls that delete path; synthetic `Regenerate` instead
releases the old dataset (`version_id = NULL`) and creates a new slot, leaving its rows and runs
intact. Deleting a dataset through
`DELETE /api/dataset-profiles/{profile_id}/datasets/{dataset_id}` resolves either a legacy Fabric
profile id or a synthetic/manual profile owning the dataset's version, deletes the stored object,
and refreshes the owning version's `row_count_single` / `row_count_multi` for that kind.

## 6. Migration discipline

- One linear Alembic chain per database, one revision per change, a docstring that states why.
- Retrieval: `rag-retrieval-chat-manager/backend/libs/database/alembic/versions`, revisions
  `001`-`022`; head `022_guardrails_dataset_versions.py`. `016_guardrails_eval_mode` added
  `guardrails_eval_runs.mode` and `pipeline_slug`; `017_golden_dataset_reference_contexts` added
  and backfilled `reference_contexts`; `018_prompt_libraries` added prompt library/version tables
  and `prompt_template_id`/`prompt_version_no`/`prompt_commit_sha` on `chat_pipeline_traces`;
  `019_dataset_profile_strategy` added `profile_type`, `pipeline_strategy` and the unique Core
  index; `020_guard_libraries` added guard library/version tables plus `knowledge_product_id` and
  `slug` on `guardrails_configs`; `021_archive_state` added `archived_at` to prompt libraries,
  guard libraries and synthetic/manual dataset profiles; `022_guardrails_dataset_versions` added
  guardrails dataset profile/version tables and `profile_id`/`version_id`/storage columns on
  `guardrails_golden_datasets`. Run `uv run rag-db-migrate` from `backend/`.
- Ingestion: `rag-ingestion-manager/backend/alembic/versions`, revisions `001`-`021`; head
  `021_structured_strategy.py`. `020_adaptive_strategy` and `021_structured_strategy` added the
  `adaptive` and `structured` `RagStrategy` enum values. Run `uv run ingestion-db-migrate` from
  `backend/`; it retries 30 times, two seconds apart, so a compose migrate service can wait for
  Postgres.
- `init_db()` in the ingestion API also calls `Base.metadata.create_all` at startup. It creates a
  missing table but never adds a column or changes a type, so Alembic remains the schema of
  record. A column added only to the model and not to a revision will not exist on an old database.
- Never branch the chain. A second head blocks `upgrade head` and, on a shared Postgres, silently
  splits the schema.

## 7. Non-SQL storage naming

| Store | Name | Written by | Read by |
|---|---|---|---|
| MinIO source bucket | `source-<name>-<id8>` (`minio_bucket_prefix` default `source`; sanitized display name); local sources use `storage/local_sources/<folder>` and `local-` bucket labels | `_make_bucket_name`, connector adapters | fanout, File Browser |
| MinIO page images | `<bucket>/_pages/<file_key>/page-00000.png` | `_page_image_records` → `page_image_object_key` | vision retrieval |
| MinIO datasets | bucket `dataset-fabric`; key `datasets/<kp>/<profile>/v<n>/<kind>/<file>`; legacy `datasets/<profile>/<kind>/<file>` | `dataset_storage.put_dataset` | `get_dataset`, dataset detail |
| Qdrant, scraper | collection `scrape_embeddings` on `qdrant_url` | legacy pipeline indexer / scraper | `search_scrape_chunks` |
| Qdrant, products | collection `kp_<slug>_<id8>` on `qdrant_kp_url` (falls back to `qdrant_url`) | `_write_qdrant` | `KpRetriever._vector` |
| OpenSearch | index `kp_<slug>_<id8>` (default catalogue value before namespacing: `knowledge_lexical_index`) | `_write_opensearch` | `vector_core.lexical` |
| Postgres chunks | schema `kp_<slug>_<id8>`, table `chunks` (fallback `knowledge_chunks`; `public` only when no schema) | `_write_postgres` | `vector_core.relational` |
| Postgres structured tables | schema `kp_<slug>_<id8>`, one or more tables per structured source file plus `_structured_tables` metadata | `structured_loader.load_structured_file` | `rag_core.structured` via SQL |
| Redis chunk cache | prefix `kp:<slug>:<id8>`; keys `{prefix}:{source_id}:{file_key}:{page}:{chunk}`, set `{prefix}:...:children`, key `{prefix}:...:summary` | `_write_redis` | cache destination readers |
| Redis session memory | `{prefix}:memory:{session_id}`, a LIST trimmed to 20 entries, TTL 86400 s | `SessionMemory.append` | `SessionMemory.load` |
| Redis sync lock | `knowledge:sync:lock:<product_id>`, TTL 900 s, compare-and-delete | `sync_knowledge_product` | the same function |
| Redis sync version | `knowledge:sync:version:<product_id>`, incremented when fanout adds/updates/deletes files | `sync_knowledge_product` | retrieval result-cache key |
| Redis retrieval result cache | `{cache_prefix}:ragcache:v1:<kp_id>:<sync_version>:<sha256>`, TTL from `cache_redisvl` (default 86400 s); non-image hits only | `rag_core.result_cache` | `RAGPipeline.retrieve` |
| RQ queue | `eval` (`rq_eval_queue`), `python -m eval_worker.main` selects `SimpleWorker` on Windows | `queue.enqueue` in `rag-api` | `apps/eval-worker` |
| Ingestion queues | `file_manager:jobs`, `ingestion:pipeline:jobs`, `ingestion:sync:jobs`, `ingestion:webscrape:jobs`, `pathway_sync_queue` | `shared/queue/client.py` | `apps/worker`, `apps/pathway_worker` |

Per-product names are generated once by `product_store_names` and `apply_store_namespace` from
`slugify_product_name(name)` plus the first eight hex characters of the product UUID. A product
keeps those names for life; changing the name does not rename a store.

## Recreate checklist

- [ ] Both databases exist with the ownership and access styles in section 1.
- [ ] All ingestion and retrieval tables documented above exist with the columns named above.
- [ ] `knowledge_product_files` is the fanout ledger, unique on (product, source, file_key).
- [ ] `golden_datasets` is the only table the evaluator reads, and `version_id` links it back.
- [ ] `golden_dataset_items.reference_contexts` exists and is backfilled (`017`); `guardrails_eval_runs.mode` and `pipeline_slug` exist (`016`); prompt libraries (`018`), dataset profile strategy (`019`), guard libraries (`020`), archive timestamps (`021`) and guardrails dataset profiles/versions (`022`) exist.
- [ ] Retrieval migrations reach head `022`, linear, one revision per change; ingestion reaches head `021`.
- [ ] Structured files create tables beside `chunks` and metadata in `_structured_tables`; purge drops those tables.
- [ ] Guard libraries have one active version per Knowledge Product; activation materializes `guardrails_configs`.
- [ ] Product store names are `kp_<slug>_<id8>` in Qdrant, OpenSearch and Postgres.
- [ ] Dataset objects live only in `dataset-fabric`; page images under `_pages/`.
- [ ] Redis queue names and session-memory key shape match section 7.
- [ ] Cascade rules match section 5; no orphaned run item survives a deleted run.
