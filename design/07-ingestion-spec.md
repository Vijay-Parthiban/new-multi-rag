# 07 — Ingestion Specification

This file specifies how the ingestion service turns source objects into the four destination stores: source types, polling, change detection, page extraction, the eight chunk strategies, embeddings, destination writers, fanout isolation, purge, profile application and pipeline records.

## 1. Process layout
| Process | Entrypoint | Role |
|---|---|---|
| `api` | `apps/api/main.py` | REST surface and in-process source + Knowledge Product pollers |
| `worker` | `apps/worker/main.py` | Redis queue consumers and APScheduler cron |
| `pathway-worker` | `apps/pathway_worker/main.py` | Connector-sync queue consumer and 10 s source poll |
| `migrate` | `alembic/versions` | Applies migrations; head `021` |

Database access is async (`postgresql+asyncpg://`). The queue and locks use Redis. Object storage is MinIO; local storage under `storage/` holds `temp/`, `staging/`, `uploads/`, `local_sources/`.

## 2. Source types and buckets
`SourceCreateRequest.source_type` selects one of three kinds.

| `source_type` | Bucket / path | Upload allowed | Polled by |
|---|---|---|---|
| `minio` (connector) | `source-<name>-<id8>` | No | `register_source_poller`, pulls through NiFi |
| `minio_manual` | `source-<name>-<id8>` | Yes, `POST /api/sources/{id}/files` | No connector loop; uploads trigger product sync |
| `local_filesystem` (legacy) | `local-<folder>` under `storage/local_sources/<folder>` | Yes through the same route | Copied into its `local-*` bucket by `sync_source_from_pathway` |

The bucket name comes from `_make_bucket_name(source_id, name)`: lower-case, spaces and underscores to hyphens, prefix from `minio_bucket_prefix` (default `source`), first eight characters of the UUID. A source whose bucket starts with `local-` or whose `config.source_type` is `local_filesystem` is treated as local, with uploads and fanout reading `storage/local_sources/<folder_name>`. A connector row has `connector_type` in `google_drive`, `s3`, `azure_blob`; any other id is `422 INVALID_CONNECTOR`. The source row stores `config`, per-connector monitor modes and intervals, `enabled`, `status`, `total_files`, `total_size_bytes`.

The `dataset-fabric` bucket is deliberately outside the source set. No source may list it. Datasets written by the retrieval side live there under `datasets/<kp>/<profile>/v<version>/<kind>/<file>`; allowing a source to list it would chunk a question set into a Knowledge Product's stores. `design/README.md` records the exclusion as a non-negotiable, and the ledger has no row for it.

## 3. Source polling and connector sync
`register_source_poller(source_id)` reads the source and its enabled connectors. Rules:

- Every connector paused, or a marker source (manual upload / legacy local) with no connectors → no poller.
- Any enabled connector in `live` → interval 3 s.
- Otherwise the shortest `sync_interval_seconds`, floored at 5 s.
- Otherwise the shortest `sync_interval_minutes` × 60, floored at 5 s.
- Nothing set → 300 s.

One asyncio task per source runs `sync_source_from_pathway`. The loop is cancelled and re-created on create, patch and pause. A source-level in-process set `_SYNCING_SOURCES` prevents overlap; there is no cross-process source lock, because connector pulls are idempotent object copies. A connector sync failure sets that connector `status = "error"` and records `error_message`; it does not stop the loop.

Legacy single-connector sources synthesize a connector row from `connector_type` and `connector_monitor_mode`. Marker connector types are never synthesized.

## 4. Knowledge Product polling and the sync lock
Each enabled product with at least one source and one enabled destination gets one asyncio task.

| Condition | Interval |
|---|---|
| `monitor_mode = live` | 3 s (`LIVE_INTERVAL_SECONDS`) |
| `sync_interval_seconds` | `max(5, value)` |
| `sync_interval_minutes` | `max(5, value*60)` |
| neither | 300 s (`DEFAULT_INTERVAL_SECONDS`) |

`register_knowledge_poller` always fires one immediate `sync_knowledge_product` after registering. A product with every destination paused registers no poller. Source upload/delete calls `_trigger_pipeline_syncs`, which starts the product sync and enqueues pipeline runs.

Two guards prevent a double fanout:

1. `_SYNCING_PRODUCTS`, an in-process set; a second call returns `{"status":"skipped"}`.
2. A Redis key `knowledge:sync:lock:{product_id}` set with `NX`, TTL 900 s (`SYNC_LOCK_TTL_SECONDS`), token compared and deleted on release by a Lua script. If Redis is unavailable, the lock is treated as acquired so ingestion continues.

`sync_knowledge_product` marks the product `syncing`, runs `execute_universal_fanout_sync`, then sets it `idle`, updates `last_sync_at`, and clears destination errors. When files were added, updated or deleted it increments the Redis key `knowledge:sync:version:{product_id}` so retrieval-side result-cache entries for the product become unreachable. An exception sets `status = "error"` and `error_message`.

Writes to Qdrant payloads, OpenSearch documents and Redis cache records carry the shared
`store_contract_version` (`shared_contracts.storage.STORE_CONTRACT_VERSION`). Column lists and
field names for the stores are declared in the same module so writer and reader changes move
together.

## 5. Change detection and the ledger
`knowledge_product_files` is unique on `(product, source, file_key)`. Columns: `etag`, `size_bytes`, `content_hash`, `status`, `pages_indexed`, `destinations_synced` (JSON list), `error_message`, `last_synced_at`.

For every listed object:

- `changed = row is None or row.etag != token or row.size_bytes != size`.
- `missing = enabled_types - set(row.destinations_synced)`.
- Unchanged and nothing missing → skip (`files_unchanged`).
- Changed → purge the file from every destination currently in `destinations_synced`, reset the list, then process.
- New or missing destinations → process and write only those destinations.
- Object gone from the bucket → purge from `destinations_synced`, delete the ledger row.

The token is the object ETag when MinIO supplies one, else `last_modified`; local files use `st_mtime`. Size is bytes. Chunking changes do not alter ETag or size, so a plain poll will not re-index after a chunking change; Apply Profile is the trigger.

Status transitions: `pending` on first sight, `syncing` while writing, `synced` when `set(synced) >= enabled_types`, `failed` when a destination raised, otherwise `pending` for the next tick. `pages_indexed` counts source pages, not chunks.

## 6. Page extraction — `page_yielder`
`iter_file_pages(path, mime_type, original_name, *, render_pages=True, render_dpi=150, layout=False)` dispatches on suffix, then MIME, and yields `FilePage(page_index, text, image_png, ...)` one page at a time.

| Input | Extractor | Page rule | PNG |
|---|---|---|---|
| PDF (`.pdf`, `application/pdf`) | PyMuPDF (`fitz`) | one `FilePage` per PDF page | `page.get_pixmap(dpi=150).tobytes("png")` when `render_pages` |
| DOCX | `python-docx` | non-empty paragraphs joined `\n\n`, one page | none |
| CSV | `csv.reader` | rows joined `", "`, one page | none |
| JSON | `json` | list → one page per item; object → indented one page; invalid → raw text one page | none |
| Markdown / text / log / `text/*` | UTF-8 | one page | none |
| anything else | UTF-8 fallback | one page, warning `page_yielder_fallback_utf8` | none |

Rules:

- A NUL byte in extracted text is stripped in `FilePage.__post_init__`; Postgres rejects `0x00`.
- `layout=True` (only for `section` / legacy `layout`) uses `page.get_text("blocks", sort=True)` and keeps only text blocks (`block_type == 0`), joined `\n\n`. That blank line is the layout boundary the structure-aware strategy splits on.
- `render_pages=True` is the default and the `text_images` behaviour. A PDF page PyMuPDF cannot rasterise yields `image_png=None`, counts as `pages_without_image`, and falls back to text.
- There is no OCR and no image/audio/video parser. A scanned PDF with no text layer contributes no searchable text.

### Structured file loading

When the product enables `relational_pgvector`, files with suffix `.csv`, `.xlsx`/`.xls`,
`.parquet`, `.json`, `.xml` or `.sql` also go through `structured_loader.py`:

- CSV/Parquet become one table; each Excel sheet becomes one or more tables; JSON object/list
  payloads are flattened into records; XML child elements are flattened into columns; `.sql` is
  executed as a script with `search_path` set to the product schema.
- Table names and columns are sanitized to lower-case identifiers, deduplicated, and capped;
  `chunks` and `_structured_tables` are reserved. `.xml` rows flatten attributes/children, and
  repeated scalar keys are joined with commas.
- `<schema>._structured_tables` records `table_name`, `file_key`, `source_id`, `format`,
  `row_count`, `loaded_at`. Table loading runs only when the file is new/changed or the relational
  destination is missing; the normal page/chunk/embedding fanout still runs.
- Purge drops every table listed for that `(file_key, source_id)` with `CASCADE` and deletes its
  metadata rows before the next load.
- `.sql` files are trusted ingestion input; table creation/data statements use the product schema.
  Dependencies: `pandas`, `openpyxl`, `pyarrow`.

## 7. Page-image mode
`_page_image_records(pages, bucket, file_key)` writes every rendered page to `_pages/<file_key>/page-<page_index:05d>.png` (`page_image_object_key`) and builds one record per page with `modality="image"`, `record_type="page"`, and `image_ref = {page_index,bucket,key}`. Pages without a PNG go back through the text path.

`drop_generated_page_images(remote)` removes `_pages/` keys from every source listing before the ledger diff. These keys are output, not input; feeding them back would index a PNG as text each tick. `drop_webscrape_control_objects` removes `*_scrp.txt` manifests and scrape run folders the same way.

## 8. Chunking — eight strategies
`chunk_size` (100–8000, default 1000) and `chunk_overlap` (0–2000, default 120) are profile columns. Strategy settings live in `chunk_config`. The fanout clamps a stored overlap to `size - 1`.

| Stored value | Algorithm | `chunk_config` keys |
|---|---|---|
| `recursive` | split headings/blank-line blocks, pack into the window with overlap | none |
| `fixed` | hard word window, ignores structure | none |
| `section` | one chunk per layout block; a block over the window is cut | none |
| `context_aware` | embed adjacent sentences, split groups at topic shifts, then pack | `semantic_threshold_type` (`standard_deviation` / `percentile` / `interquartile`), `semantic_threshold_amount` 0.5–3.0 |
| `parent_child` | parent blocks of `chunk_size`, each cut into child chunks; emits `parent` then `child` records | `child_chunk_size` 0–2000 (0 derives `min(size/3, size/2)`, minimum 80), `child_overlap` 0–500 |
| `contextual` | recursive chunks with one chat-written context sentence prefixed; one model call per chunk | `context_model` (chat model, required), `context_max_tokens` 50–500 |
| `page_level` | one record per page; a page over the limit is cut on paragraph boundaries | `max_page_chars` 0–20000 (0 applies the 8000-character ceiling) |
| `sentence_window` | non-overlapping windows of `2n+1` sentences, then one record per sentence | `window_sentences` 1–10 |

`sentence` and `layout` are retired from the form but still accepted at the API edge and executed. A bad key, range or option is `422 CHUNK_CONFIG_INVALID`; `chunk_overlap >= chunk_size` is `422 CHUNK_OVERLAP_TOO_LARGE`.

Implementation anchors: `chunk_text` handles recursive, fixed, section, context_aware; `chunk_parent_child`, `chunk_sentence_window`, `chunk_page`, `chunk_textual` are called directly. `_plans_for` routes the three multi-record strategies. `_chunk_pages` sets `chunk_index` per page, carries `modality` and `image_ref`, and emits `parent_ref = "<page_index>:<parent_ordinal>"`.

`context_aware` needs `similarities` per page. `_context_similarities` flattens every sentence of the file's pages into one `embed_passages` batch (the shared client splits it at 256) and computes adjacent cosine similarities; a failure yields `{}` and the strategy falls back to size-only packing. `contextual` needs `contexts` per chunk. `_chunk_contexts` calls the chat model once per chunk (`CONTEXT_PROMPT`); the first failure on a page stops calls for that page and the remaining chunks store plain, so a model outage degrades to Recursive Chunking instead of failing the file.

## 9. Modality
`modality_mode` is `text` or `text_images`.

- `text`: extract pages, run the strategy pre-pass, chunk, embed every text record with `text_embedding_model`, write one document per record.
- `text_images`: render every page to a 150 dpi PNG, write it under `_pages/`, embed the PNG with `image_embedding_model`, and store one record per page. `enabled_types` is intersected with `{"vector_qdrant"}` so the page-image path writes only the vector store; text stores are skipped. Pages that render no image fall back to the text path.
- A page-image product's text pages (a DOCX, for example) still get vectors, embedded with the image model so one collection keeps one vector space.

`_assign_image_chunk_indexes` moves every image record's `chunk_index` above its page's text chunks. Two records sharing `(page_index, chunk_index)` would collide on one Redis key and one relational row.

## 10. Embeddings
All embeddings go through the LiteLLM proxy (`EmbeddingClient`, `shared-libs/platform-common/src/platform_common/embeddings/dense.py`), model default `nvidia-embed-nemo3.5-1B-multimodal`, returning **2048 dimensions**.

| Rule | Behaviour |
|---|---|
| Batch size | `_MAX_EMBED_BATCH = 256` in the shared client; larger lists are split into 256-input requests |
| Input cap | `_MAX_EMBED_CHARS = 16_000`; longer text is truncated |
| Encoding format | Every request sets `encoding_format="float"` because NVIDIA NIM rejects its own default and requires one of the float encodings |
| Fanout calls | `_embed_records` embeds one chunk per `embed_passage` call, not one batch per file |
| Text fallback | a LiteLLM failure falls back to FastEmbed `BAAI/bge-small-en-v1.5` (384 dimensions) |
| Mixed batch | `_same_dimension` raises when a batch returns two lengths; a partially failed batch is an error, never a mixed store |
| Image fallback | `embed_image_png` has no fallback and raises; a zero vector of a guessed length would be stored as if it described the page |
| Dimension source | derived from the returned vector, never from a config row |
| Qdrant | `ensure_collection(vector_size=len(first_vector), recreate_on_mismatch=False)`; a dimension disagreement is an error, because recreating deletes every point |
| pgvector | HNSW index created only when `vector_dim <= 2000`; above that the column is exact-scanned and a warning is logged |

`needs_vectors` is true when `vector_qdrant` is enabled or `relational_pgvector` is enabled with `store_embeddings`. Image and text records are embedded separately; a text-with-images product embeds both groups with the image model so one vector space remains.

## 11. Destinations
Four writers and four purgers live in `universal_fanout.py`, keyed by `destination_type`.

| `destination_type` | Store | Default config keys |
|---|---|---|
| `vector_qdrant` | Qdrant collection `kp_<slug>_<id8>` | `collection_name`, `hnsw_m` (16), `hnsw_ef_construct` (100) |
| `lexical_opensearch` | OpenSearch index `kp_<slug>_<id8>` | `index_name`, `bm25_k1` (1.2), `bm25_b` (0.75), `sparse_model`, `number_of_shards` (1), `number_of_replicas` (0), `refresh_interval` (`1s`) |
| `relational_pgvector` | Postgres schema `kp_<slug>_<id8>`, table `chunks` plus structured-file tables and `_structured_tables` | `schema_name`, `table_name` (`chunks`), `store_embeddings` (true) |
| `cache_redisvl` | Redis prefix `kp:<slug>:<id8>` | `index_prefix`, `ttl_seconds` (86400), `similarity_threshold` (0.85), `parent_child_mapping` (true), `raptor_summaries` (false), `summary_model` |

Connection values come from the environment, not the config; store names are namespaced per product by `apply_store_namespace`. `graph_neo4j` was removed by migration `010_knowledge_products`; no writer or purger remains.

Writer anchors:

- `_write_qdrant` builds one point per record with `_build_fanout_payload`, skips an empty text record unless it has a PNG, and upserts four points per request because a page-image batch can reach ~11 MB.
- `_write_opensearch` creates the index with the stored shard/replica/refresh settings and posts one document per record with `bm25_k1`, `bm25_b` and `sparse_model`.
- `_write_postgres` creates the schema and table, adds missing `source_id`, `chunk_index`, `modality`, `record_type`, `parent_ref` columns, creates the source/file index and conditionally the HNSW index, then inserts one row per record.
- `_write_redis` writes one JSON key per record at `<prefix>:<source_id>:<file_key>:<page>:<chunk>`, optionally a `<base>:children` set, and `<base>:summary` when RAPTOR is on.

## 12. Fanout isolation
`execute_universal_fanout_sync` loops sources, then objects. Each file is wrapped in `try/except`; one failure publishes `file_failed` and does not stop the tick. Per file:

1. Detect change and missing destinations; purge on change.
2. Download bytes, write a temp file with the real suffix; extract pages, then load structured tables when applicable.
3. Apply modality and chunking (in `asyncio.to_thread` for the blocking paths).
4. Embed once per tick, then run every missing destination concurrently with `asyncio.gather(..., return_exceptions=True)`.
5. Merge successful destination types into `destinations_synced`; store the first error message; set `status`.

A destination failure leaves that type out of `destinations_synced`, so the next tick retries it. The others keep their writes. There is no partial-row rollback by design; the ledger is the retry record.

Events published to the per-product buffer and SSE: `tick_start`, `file_start`, `page_image_missing`, `destination_start`, `destination_done`, `destination_failed`, `file_synced`, `file_deleted`, `file_failed`, `tick_done`. The buffer replays at most the last 200 events and is lost on restart.

## 13. Purge
Each purger matches a file by `(source_id, file_key)`:

| Destination | Match |
|---|---|
| Qdrant | filter `file_key` and `source_id`, delete points |
| OpenSearch | `_delete_by_query` on `file_key.keyword` / `file_key` phrase and `source_id.keyword` |
| Postgres | `DELETE FROM <schema>.<table> WHERE file_key = %s AND source_id = %s`, then `purge_structured_file` drops structured tables for that file/source |
| Redis | `KEYS <prefix>:<source_id>:<file_key>*`, delete |

A purge failure is logged, not raised. The fanout calls purgers in a thread because the clients are synchronous.

`purge_knowledge_product(product)` purges every ledger row from the destinations that hold it and deletes the ledger. `DELETE /api/knowledge-products/{id}` then deletes the product, stops its poller and clears the event buffer.

## 14. Profiles, fingerprint and Apply Profile
A profile is a snapshot. A product copies it on create and on Apply Profile; editing a profile never changes an existing product by itself.

`_pipeline_fingerprint(profile)` is SHA-256 over `chunk_size`, `chunk_overlap`, strategy, `json.dumps(chunk_config, sort_keys=True)`, `modality_mode`, `text_embedding_model`, `image_embedding_model`. A product with no profile hashes the defaults (`1000/120`, `recursive`, `{}`, `text`, deployment models).

`POST /api/knowledge-products/{id}/apply-profile` (`ApplyProfileRequest.ingestion_profile_id` optional; stored link otherwise; none → `422 PROFILE_REQUIRED`):

1. Re-copy destinations and derive per-product store names.
2. `pipeline_changed = product.pipeline_fingerprint != _pipeline_fingerprint(profile)`.
3. `removed` destinations and destinations whose config changed are stale; a fingerprint change makes every incoming destination stale.
4. Purge before rows change, because purgers read the old config off them.
5. Delete removed rows, update changed rows, insert new rows, set the fingerprint, commit.
6. Re-register the poller, which fires one sync.

Response: `{status:"applied", profile_id, profile_name, added[], updated[], removed[], purged_files}`.

## 15. Pipeline records and assistant slugs
A pipeline is an **assistant** when its `rag_strategy` is one of `vector`, `lexical`, `hybrid`, `self_rag`, `corrective`, `adaptive`, `image_vision`, `structured` (`ASSISTANT_STRATEGIES`). It owns no documents; it reads the Knowledge Product's stores. `strategy_config` JSONB holds adaptive/self-reflective settings. `structured` requires `relational_pgvector`; `image_vision` requires `vector_qdrant`; adaptive/self-reflective patterns require Qdrant or OpenSearch.

| Field | Meaning |
|---|---|
| `name` | 1–128; slug source |
| `description` | 8–512; shown as the assistant name in chat |
| `slug` | lower-case, non-alphanumerics collapsed to `-`, trimmed to 64, fallback `assistant`; made unique with `-2`, `-3` |
| `knowledge_product_id` | the product whose stores are read |
| `rag_strategy` | retrieval mode or generation pattern |
| `chat_model` | generation model; `vision` kind for `image_vision` |
| `embedding_model` / `sparse_embedding_model` | query embedding models |
| `prompt_template_id` / `guardrails_config_id` | optional behaviour |
| `retrieve_limit` / `rerank_enabled` / `rerank_top_k` / `rerank_model` | retrieval defaults |
| `model_settings` | `temperature`, `top_p`, `top_k`, `max_tokens` |

`POST /api/pipelines` validates that an assistant strategy names a Knowledge Product, a chat model and a supported store set; `_unique_slug` enforces uniqueness. `GET /api/pipelines/by-slug/{slug}` is the retrieval resolver's read path and returns `is_assistant`, `knowledge_product` with `destinations` and `modality_mode`, the strategy and the saved settings. When a non-assistant record is later updated into an assistant strategy and has no slug, one is assigned.

## 16. Limits
- No OCR; a scanned PDF with no text layer indexes no text.
- No image/audio/video parsers; unknown binaries take the UTF-8 fallback.
- pgvector skips HNSW above 2000 dimensions; the 2048 default is exact search.
- Qdrant refuses to recreate a mismatched collection.
- Chunking changes are invisible to ETag/size; re-index with Apply Profile.
- `text_images` writes one record per page and does not chunk.
- The `dataset-fabric` bucket must never be a source.
- Structured `.sql` sources execute as trusted scripts; structured tables are only written when `relational_pgvector` is enabled. A table name collision is replaced on reload after the old tables are purged.

## Recreate checklist
- [ ] Create `source-<name>-<id8>` buckets and keep `dataset-fabric` out of every source listing.
- [ ] Implement source and product pollers with the 3 s / 5 s-floor / 300 s intervals and the Redis sync lock.
- [ ] Diff by ETag + size against `knowledge_product_files`; purge changed and deleted files from the destinations that hold them.
- [ ] Implement `iter_file_pages` (PDF/DOCX/CSV/JSON/text/fallback, NUL stripping, 150 dpi PNG) and all eight chunk strategies plus the retired `sentence` and `layout` names; validate `chunk_config` and overlap at the API edge.
- [ ] Embed through the shared 256-input LiteLLM client, derive the dimension from the vector, reject mixed lengths, and keep the Qdrant collection from being recreated.
- [ ] Write and purge each of the four destinations with the config keys in §11 and per-file isolation.
- [ ] Hash the fingerprint, purge on change, and re-register the poller on Apply Profile.
- [ ] Derive a unique slug for assistant pipelines and serve `GET /api/pipelines/by-slug/{slug}`.
- [ ] Load and purge structured formats in the product schema beside `chunks` with `_structured_tables` metadata.
- [ ] Accept all eight assistant strategies and validate each strategy's required destination set.
