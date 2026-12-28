# 04 — Ingestion Profiles

## 1. Purpose and Route

- **Nav label:** Ingestion Profiles
- **Component:** `frontend/src/pages/IngestionProfilesPage.tsx`
- **Route:** `/ingestion-profiles`
- **Backend:** `apps/api/routes/ingestion_profiles.py`, prefix `/api/ingestion-profiles`, host `8007`

A profile is a reusable bundle of destination stores, chunking settings, modality and embedding models. A Knowledge Product **copies** a profile into its own destination rows on creation or on Apply Profile. Editing a profile never changes a product that already exists.

## 2. UI Layout and Sections

### List page

- Header **Ingestion Profiles**, **Refresh**, **Create Ingestion Profile**.
- Stat cards: Total Profiles, Knowledge Products Using A Profile, Destination Catalogue (always 4).
- One card per profile: name, `N of M destinations`, `Chunk <size> / <overlap>` (text mode only), `Chunking: <strategy>` (text mode only), `Text only` or `Text + page images`, `Pages: <image_embedding_model>` (page-image mode only), `DISABLED` when disabled, description, a chip per destination, usage count, **Edit** and **Delete**.
- Delete opens `ConfirmDialog`; a profile referenced by a product is refused with `409 PROFILE_IN_USE`.

### Create / Edit modal

1. Profile name (1–128, unique), description, enabled.
2. **Modality**: `Text only` (`text`) or `Text with images` (`text_images`).
3. **Chunking** (text mode only): strategy select, strategy description, strategy-specific settings, and **Text Embedding Model** (one model for every destination).
4. **Page Images** (page-image mode only): **Multimodal Embedding Model**.
5. **Configure Destination Stores**: one card per catalogue entry with enable checkbox and typed field grid. Connections come from the server environment; vector dimensions are derived from the model.
6. Footer Cancel / Create or Update.

The form validates: name required, overlap below size, a text model in text mode, an image model in page-image mode, a context model for `contextual`, at least one destination enabled.

## 3. API Endpoints Used

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/ingestion-profiles` | list profiles with destinations and `product_count` |
| `GET` | `/api/ingestion-profiles/chunk-strategies` | strategy catalogue and per-strategy fields |
| `POST` | `/api/ingestion-profiles` | create (201) |
| `GET` | `/api/ingestion-profiles/{id}` | one profile |
| `PATCH` | `/api/ingestion-profiles/{id}` | partial update; a supplied `destinations` list replaces the set |
| `DELETE` | `/api/ingestion-profiles/{id}` | delete when unreferenced |
| `GET` | `/api/knowledge-products/destinations/options` | destination catalogue and field schemas |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=` | model picker (embedding/chat/vision/sparse) |
| `POST` | `/api/knowledge-products/{product_id}/apply-profile` | re-copy a profile onto a product |

## 4. Backend Behaviour

### Profile fields

| Field | Type / bounds | Default |
|---|---|---|
| `name` | unique text, 1–128 | — |
| `description` | text, nullable | — |
| `enabled` | boolean | `true` |
| `chunk_size` | int 100–8000 | `1000` |
| `chunk_overlap` | int 0–2000 | `120` |
| `chunk_strategy` | enum, 8 offered + 2 retired | `recursive` |
| `chunk_config` | JSONB | `{}` |
| `modality_mode` | `text` \| `text_images` | `text` |
| `text_embedding_model` | text, 1–128 | `nvidia-embed-nemo3.5-1B-multimodal` |
| `image_embedding_model` | text, nullable | `nvidia-embed-nemo3.5-1B-multimodal` |

Both embedding defaults are the same multimodal model, `nvidia-embed-nemo3.5-1B-multimodal`. It returns **2048 dimensions**, which matches the existing collections. The older `nvidia-embed-textonly` / `nvidia-embed-multimodal` defaults were end-of-life and were replaced. When a profile is created without an image model, the server stores `DEFAULT_IMAGE_EMBEDDING_MODEL` (the same model).

`collab-embeddinggemma-2` is also served by LiteLLM and accepts both text and page images at **768 dimensions**; it can be selected for either model field when the product's stores are sized for 768 dimensions.

Destination rows live in `ingestion_profile_destinations`: `destination_type`, `enabled`, `config`, unique per profile+type. The four types are `vector_qdrant`, `lexical_opensearch`, `relational_pgvector`, `cache_redisvl`. When `relational_pgvector` is enabled, structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) are loaded as real tables in the product's schema beside `chunks`, with metadata in `_structured_tables`; this is the store that serves the Structured RAG strategy.

### Chunk strategies

The catalogue is `apps/api/routes/chunk_strategies.py`. `chunk_size`/`chunk_overlap` are profile columns; every other setting lives in `chunk_config`.

| Stored value | Label | Extra settings |
|---|---|---|
| `recursive` | Recursive Chunking | — |
| `fixed` | Fixed-Size Chunking | — |
| `section` | Structure-Aware / Document-Aware | — (PDF layout blocks) |
| `context_aware` | Semantic Chunking | `semantic_threshold_type`, `semantic_threshold_amount` 0.5–3.0 |
| `parent_child` | Parent-Child / Hierarchical | `child_chunk_size` 0–2000, `child_overlap` 0–500 |
| `contextual` | Contextual Chunking | `context_model` (chat), `context_max_tokens` 50–500 |
| `page_level` | Page-Level Chunking | `max_page_chars` 0–20000 |
| `sentence_window` | Sentence-Window Chunking | `window_sentences` 1–10 |

`sentence` and `layout` are retired from the form but still accepted at the API edge so old rows keep working. A bad `chunk_config` key, range or option answers `422 CHUNK_CONFIG_INVALID`; `chunk_overlap >= chunk_size` answers `422 CHUNK_OVERLAP_TOO_LARGE`.

### Modality and the fanout

- `text`: the fanout extracts pages, runs any strategy pre-pass, chunks, embeds every text record once with `text_embedding_model`, and writes one document per chunk.
- `text_images`: the fanout renders each document page to a 150 dpi PNG, writes it to `_pages/<file_key>/page-<n>.png`, embeds it with `image_embedding_model`, and writes one record per page. A page that renders no image falls back to the text path with `text_embedding_model`.
- `text_images` writes only `vector_qdrant`: the fanout intersects the enabled destinations with `{vector_qdrant}`, so OpenSearch, Postgres and RedisVL remain enabled in the profile but receive no page records.
- A product with no profile falls back to `recursive`, `1000 / 120`, `text`, and the deployment embedding defaults.

### Apply Profile and purge

`POST /api/knowledge-products/{id}/apply-profile` re-copies the profile (body may carry `ingestion_profile_id`; otherwise the stored link is used; none → `422 PROFILE_REQUIRED`).

1. Re-copy destinations, deriving per-product store names.
2. Compare the product's `_pipeline_fingerprint` with the profile's current value. The hash covers chunk size, overlap, strategy, `chunk_config` (sorted keys), modality, `text_embedding_model` and `image_embedding_model`.
3. If the fingerprint changed, purge **every** destination. If only one destination config changed, purge that destination.
4. Purge runs before rows change, because purgers read the old config from them.
5. Delete removed rows, update changed rows, insert new rows, set the fingerprint, commit, re-register the poller (which fires one sync).

Response: `{status, profile_id, profile_name, added, updated, removed, purged_files}`.

## 5. Data and Configuration Touched

- Tables: `ingestion_profiles`, `ingestion_profile_destinations`, and product copies in `knowledge_product_destinations`.
- Destination configs: tuning only (`hnsw_m`, `hnsw_ef_construct`, `bm25_k1`, `bm25_b`, `sparse_model`, shard/replica/refresh, `store_embeddings`, `table_name`, `ttl_seconds`, `similarity_threshold`, `parent_child_mapping`, `raptor_summaries`, `summary_model`). Connection values and store names come from the environment or are derived per product.
- Settings: `embedding_model`, `multimodal_embedding_model`, `sparse_embedding_model`, LiteLLM base URL/key, store endpoints.

## 6. Limits and Notes

- A profile is a snapshot. Editing it does nothing to existing products until Apply Profile is pressed.
- A product page shows **Apply Profile** only when it has a linked profile; legacy inline-config products do not.
- Changing chunking does not look like a file change to the poller (etag/size), so a plain poll will not re-index. Apply Profile is the trigger.
- `DELETE` is blocked while any product references the profile (`409`), because the FK is `SET NULL` and a delete would silently orphan the link.
- `text_images` is page-level only: no chunking runs on that path.
- Because `text_images` indexes only Qdrant, enabling the other destinations on such a profile does not populate them.
- pgvector's HNSW index is capped at 2000 dimensions; with a 2048-dimension model the relational writer skips the index and search becomes an exact scan.
