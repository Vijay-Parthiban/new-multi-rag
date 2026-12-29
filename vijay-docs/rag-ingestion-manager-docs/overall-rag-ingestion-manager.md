# Overall — RAG Ingestion Manager

## 1. Purpose

`rag-ingestion-manager` is the document ingestion, storage and multi-sink synchronization service of the `new-multi-rag` platform.

It brings documents from sources — per-source MinIO buckets, manual browser uploads, legacy local folders and Apache NiFi connectors (Google Drive, Amazon S3, Azure Blob) — into MinIO, then fans each Knowledge Product's content into four RAG stores: dense vectors, a BM25 lexical index, relational chunks/structured tables and a Redis semantic cache.

Page documents:

- [01 — Overview Dashboard](./01-overview-dashboard.md)
- [02 — Fabric Viewer](./02-fabric-viewer.md)
- [03 — Knowledge Fabric](./03-knowledge-fabric.md)
- [04 — Ingestion Profiles](./04-ingestion-profiles.md)
- [05 — Knowledge Hub](./05-knowledge-hub.md)

## 2. Services and Ports

The backend is a FastAPI app (`backend/apps/api/main.py`) on container port 8000, published as host **8007**. Its lifespan starts the in-process source and Knowledge Product pollers.

| Service | Role | Port |
|---|---|---|
| `api` | REST API + pollers | host `8007` → container `8000` |
| `worker` | Redis queue consumers + APScheduler cron | — |
| `pathway-worker` | connector-sync queue consumer + 10 s source poll | — |
| `web` (frontend) | Vite/React SPA | `5173` (compose may also expose `5174` on the host) |
| `migrate` | Alembic migrations | — |
| `minio` | object storage | `9000`, console `9001` |
| `postgres` | metadata store (pgvector image) | `5432` |
| `qdrant` | dense vector store | `6333` |
| `opensearch` | lexical store | `9200` |
| `redis` | queues, locks, RedisVL cache | `6379` |
| `scraper-api` / `scraper-worker` | web scraper (host by default, compose `scraper` profile) | `8000` |
| `guardrails-service` | guardrails for the retrieval stack, not part of this project | `18000` |

Frontend API base: `VITE_API_URL`, default `""` through the Vite proxy (`api.ts` also defaults to relative `/api`). With compose, `VITE_API_URL=http://localhost:8007`.

Authentication is an app-wide `verify_request` (`src/shared/auth.py`): browser calls use
`Authorization: Bearer <Keycloak access token>` validated against the realm JWKS with `iss`,
`aud`, and role checks (`rag-viewer` read/chat, `rag-editor` write/run, `rag-admin` delete/archive).
Workers and internal calls keep `X-API-Key` or `?api_key=`. `/health`, `/docs`, `/openapi.json`,
`/redoc` and `/otlp/v1/traces` are public. Set `KEYCLOAK_ENABLED=false` to use only the legacy
`API_KEY` mode.

## 3. Ingestion Flow

```
source (MinIO bucket / local folder / connector)
        |
        v
Ingestion Profile  (chunking, modality, embedding models, destination tuning)
        |
        v
Knowledge Product  (copies the profile's destinations, derives per-product store names)
        |
        v
universal fanout: extract -> (page images | chunk | structured loader) -> embed once -> parallel write
        |
        +--> vector_qdrant       (dense HNSW)
        +--> lexical_opensearch  (BM25)
        +--> relational_pgvector (chunks table + structured tables)
        +--> cache_redisvl       (per-chunk JSON cache)
```

1. **Source creation** (`POST /api/sources`) makes a deterministic bucket `source-<name>-<id8>`. A manual source accepts browser uploads; a connector source pulls through NiFi into the same bucket.
2. **Ingestion Profile** (`/ingestion-profiles`) stores the destination set plus `chunk_size`, `chunk_overlap`, `chunk_strategy`, `chunk_config`, `modality_mode`, `text_embedding_model` and `image_embedding_model`.
3. **Knowledge Product** (`POST /api/knowledge-products`) links sources and copies a profile. Store names are derived per product (`kp_<slug>_<id8>`, Redis `kp:<slug>:<id8>`), so two products can share one profile and stay isolated.
4. **Polling**: each enabled product has an asyncio task. `live` runs every 3 s, a configured interval runs at max(5 s, value), otherwise 300 s. A source upload/delete triggers an immediate `sync_knowledge_product`. A cross-process Redis lock prevents the API poller and the pathway worker from fanning out the same product twice.
5. **Fanout**: compare ETag + size with the ledger, skip unchanged files, purge changed/removed files, extract pages (`page_yielder`), load structured files into the relational schema when applicable (`structured_loader`), chunk (`text_splitter`), embed once per record per tick, then write the four destinations concurrently. Destination writes stamp `store_contract_version`; a tick that adds, updates or deletes files increments Redis `knowledge:sync:version:{product_id}`.
6. **Ledger**: `knowledge_product_files` records status and `destinations_synced`; SSE events stream progress to the product page.

Apply Profile re-copies a profile and compares `_pipeline_fingerprint` (chunk size/overlap/strategy/config, modality, both embedding models). A changed fingerprint purges every destination; a single changed destination config purges that destination.

Dataset artifacts from the retrieval side are written to the `dataset-fabric` bucket, which no ingestion source lists, so a dataset file is never ingested into a product's destinations.

## 4. Destinations

| `destination_type` | Store | Write |
|---|---|---|
| `vector_qdrant` | Qdrant | one point per record, dense vector, `hnsw_m`/`hnsw_ef_construct` at collection creation |
| `lexical_opensearch` | OpenSearch | one document per record, BM25 metadata |
| `relational_pgvector` | Postgres + pgvector | one row per record in `<schema>.chunks`, optional embedding; structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) also become tables in `<schema>` with metadata in `_structured_tables` |
| `cache_redisvl` | Redis | one JSON key per record, optional children set and summary |

`graph_neo4j` was removed. Its rows were deleted by migration `010_knowledge_products` and its legacy nodes by `scripts/purge_neo4j_legacy.py`; no writer or purger remains.

## 5. Storage and Models

**PostgreSQL** is the metadata store (`database_url`; async form `postgresql+asyncpg://`). Tables cover sources, connectors, directories, files, pipelines, ingestion profiles, knowledge products and their ledgers/links.

**MinIO** holds source buckets plus page images under `_pages/<file_key>/`. Local storage (`storage_path`, default `./storage`) holds `temp/`, `staging/`, `uploads/` and `local_sources/`.

**Embeddings** go through the LiteLLM proxy at `LITELLM_BASE_URL`:

| Setting | Default |
|---|---|
| `embedding_model` | `nvidia-embed-nemo3.5-1B-multimodal` |
| `multimodal_embedding_model` | `nvidia-embed-nemo3.5-1B-multimodal` |
| `sparse_embedding_model` | `Qdrant/bm25` |
| `summary_model` | `og-muse-ember-1.1` |
| `caption_model` | `og-muse-ember-1.1-vision` |

Both embedding defaults moved off the end-of-life `nvidia-embed-textonly` / `nvidia-embed-multimodal` to `nvidia-embed-nemo3.5-1B-multimodal`. It returns **2048 dimensions**, matching the existing collections. `collab-embeddinggemma-2` is also served and accepts text and page images at **768 dimensions**. The vector dimension is derived from the model output, never stored in a config. A failed text embedding falls back to FastEmbed `BAAI/bge-small-en-v1.5` (384 dims); because of that fallback the fanout rejects a mixed-length batch. An image embedding has no fallback and raises.

Other connection defaults: `qdrant_url` `http://localhost:6333`, `opensearch_url` `http://opensearch:9200`, `redis_url` `redis://localhost:6379/0`, `minio_endpoint` `minio:9000`.

## 6. Operations

- **Start**: `scripts/dev.sh` brings up the data tier plus api, worker and web; its host subcommands do not start `pathway-worker`, so start the optional poller with `uv run python -m apps.pathway_worker.main` or use compose (the compose stack includes `pathway-worker`); `migrate` applies Alembic.
- **Health/docs**: `GET /health`, `/docs`, `/openapi.json`.
- **Observed state**: Overview counters, Fabric Viewer file lists, Knowledge Fabric source status, Knowledge Hub ledger and SSE, destination inspection.
- **Recovery**: a paused destination keeps its old data and is excluded from `destinations_synced`; resuming it lets the next tick catch up. A product with all destinations paused stops polling. Deleting a product purges every tracked file first.
- **Migrations**: Alembic under `backend/alembic/versions`; head is `021_structured_strategy`. `019_image_vision_strategy`, `020_adaptive_strategy` and `021_structured_strategy` add the later assistant strategies; `016_chunk_config_page_images` adds the later chunk strategies.

## 7. Known Limits

- No OCR: scanned PDFs with no text layer index no searchable text.
- No image/audio/video parsers; unsupported binaries take the UTF-8 fallback.
- pgvector skips the HNSW index above 2000 dimensions; the 2048-dimension default searches exactly.
- Qdrant refuses to recreate a collection whose dimension disagrees, to avoid deleting all points.
- Chunking changes are invisible to ETag/size change detection; Apply Profile is required to re-index.
- Structured loading requires `pandas`, `openpyxl` and `pyarrow` (declared in `backend/pyproject.toml`); a `.sql` file is executed as a script against the product schema and is trusted source input.
- The `dataset-fabric` bucket is deliberately outside the ingestion source set; do not point a source at it.
