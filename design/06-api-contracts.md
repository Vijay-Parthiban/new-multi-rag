# 06 — API Contracts

This file enumerates every HTTP endpoint the platform exposes, grouped by owning service, with its request and response shape, status and error codes, authentication and the frontend page that calls it.

## 1. Conventions
Two FastAPI applications expose HTTP. The ingestion app (`rag-ingestion-manager/backend/apps/api/main.py`) listens on host `8007`; the retrieval app (`rag-retrieval-chat-manager/backend/apps/rag-api/src/rag_api/main.py`) on `8001`. The guardrails service is an internal dependency on `18000`, never called by a browser.

| Item | Ingestion (8007) | Retrieval (8001) |
|---|---|---|
| Auth dependency | `verify_request` (`src/shared/auth.py`) | `verify_request` (`libs/shared/src/rag_shared/auth.py`) |
| Browser auth | `Authorization: Bearer <Keycloak access token>` (JWKS `iss`/`aud` validation) | same |
| Service/internal auth | `X-API-Key` (or `?api_key=`) | same |
| Roles | `rag-viewer` read/chat; `rag-editor` write/run; `rag-admin` delete/archive/permanent delete | same |
| Disabled mode | `KEYCLOAK_ENABLED=false`; `API_KEY` empty is an open dev no-op | same |
| Public paths | `/health`, `/docs`, `/openapi.json`, `/redoc`, `/otlp/v1/traces` | same |
| Failure | `401 {"detail": "Invalid or missing authentication credentials"}`; `403 {"detail": "Role <role> required"}` | same |
| CORS | explicit `CORS_ALLOW_ORIGINS` defaults to the two Vite origins; no credentials | same |

The apps do not share an error envelope: ingestion returns `AppError` as `{"error":{"code","message","details"}}` (`apps/api/exceptions.py`), while retrieval returns `{"detail":...}` with a string or a coded object. A status code alone is not a contract; clients branch on the code strings above.

Retrieval-to-ingestion HTTP goes through `rag_shared.ingestion_client.IngestionClient` (pooled sync/async `httpx` clients, `X-API-Key` header, 15 s default timeout, 5 s metadata cache, and Pydantic validation against `shared_contracts.knowledge.KnowledgeProductRead` / `shared_contracts.pipelines.PipelineRuntimeRead`). Invalid upstream payloads fail as `IngestionContractError`; callers map them to `502`/`503` or their endpoint's coded error instead of passing unvalidated dicts through. Store field contracts and the sync-version key live in `shared_contracts.storage`.

## 2. Ingestion — `/api/sources`
Purpose: create and manage storage sources, their connector rows and their MinIO objects. Callers: `SourcesPage.tsx`, `SourceDetailPage.tsx`, `BrowsePage.tsx`, `FileBrowser.tsx`, both dashboards.

| Method | Path | Status | Request / response |
|---|---|---|---|
| `GET` | `/api/sources/connectors` | 200 | Static catalogue: `[{id,label,description}]` for `google_drive`, `s3`, `azure_blob` |
| `GET` | `/api/sources` | 200 | Array of source dictionaries with `connectors[]`, `pipeline_ids[]`, `total_files`, `minio_bucket` |
| `POST` | `/api/sources` | 201 | `SourceCreateRequest` → source dict; bucket `source-<name>-<id8>` |
| `GET` | `/api/sources/{id}` | 200 | One source dict |
| `PATCH` | `/api/sources/{id}` | 200 | `SourceUpdateRequest` (name, enabled, monitor modes, intervals, webscrape fields) |
| `DELETE` | `/api/sources/{id}` | 200 | Deletes links, bucket/folder, row, poller |
| `POST` | `/api/sources/{id}/connectors` | 201 | `ConnectorCreateRequest` |
| `GET`/`PATCH`/`DELETE` | `/api/sources/{id}/connectors/{cid}` | 200 | connector read/update/detach |
| `POST` | `/api/sources/{id}/connectors/{cid}/sync` | 200 | Sync one connector now |
| `POST` | `/api/sources/{id}/pipeline/{pid}` | 200 | `LinkPipelineRequest` (`monitor_mode`, `sync_interval_minutes`) |
| `DELETE` | `/api/sources/{id}/pipeline/{pid}` | 200 | Unlink |
| `GET` | `/api/sources/{id}/files?prefix=` | 200 | `[{key,size,last_modified}]`; no etag or content type |
| `POST` | `/api/sources/{id}/files` | 201 | Multipart `files`; writes objects, recomputes counters, triggers linked syncs |
| `DELETE` | `/api/sources/{id}/files?key=` | 200 | Deletes one object and re-triggers sync |
| `GET` | `/api/sources/{id}/files/content?key=` | 200 | Raw bytes with guessed media type |
| `POST`/`GET` | `/api/sources/{id}/sync`, `/webscrape` | 200 | Manual connector sync; scrape switch and manifest status |
| `POST` | `/api/sources/{id}/webscrape/scan`, `/events` | 200 | Rescan `*_scrp.txt`; MinIO bucket-notification webhook |

`SourceCreateRequest` accepts `source_type` `minio` | `minio_manual` | `local_filesystem`, a legacy `connector_type`, `config`, and an initial `connectors[]`. Only the three catalogue ids are accepted (`422 INVALID_CONNECTOR`). Errors: `409 SOURCE_EXISTS`, `404` for an unknown source, `422` for a bad body.

## 3. Ingestion — directories, files, uploads
`/api/directories` (`directories.py`) backs the legacy workspace and `DirectoryPage`.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/api/directories` | 200 | `[{name,id,created_at}]`; no file counts |
| `GET` | `/api/directories/{name}/files` | 200 | Array of file dicts with `status`, hashes, duplicate pointers |

`/api/files` (`files.py`):

| Method | Path | Status | Notes |
|---|---|---|---|
| `GET` | `/api/files/{id}`, `/{id}/view` | 200 | Metadata; inline `FileResponse`; `404 FILE_NOT_FOUND` / `FILE_NOT_AVAILABLE` / `FILE_MISSING` |
| `PATCH` | `/api/files/{id}` | 202 | `{"new_name": str}` → `{job_id, status:"processing"}` |
| `DELETE` | `/api/files/{id}` | 202 | Queues delete → `{job_id, status}` |
| `POST` | `/api/files/{id}/append/init` | 201 | Chunked append → `{upload_id, file_id}`; `409 FILE_NOT_SYNCED` |
| `POST` | `/api/files/{id}/append/{upload_id}/complete` | 202 | Stitch, verify, enqueue |

`/api/uploads` (`uploads.py`) is the legacy chunked-upload path with no frontend caller.

| Method | Path | Status | Shape |
|---|---|---|---|
| `POST` | `/api/uploads/init` | 201 | `{directory_name,file_name,total_chunks,total_size,mime_type,client_content_hash}` → `{upload_id,...}` |
| `PUT` | `/api/uploads/{upload_id}/chunks/{n}` | 204 | Multipart `chunk`; `422 EMPTY_CHUNK` |
| `POST` | `/api/uploads/{upload_id}/complete` | 202 | Stitch, magic-byte check, SHA-256 verify, duplicate detection, enqueue |

## 4. Ingestion — `/api/ingestion-profiles`
Purpose: reusable destination, chunking and model bundles. Caller: `IngestionProfilesPage.tsx`.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/api/ingestion-profiles` | 200 | Array with `product_count` and sorted `destinations[]` |
| `GET` | `/api/ingestion-profiles/chunk-strategies` | 200 | Strategy catalogue with `params[]` |
| `POST` | `/api/ingestion-profiles` | 201 | `IngestionProfileCreateRequest` |
| `GET` | `/api/ingestion-profiles/{id}` | 200 | One profile; `404` |
| `PATCH` | `/api/ingestion-profiles/{id}` | 200 | Partial update; `destinations` replaces the set |
| `DELETE` | `/api/ingestion-profiles/{id}` | 200 | `409` when a product references it |

`IngestionProfileCreateRequest`: `name` 1–128, `description`, `enabled`, `chunk_size` 100–8000, `chunk_overlap` 0–2000, `chunk_strategy` (ten accepted names, eight offered), `chunk_config` object, `modality_mode` `text` | `text_images`, `text_embedding_model`, `image_embedding_model`, `destinations[]`.

Errors: `422 CHUNK_OVERLAP_TOO_LARGE`, `422 CHUNK_CONFIG_INVALID`, `422 IMAGE_EMBEDDING_MODEL_REQUIRED`, `400` duplicate name, `409 PROFILE_IN_USE`, `404`.

## 5. Ingestion — `/api/knowledge-products`
Purpose: link source buckets to destinations and own the sync ledger. Callers: `KnowledgeStorePage.tsx`, `KnowledgeProductPage.tsx`.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/api/knowledge-products` | 200 | Products with sources, destinations, pipelines and counters |
| `POST` | `/api/knowledge-products` | 201 | `KnowledgeProductCreateRequest` |
| `GET`/`PATCH`/`DELETE` | `/api/knowledge-products/{id}` | 200 | Detail / update / purge+delete |
| `GET` | `/api/knowledge-products/{id}/files?status=&limit=&offset=` | 200 | Ledger rows |
| `GET` | `/api/knowledge-products/{id}/events` | 200 | SSE `text/event-stream` |
| `POST` | `/api/knowledge-products/{id}/apply-profile` | 200 | `{status,profile_id,profile_name,added,updated,removed,purged_files}` |
| `PATCH` | `/api/knowledge-products/{id}/destinations/{destination_id}` | 200 | `{"enabled": bool}` |
| `POST` | `/api/knowledge-products/{id}/pause-all`, `/resume-all` | 200 | Disable or re-enable every destination |
| `POST` | `/api/knowledge-products/{id}/test-connection` | 200 | `{destination_type,config}` |
| `GET` | `/api/knowledge-products/{id}/inspect/{destination_type}` | 200 | Live store read-back |
| `GET` | `/api/knowledge-products/destinations/options` | 200 | Four destination schemas |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=` | 200 | `embedding|rerank|chat|vision|sparse|all` proxy model list |

`KnowledgeProductCreateRequest`: `name`, `description`, `enabled`, `monitor_mode` `live|scheduled`, `sync_interval_seconds` ≥ 5, `sync_interval_minutes` ≥ 1, `source_ids[]`, `destinations[]`, `ingestion_profile_id`. Errors: `400` duplicate name, `422 INTERVAL_REQUIRED`, `422 PROFILE_REQUIRED` on Apply Profile, `404`.

## 6. Ingestion — `/api/pipelines`
Purpose: pipeline records; an assistant-capable record carries a slug. Caller: `PipelinesPage.tsx` and the retrieval resolver (`by-slug`).

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/api/pipelines` | 200 | Array with `is_assistant`, `slug`, `rag_strategy`, stores, settings |
| `POST` | `/api/pipelines` | 201 | `PipelineCreateRequest` |
| `GET`/`PATCH`/`DELETE` | `/api/pipelines/{id}` | 200 / 200 / 204 | Detail, update, delete |
| `GET` | `/api/pipelines/by-slug/{slug}` | 200 | Assistant resolution payload; `404` |
| `GET` | `/api/pipelines/options`, `/catalog`, `/by-description` | 200 | Select options, strategy catalogue, description lookup |
| `GET` | `/api/pipelines/runs`, `/runs/{id}`, `/{id}/stats` | 200 | Legacy run history and per-pipeline counters |
| `POST`/`GET` | `/{id}/run`, `/{id}/runs`, `/{id}/sync`, `/{id}/sync-status` | 202/200/202/200 | Start, list, trigger, report sync |
| `POST` | `/api/pipelines/query` | 200 | `RAGQueryRequest` → `RAGChunkItem[]`; `500` on vector failure |

`PipelineCreateRequest` fields relevant to assistants: `name` (1–128), `description` (8–512), `rag_strategy`, `embedding_model`, `knowledge_product_id`, `slug`, `chat_model`, `prompt_template_id`, `guardrails_config_id`, `retrieve_limit` 1–256, `rerank_enabled`, `rerank_top_k` 1–256, `rerank_model`, `model_settings` (`temperature`, `top_p`, `top_k`, `max_tokens`), `strategy_config` (JSONB per-strategy settings for adaptive / self-reflective modes). The live embedding and reranker models each accept at most 256 inputs/documents per request; `rerank_top_k` cannot exceed `retrieve_limit` while reranking is enabled. A slug is derived from the name when omitted and made unique. Assistant strategies are `vector`, `lexical`, `hybrid`, `self_rag`, `corrective`, `adaptive`, `image_vision` and `structured`; `structured` requires `relational_pgvector`, `image_vision` requires `vector_qdrant`, and reasoning/adaptive patterns require Qdrant or OpenSearch.

## 7. Retrieval — health, search and the legacy pipeline surface
| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/health` | 200 | `{"status":"ok"}` |
| `GET` | `/search?query_text=&limit=&mode=&source_type=&source_id=` | 200 | `SearchResultResponse[]`; `500` on store failure |
| `POST` | `/scrapes/query` | 200 | `RAGQueryRequest` → `RAGChunkItem[]`; `500` |
| `POST` | `/retrieve` | 200 (deprecated) | `RetrieveRequest` → `RAGChunkItem[]`; `422` empty text, `500` |
| `POST` | `/rerank` | 200 | `PipelineRequest` → `{retrieved_chunks,reranked_chunks,latency_ms}` |
| `POST` | `/generate` | 200 | `PipelineRequest` → `{answer,sources[],latency_ms}` |

`SearchMode` is `hybrid` | `dense` | `sparse`. `PipelineRequest` carries `query`, `retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`, `top_k`, store names and model settings. These routes read the legacy `scrape_embeddings` collection, never `kp_*` collections; no frontend page calls them.

## 8. Retrieval — `/chat` and session management
| Method | Path | Status | Shape |
|---|---|---|---|
| `POST` | `/chat` | 200 | `ChatRequest` → `ChatResponse` |
| `POST` | `/chat/stream` | 200 | SSE frames (see §11) |
| `GET` | `/chat/messages/{id}/metrics` | 200 | `MetricsResponse`; `404` |
| `GET` | `/chat/stats?limit=` | 200 | `ChatStatsResponse`; limit 1–100, default 20 (`422` outside) |
| `GET` | `/chat/sessions?limit=` | 200 | `ChatSessionsResponse` |
| `GET` | `/chat/sessions/{id}/messages` | 200 | `ChatSessionMessagesResponse`; `404` |
| `POST` | `/chat/sessions/{id}/close` | 200 | Exports one `rag.session` trace, clears Redis; `404` |
| `DELETE` | `/chat/sessions/{id}` | 204 | Soft delete; `404` |
| `DELETE` | `/chat/messages/{id}` | 200 | `DeleteMessageResponse`; `404` |

`ChatRequest` extends `PipelineRequest` with `session_id` (UUID), `guardrails_config_id`, `prompt_template_id`, `session_memory_prefix`, `session_memory_ttl_s`, `pipeline_id`. `ChatResponse`: `message_id`, `session_id`, `answer`, `sources[]` (`source_locator`, `chunk_index`, `rerank_score`), `trace_id`, `metrics_status`, `effective_query`. A blocked turn is still `200`, with `GUARD_BLOCK_COPY` as the answer and `metrics_status: "skipped"`.

## 9. Retrieval — assistants
Purpose: expose one Knowledge Product pipeline as a callable assistant. Caller: `ChatPage.tsx`, external SDKs, Guard Evaluation pipeline mode.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/api/assistants/{slug}` | 200 | Resolved config: `slug`, `name`, `description`, `chat_model`, `strategy`, `retrieval{}`, `strategies_available[]`, `knowledge_product{}`, `stores{}`, `prompt_template_id`, `guardrails_config_id`, `session_memory{}`, `endpoints{}` |
| `POST` | `/api/assistants/{slug}/chat` | 200 | `AssistantChatRequest` → `ChatResponse` |
| `POST` | `/api/assistants/{slug}/chat/stream` | 200 | SSE |
| `GET` | `/api/assistants/{slug}/sessions/{session_id}` | 200 | `{session_id,exists,turns,ttl_seconds,history[]}` |
| `DELETE`/`POST` | `/api/assistants/{slug}/sessions/{session_id}`, `.../close` | 204/200 | Idempotent clear; export trace then clear |
| `POST` | `/v1/assistants/{slug}/chat/completions` | 200 | OpenAI shape, body `OpenAIChatRequest` |

`AssistantChatRequest` overrides: `query` (required), `session_id`, `guardrails_config_id`, `prompt_template_id`, `model_settings`, `retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`, `top_k`. Counts are 1–256; while reranking is enabled, `top_k` cannot exceed `retrieve_limit` (`422 INVALID_RETRIEVAL_COUNTS`). Errors: `404 ASSISTANT_NOT_FOUND`, `422 NOT_AN_ASSISTANT`, `422 RAG_STRATEGY_UNAVAILABLE`, `422 INVALID_SESSION_ID`, `422 INVALID_RETRIEVAL_COUNTS`, `422/503 SESSION_MEMORY_UNAVAILABLE`, `503 INGESTION_SERVICE_UNAVAILABLE`, `404 PROMPT_TEMPLATE_NOT_FOUND`, `401`.

## 10. Retrieval — prompts and templates
Prefix `/api/prompt-libraries` (`prompt_libraries.py`). Caller: `PromptsPage.tsx`, Chat template picker and Pipelines via `GET /prompt-templates`.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET`/`POST` | `/api/prompt-libraries` | 200 / 201 | list `PromptLibrary[]` / `{knowledge_product_id, import_template_ids[]}` → `PromptLibraryDetail`; `409 PROMPT_LIBRARY_EXISTS` |
| `GET` | `/api/prompt-libraries/archived` | 200 | Archived library details |
| `GET` | `/api/prompt-libraries/archived/{library_id}/versions/{version_id}` | 200 | Archived version snapshot from Git |
| `GET` | `/api/prompt-libraries/{id}` | 200 | `PromptLibraryDetail {library, versions, head_version_id}` |
| `GET` | `/api/prompt-libraries/{id}/versions/{version_id}` | 200 | `{version, templates[]}` from Git |
| `DELETE` | `/api/prompt-libraries/{id}` | 204 | Permanent delete; `409` unless archived |
| `POST` | `/api/prompt-libraries/{id}/versions` | 201 | `{base_version_id, message}` → new inactive version copied from base |
| `POST` | `/api/prompt-libraries/{id}/versions/{version_id}/activate` | 200 | moves active pointer and materializes that version's snapshot |
| `GET` | `/api/prompt-libraries/{id}/versions/{version_id}/diff?against=` | 200 | changed templates with unified diff |
| `POST`/`PUT`/`DELETE` | `/api/prompt-libraries/{id}/versions/{version_id}/templates[/{template_id}]` | 201/200/200 | edit one template under the selected version; requires `message`, `expected_head` (version commit); `409 HEAD_MOVED`/`PROMPT_TEMPLATE_NAME_TAKEN` |
| `GET` | `/prompt-templates?knowledge_product_id=`, `/prompt-templates/{id}` | 200 | active-version templates for the Knowledge Product (or legacy globals when no library) |
| `GET` | `/prompt-templates` | 200 | all active materialized templates for labels |
| `POST`/`PUT`/`DELETE` | `/prompt-templates...` | 410 | `PROMPT_TEMPLATE_USE_LIBRARIES`; use prompt libraries |
| `GET`/`PUT` | `/prompts` | 200 | Legacy packaged catalog; no page caller |
| `POST`/`GET`/`PUT` | `/prompts/reset`, `/prompts/{id}`, `/prompts/{id}/reset` | 200 | Reset all, read one, reset one; no page caller |

Each Knowledge Product has one bare Git repo (`PROMPT_GIT_ROOT`, default `backend/data/prompt-repos`). Each version has its own Git branch `version-v<N>` and tag `v<N>`; adding/editing/deleting templates appends commits to the selected version and moves its tag. Activating a version materializes that snapshot into `prompt_templates`; Pipeline Create/Edit calls `/prompt-templates?knowledge_product_id=...` so only the active version's templates appear. The assistant rejects a template scoped to another Knowledge Product (`422 PROMPT_TEMPLATE_KP_MISMATCH`); legacy global templates remain usable. Chat traces record prompt template/version/commit. The `/prompts` routes write override files nothing reads; the live surface is `/api/prompt-libraries` plus read-only `/prompt-templates`.

Guard libraries use the same Git store and versioning model (`guard_libraries`, `guard_library_versions`, migration 020). Prefix `/api/guard-libraries` (`guard_libraries.py`); caller: `GuardrailsConfigPage.tsx` and Pipelines via `GET /guardrails/configs?knowledge_product_id=...`.

| Method | Path | Status | Shape |
|---|---|---|---|
| `GET`/`POST` | `/api/guard-libraries` | 200 / 201 | list `GuardLibrary[]` / `{knowledge_product_id, import_config_ids[]}` → `GuardLibraryDetail`; `409 GUARD_LIBRARY_EXISTS` |
| `GET` | `/api/guard-libraries/archived` | 200 | Archived library details |
| `GET` | `/api/guard-libraries/archived/{library_id}/versions/{version_id}` | 200 | Archived version snapshot from Git |
| `GET` | `/api/guard-libraries/{id}` | 200 | `GuardLibraryDetail {library, versions, head_version_id}` |
| `GET` | `/api/guard-libraries/{id}/versions/{version_id}` | 200 | `{version, configs[]}` from the Git snapshot |
| `DELETE` | `/api/guard-libraries/{id}` | 204 | Permanent delete; `409` unless archived |
| `POST` | `/api/guard-libraries/{id}/versions` | 201 | `{base_version_id?, message}` → new inactive version copied from base |
| `POST` | `/api/guard-libraries/{id}/versions/{version_id}/activate` | 200 | moves active pointer and materializes configs into `guardrails_configs` |
| `GET` | `/api/guard-libraries/{id}/versions/{version_id}/diff?against=` | 200 | changed configs with unified diff |
| `POST`/`PUT`/`DELETE` | `/api/guard-libraries/{id}/versions/{version_id}/configs[/{config_id}]` | 201/200/200 | edit one config under the selected version; requires `message`, `expected_head`; `409 HEAD_MOVED` / `GUARD_CONFIG_NAME_TAKEN` / `NO_CHANGES` |

`GET /guardrails/configs?knowledge_product_id=...` returns only that Knowledge Product's active guard-library version configs (empty when no version is active); a Knowledge Product with no library falls back to global legacy configs (`knowledge_product_id IS NULL`).

## 11. Retrieval — evaluation
Prefix `/evaluate` (`evaluate.py`). Caller: `GoldenEvaluationsPage.tsx`, `EvalRunDetailPage.tsx`, Chat metrics panel.

| Method | Path | Status | Shape |
|---|---|---|---|
| `POST` | `/evaluate/datasets` | 200 | `GoldenDatasetPayload` `?replace=` → `CreateDatasetResponse` |
| `POST` | `/evaluate/datasets/upload` | 200 | Multipart `.csv/.json/.jsonl`; `422` invalid or empty |
| `POST` | `/evaluate/datasets/huggingface` | 200 | Import by dataset id |
| `GET` | `/evaluate/datasets?limit=` | 200 | `DatasetListResponse`; limit 1–100 (`422` outside) |
| `GET`/`DELETE` | `/evaluate/datasets/{id}` | 200 / 204 | summary / delete |
| `GET` | `/evaluate/datasets/{id}/coverage` | 200 | `DatasetCoverageResponse`: `dataset_id`, `items_total`, row counts for ground truth/sources/reference contexts/turns, `predicted` full/partial/none per family, `warnings`; `404` unknown dataset |
| `GET` | `/evaluate/datasets/{id}/runs` | 200 | Runs of one dataset |
| `GET` | `/evaluate/pipelines/{pipeline_slug}/runs` | 200 | Runs filtered to one pipeline slug |
| `GET` | `/evaluate/runs/{id}` | 200 | `EvalRunResponse` with `progress`, `aggregate_metrics`, `diagnosis` |
| `GET` | `/evaluate/runs/{id}/items` | 200 | Per-row metrics, chunks, `triad`, `diagnosis` |
| `GET` | `/evaluate/runs/{id}/compare?against={run_id}` | 200 | Paired row comparison with per-metric paired deltas/bootstrap/p-value |
| `GET` | `/evaluate/leaderboard` | 200 | Ranked runs by pipeline, Knowledge Product, dataset kind and selected metrics |
| `GET` | `/evaluate/leaderboard/compare` | 200 | Paired leaderboard comparison for a baseline and candidate run |
| `GET` | `/evaluate/stats`, `/evaluate/pipeline-defaults` | 200 | Recent run aggregates; deployment retrieval defaults |
| `POST` | `/evaluate/runs` | 200 | `{dataset_id, config}` → `{run_id,status:"queued"}` |

`POST /evaluate/runs` accepts every assistant strategy, including `image_vision` and `structured`; `404` for an unknown dataset. Before storing the run it resolves the judge and reranker through LiteLLM `GET /v1/model/info` (fallback + replaced alias stored in `config`), resolves pipeline embedding models and session memory when `pipeline_slug` is given, and pins `ragas_enabled`. `config.paired_dataset_id` names a same-kind Core profile dataset sampled and scored with the strategy-profile dataset in one run; each item records `benchmark_scope` (`core`/`strategy`), and `config.dataset_scopes` maps the dataset ids to those labels. The page sends the clamped per-profile count as `sample_size`; the worker samples `min(dataset_count, sample_size)` from each dataset. `row_concurrency` is 1–16 and defaults to `settings.eval_row_concurrency` (4). A duplicate dataset import with `replace=false` is `409`.

`POST /evaluate/runs` also accepts `evaluation_tier` (`fast|standard|deep`), `deep_judge_metrics`, `strategy_config`, optional `model_settings` and an optional `prompt_template_id`; it resolves the pipeline's active prompt template and pins template id/name/version/commit, `system_prompt`, and the pipeline's `model_settings` on the config. For `image_vision`, it resolves the Knowledge Product's `image_embedding_model` (falling back to `text_embedding_model`), matching the live assistant. `fast` records LLM judge metrics skipped with `tier_fast`; `deep` enables context-entity recall and deep diagnostics. `image_vision` skips LLM/non-LLM context metrics plus `context_relevance`/`response_groundedness` with `image_evidence_not_in_text_context`. Missing strategy extension metadata is recorded as explicit skips (`no_expected_route`, `no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables`, `no_expected_columns`), never zeroed. Structured RAG result chunks match paged sources by name.

## 12. Retrieval — dataset fabric and validators
| Group | Paths | Status | Key errors |
|---|---|---|---|
| Dataset profiles (`/api/dataset-profiles`) | `GET`/`POST` `""`; `PATCH`/`DELETE` `/{id}`; `POST` `/{id}/datasets`; `GET`/`PATCH` `/{id}/datasets/{dataset_id}`; `PATCH` `/{id}/datasets/{dataset_id}/items/{item_id}`; `DELETE /{id}/datasets/{dataset_id}` | 200/201/204 | `409 PROFILE_EXISTS`, `404`, `422 INVALID_KIND`, `422 UNSUPPORTED_FORMAT`, `422 EMPTY_FILE`, `422 INVALID_DATASET`, `422 KIND_MISMATCH`, `503 STORAGE_UNAVAILABLE`; preview, row-edit and delete accept either a legacy Fabric profile id (`golden_datasets.profile_id` match) or a synthetic/manual profile id whose version owns `golden_datasets.version_id`; version-scoped delete refreshes the owning version's `row_count_single`/`row_count_multi` |
| Dataset validator (`/api/dataset-validator`) | `PUT /profiles/{id}/pipeline`; `GET /profiles/{id}/conversations`; `GET /profiles/{id}/conversations/{session_id}?kind={kind}`; `POST /profiles/{id}/rows` | 200 | `409 PROFILE_NOT_LINKED` (strategy without a link), `409 NO_ACTIVE_VERSION`, `422 NOTHING_TO_ADD`, `422` missing `kind` on conversation detail, `404`; Core profiles resolve all pipelines of their Knowledge Product via ingestion `GET /api/pipelines` (`503 INGESTION_SERVICE_UNAVAILABLE` / `502 INGESTION_SERVICE_ERROR` on failure), strategy profiles only their linked pipeline; detail `added` is scoped to the active-version dataset of the requested kind |
| Uploaded datasets (`/api/uploaded-datasets`) | `GET/POST /profiles` (`?archived=true` lists archived); `GET/DELETE /profiles/{id}`; `DELETE /profiles/{id}/permanent` (archived only); `POST /profiles/{id}/versions`; `POST /versions/{id}/activate`; `DELETE /versions/{id}`; `POST /versions/{id}/datasets`; `DELETE /versions/{id}/datasets/{kind}`; `GET /versions/{id}/items` | 200/201/204 | `409 VERSION_NO_TAKEN`, `422 INVALID_KIND`, `UNSUPPORTED_FORMAT`, `EMPTY_FILE`, `INVALID_DATASET`, `KIND_MISMATCH`, `503 STORAGE_UNAVAILABLE` |
| Synthetic datasets (`/api/synthetic-datasets`) | `GET/POST /profiles` (`?archived=true` lists archived); `GET/PATCH/DELETE /profiles/{id}`; `DELETE /profiles/{id}/permanent` (archived only); `POST /profiles/{id}/versions`; `GET/DELETE /versions/{id}`; `POST /versions/{id}/activate`; `POST /versions/{id}/datasets`; `PATCH /versions/{id}/datasets/{kind}`; `POST /versions/{id}/datasets/{kind}/regenerate`; `DELETE /versions/{id}/datasets/{kind}`; `GET /versions/{id}/items` | 200/201/204 | `422 MODEL_NOT_CONFIGURED`, `422 INVALID_KIND`, `422 NO_STRUCTURED_FILES` for structured profiles without a structured source, `503 INGESTION_SERVICE_UNAVAILABLE`, `404` |

`AppendRowsRequest` is `{kind, rows[1..50]}` with `FeedbackRow` fields `session_id`, `graded_turn`, `ground_truth_answer`, `expected_sources[]`, `question_type`, `expected_behavior`. The validator enriches each appended row with `reference_contexts` and page-aware sources from the graded turn's trace; metadata also records `source_pipeline_slug` when available. The first valid append for a kind creates that kind's dataset, including when the active version currently has one kind or none; both kind tabs stay selectable in the UI. A Core profile's conversation list/detail and append search every pipeline of the Knowledge Product; a strategy profile searches only its linked pipeline. `VersionCreate` carries `kinds[]`, `single`, `multi`, `model`; `KindConfig` is the synthesis settings object. Synthetic regeneration (`POST .../datasets/{kind}/regenerate`) is copy-on-write: a new dataset row gets the version link and the previous dataset is released (`version_id = NULL`). Version items expose canonical `reference_contexts`; the row editor accepts optional strategy metadata (`expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`, `expected_columns`) on profile row updates. Structured profiles require a structured source file (`NO_STRUCTURED_FILES`); dynamic per-context scaling raises the effective per-context request when contexts are fewer than the row target; the previous dataset is released with its rows and evaluation runs intact. Callers: `DatasetValidatorPage.tsx`, `UploadedDatasetsPage.tsx`, `SyntheticDatasetPage.tsx`.

## 13. Retrieval — guardrails
| Method | Path | Status | Shape |
|---|---|---|---|
| `GET` | `/guardrails/guards` | 200 | Proxied catalog; `503` when unreachable and uncached |
| `GET` | `/guardrails/on-fail-options` | 200 | `noop`, `exception`, `fix` |
| `POST` | `/guardrails/configs` | 201 | `{name,description,guards[],mode,settings{}}` |
| `GET` | `/guardrails/configs?active_only=&knowledge_product_id=` | 200 | `{count,items[]}`; with `knowledge_product_id`, filters to the active guard-library version (or legacy globals when no library) |
| `GET`/`POST` | `/api/guardrails-datasets/profiles`; `GET`/`DELETE /profiles/{id}` | 200/201/204 | guardrails dataset profiles (name unique); detail returns versions; delete requires no versions |
| `POST` | `/api/guardrails-datasets/profiles/{id}/versions` | 201 | create the next numbered version |
| `POST`/`DELETE` | `/api/guardrails-datasets/versions/{id}/activate`; `/versions/{id}/dataset`; `/versions/{id}/items` | 200/201/204 | activate or delete a version, upload/replace its one JSON guardrails dataset, page its rows |
| `GET`/`PUT`/`DELETE` | `/guardrails/configs/{id}` | 200/200/204 | `404`, `422` bad mode/guard |
| `GET` | `/guardrails/traces`, `/stats` | 200 | `{total,limit,offset,items[]}`; aggregate counters and `per_guard` |

`ConfigResponse` fields: `id`, `name`, `description`, `guards[]`, `settings{}`, `mode`, `is_active`, timestamps. `TraceResponse` adds `config_name`, `chat_message_id`, `query`, `response`, `blocked`, `blocked_by_guard`, `blocked_on`, `guard_results{}`. There is no `GET /guardrails/traces/{id}`.

Guard evaluation (`/guardrails-evaluate`):

| Method | Path | Status | Shape |
|---|---|---|---|
| `POST` | `/datasets/upload`, `/datasets` | 200 | Multipart JSON or JSON body, `?replace=` |
| `POST` | `/datasets/seed` | 200 | `{path?,replace}`; `404` when the bundled file is missing |
| `GET` | `/datasets?limit=&versioned_only=` | 200 | Datasets with item counts; Guard Evaluation sends `versioned_only=true` |
| `DELETE` | `/datasets/{id}` | 204 | Cascades to runs |
| `POST` | `/runs` | 200 | `{dataset_id,guardrails_config_id,mode,pipeline_slug,sample_size?}` → `{run_id,status}`; `sample_size` defaults to the page's 5-row choice and is stored in `config_snapshot` |
| `GET` | `/runs/{id}` | 200 | `GuardrailsEvalRunResponse` |
| `GET` | `/datasets/{id}/runs` | 200 | Run list |
| `GET` | `/runs/{id}/items` | 200 | Per-item verdicts |

`mode` is `service` | `pipeline`; pipeline mode without `pipeline_slug` is `422 "pipeline_slug is required for pipeline mode"`. The page sends `both` as two sequential runs (`service`, then `pipeline`). Guard Evaluation lists versioned guardrails datasets and loads active Guard Config configs for the selected pipeline's Knowledge Product (falling back to legacy globals when no library exists). A config's judge dropdown is persisted as each model-taking guard's `settings[guard].model`; there is no config-level column. Callers: `GuardrailsDatasetPage.tsx`, `GuardrailsConfigPage.tsx`, `GuardrailsTracesPage.tsx`, `GuardrailsEvaluationPage.tsx`.

Archived records (`/archived/:section`) use archived list/detail/delete routes on prompt/guard libraries and `?archived=true` plus `DELETE .../permanent` on synthetic/manual dataset profiles; Knowledge Product deletion calls `POST /api/internal/knowledge-products/{kp}/archive` to stamp `archived_at` on linked prompt libraries, guard libraries and dataset profiles and clear materialized active rows.

## 14. Retrieval — OTLP and the knowledge-product proxy
| Method | Path | Status | Shape |
|---|---|---|---|
| `POST` | `/otlp/v1/traces` | 200 | OTLP/JSON from the collector; `{"partialSuccess":{}}` |
| `GET`/`POST` | `/api/knowledge-products` | 200/201 | Proxy to ingestion (`knowledge.py`); unused by the frontend |
| `GET`/`PATCH`/`DELETE` | `/api/knowledge-products/{id}` | 200 | Proxy |
| `POST` | `/api/knowledge-products/{id}/test-connection` | 200 | Proxy |

`/otlp/v1/traces` requires `Content-Type: application/json` (`415`), accepts gzip, caps the body at 5 MiB (`413`), rejects non-JSON (`400`) and answers `503` when the turn store refuses the write so the collector retries.

## 15. SSE frame contract
Both `/chat/stream` and `/api/assistants/{slug}/chat/stream` send `data: <json>` lines with `Cache-Control: no-cache` and `X-Accel-Buffering: no`.

| `type` | Payload |
|---|---|
| `status` | `message` |
| `token` | `content` |
| `done` | `metadata{answer,sources,retrieved_chunks,reranked_chunks,pre_grade_chunks,latency_ms,route,effective_query,grader_scored,grounding_verdict,revised}`; chunk metadata has `image_base64`/`image` stripped before emission |
| `session` | `session_id`, `message_id`, `route`, `metrics_status` |
| `blocked` | `content`, `blocked_by_guard`, `blocked_on`, `blocked_title`, ids, `route`, `metrics_status` |
| `error` | `content` |

The OpenAI route translates these frames into `chat.completion.chunk` objects and terminates with `data: [DONE]`.

## Recreate checklist
- [ ] Mount ingestion routers at `/api/sources`, `/api/directories`, `/api/files`, `/api/uploads`, `/api/ingestion-profiles`, `/api/knowledge-products`, `/api/pipelines`; add `GET /health`.
- [ ] Mount retrieval routers at `/health`, `/search`, `/scrapes/query`, `/retrieve`, `/rerank`, `/generate`, `/chat*`, `/api/assistants/*`, `/v1/assistants/*/chat/completions`, `/evaluate/*`, `/api/dataset-profiles`, `/api/dataset-validator`, `/api/uploaded-datasets`, `/api/synthetic-datasets`, `/api/prompt-libraries`, `/prompt-templates`, `/prompts`, `/api/guard-libraries`, `/api/guardrails-datasets`, `/guardrails/*`, `/guardrails-evaluate/*`, `/api/internal/knowledge-products/*/archive`, `/otlp/v1/traces`.
- [ ] Serve `GET /evaluate/datasets/{id}/coverage` from `eval_core.coverage.preview_coverage`; return the row counts, predicted per-family status and warnings without blocking a run.
- [ ] Apply `verify_request` app-wide in both services and the scraper API: Keycloak bearer tokens with realm/audience role checks, `X-API-Key` for workers/internal calls, and `/otlp/v1/traces` plus the four probe/docs paths public. Keep `API_KEY` empty a no-op only when `KEYCLOAK_ENABLED=false`.
- [ ] Emit ingestion errors as `{"error":{code,message,details}}` and coded retrieval errors as `{"detail":{code,message}}`.
- [ ] Keep `/api/pipelines/by-slug/{slug}` returning `is_assistant`, stores and `knowledge_product` for the retrieval resolver.
- [ ] Keep the SSE frame types and the OpenAI translation; a blocked turn is a 200 with `route: "blocked"`.
- [ ] Keep `image_vision` accepted by `/evaluate/runs` (LLM/non-LLM context metrics plus `context_relevance`/`response_groundedness` skipped with `image_evidence_not_in_text_context`) and `mode=pipeline` refused without a slug.
- [ ] Do not add a single-trace GET under `/guardrails`; the list route is the only trace reader.
