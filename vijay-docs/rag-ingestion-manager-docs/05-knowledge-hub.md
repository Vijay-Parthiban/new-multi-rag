# 05 — Knowledge Hub

## 1. Purpose and Route

- **Nav label:** Knowledge Hub
- **Components:** `frontend/src/pages/KnowledgeStorePage.tsx`, `frontend/src/pages/KnowledgeProductPage.tsx`
- **Routes:** `/knowledge-store` (list) and `/knowledge-store/:id` (product detail)
- **Backend:** `apps/api/routes/knowledge_products.py`, prefix `/api/knowledge-products`, host `8007`

A Knowledge Product links one or more MinIO source buckets to a set of ingestion destinations and syncs continuously. There is no manual sync route; the product poller owns the schedule, and source changes trigger an immediate sync.

## 2. UI Layout and Sections

### List page `/knowledge-store`

- Header **Knowledge Hub**, **Refresh**, **Create Knowledge Product**.
- Stat cards: Total Products, Connected MinIO Buckets, Active RAG Sinks, and a static "4 Parallel Sinks".
- One card per product: name, status, poll mode, linked bucket chips, **Pause All / Resume All**, edit, delete, destination cards with derived store names and **Test Link**, linked pipeline chips, and a **Create / Manage Pipelines** link.
- The card body opens `/knowledge-store/<id>`; action buttons stop propagation.
- Delete opens `ConfirmDialog` with source count, destination count and indexed-file count.

### Product page `/knowledge-store/:id`

- Breadcrumb, name, status, polling mode, **Back to Knowledge Hub**, **Pause All Destinations / Resume All**.
- Badges when a profile is linked: `Profile: <name>`, `Chunk <size> / <overlap>`, `Chunking: <strategy>`, and `Modality: Text + images` (page-image mode only).
- Stat cards: Source Buckets, Files Indexed, Pages Indexed, Last Sync.
- **Live Fanout** timeline: MinIO → Parse & chunk → destination chips; event counters and a scrolling log from Server-Sent Events.
- **Destination Stores**: one card per destination with enabled/paused state, store name, last sync, error, **Pause/Resume**, **Inspect Store**, **Configure**.
- **Ingested Files** table: File Key, Source, Status, Pages, Destinations, Updated.
- **Apply Profile** appears only when the product has a linked profile.

The page polls `GET /{id}` and `GET /{id}/files` every 5 s; the store inspector is not part of that poll.

## 3. API Endpoints Used

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/knowledge-products` | list products with counters |
| `POST` | `/api/knowledge-products` | create product |
| `GET` | `/api/knowledge-products/{id}` | product detail |
| `PATCH` | `/api/knowledge-products/{id}` | edit name/description/schedule/sources/destinations |
| `DELETE` | `/api/knowledge-products/{id}` | purge artifacts and delete |
| `GET` | `/api/knowledge-products/{id}/files` | ingested-file ledger |
| `GET` | `/api/knowledge-products/{id}/events` | SSE fanout progress |
| `GET` | `/api/knowledge-products/{id}/inspect/{destination_type}` | live store read-back |
| `POST` | `/api/knowledge-products/{id}/apply-profile` | re-copy linked profile |
| `PATCH` | `/api/knowledge-products/{id}/destinations/{destination_id}` | pause/resume one destination |
| `POST` | `/api/knowledge-products/{id}/pause-all` | pause all destinations |
| `POST` | `/api/knowledge-products/{id}/resume-all` | resume all destinations |
| `POST` | `/api/knowledge-products/{id}/test-connection` | test one destination config |
| `GET` | `/api/knowledge-products/destinations/options` | catalogue and field schemas |
| `GET` | `/api/knowledge-products/config/litellm-models` | model picker |
| `GET` | `/api/sources` | source checkboxes in the dialog |
| `GET` | `/api/ingestion-profiles` | profile select in the dialog |

## 4. Backend Behaviour

### Fanout destinations

| `destination_type` | Store | Product name |
|---|---|---|
| `vector_qdrant` | Dense vector (Qdrant) | `kp_<slug>_<id8>` collection |
| `lexical_opensearch` | BM25 lexical (OpenSearch) | `kp_<slug>_<id8>` index |
| `relational_pgvector` | Relational chunks (Postgres/pgvector) | `kp_<slug>_<id8>` schema, table `chunks` |
| `cache_redisvl` | Semantic cache (RedisVL) | prefix `kp:<slug>:<id8>` |

`execute_universal_fanout_sync(db, product)`:

1. Resolves sources and enabled destinations.
2. Lists objects per source; compares each object's ETag and size with the `knowledge_product_files` ledger.
3. Skips an unchanged object already present in every enabled destination. A changed object is purged from destinations that hold it and re-indexed. An object that left the bucket is purged and its ledger row deleted.
4. Extracts pages with `page_yielder`, chunks with `_chunk_pages` using the profile's strategy/size/overlap/config (or `recursive 1000/120` without a profile).
5. Embeds text records once per tick with `text_embedding_model`; on a `text_images` profile, page-image records with `image_embedding_model`.
6. Writes all destinations in parallel with `asyncio.gather(..., return_exceptions=True)`; one failure is recorded, the others complete.

### Ledger and events

`knowledge_product_files` is unique on `(product, source, file_key)` and stores `etag`, `size_bytes`, `content_hash`, `status` (`pending`/`syncing`/`synced`/`failed`), `pages_indexed` (source pages, not chunks), `destinations_synced`, `error_message`, `last_synced_at`. A file is `synced` only when every enabled destination holds it.

`GET /{id}/events` streams SSE events: `tick_start`, `file_start`, `page_image_missing`, `destination_start`, `destination_done`, `destination_failed`, `file_synced`, `file_deleted`, `file_failed`, `tick_done`, each with `seq` and `ts`. The frontend uses `fetch` + `ReadableStream` so it can send `X-API-Key`.

### Polling and purge

`register_knowledge_poller(product_id)` starts one asyncio task per enabled product and fires one immediate sync. Intervals: `live` = 3 s; `sync_interval_seconds` = max(5, value); minutes = max(5, value*60); neither = 300 s. A product with every destination paused stops polling. `sync_knowledge_product` guards with an in-process set plus a cross-process Redis lock.

`DELETE /{id}` calls `purge_knowledge_product`, which purges every tracked file from the destinations that hold it, deletes ledger rows, stops the poller and clears the event buffer.

### Create / edit dialog

- Name (unique), enabled, description.
- **Ingestion Profile** select with a read-only summary; no destination config, no store name, no model picker here.
- Sync mode live/scheduled with interval and unit; server enforces `INTERVAL_REQUIRED` for a scheduled product with no interval.
- Source checkboxes over `GET /api/sources`.

## 5. Data and Configuration Touched

- Tables: `knowledge_products`, `knowledge_product_sources`, `knowledge_product_destinations`, `knowledge_product_files`.
- Stores: Qdrant collections, OpenSearch indices, Postgres schemas/tables, Redis keys, all per product.
- MinIO: linked source buckets (read); `_pages/` page images (write on `text_images`).
- Settings: Qdrant/OpenSearch/Postgres/Redis endpoints, `embedding_model`, `multimodal_embedding_model`, `summary_model`, Redis lock TTL.
- Dataset artifacts are written by the retrieval side into the `dataset-fabric` bucket, which no ingestion source lists, so a dataset file is never ingested by a Knowledge Product.

## 6. Limits and Notes

- No manual sync button. To force re-indexing, upload/delete a source object, resume a paused poller, or Apply Profile after a chunking change.
- A `text_images` product writes one record per page and does not chunk. There is no OCR; a scanned page with no text layer contributes no searchable text.
- The Qdrant writer refuses to recreate an existing collection whose dimension disagrees, because that would delete every point.
- pgvector's HNSW index is skipped above 2000 dimensions; the 2048-dimension default therefore searches exactly.
- The event stream is in-process and replays at most the last 200 events per product; a restart clears it.
- Destination inspection reads one store on open and on tab change; the 5 s page poll does not refresh it.
- Structured files `.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json` and `.xml` become tables in the product's Postgres schema; `.sql` scripts execute as trusted input and changed/deleted files drop their old tables and metadata rows.
