# 06 — Pipelines and Assistant Endpoints

**Sidebar label:** Pipelines · **Route:** `/pipelines` · **Component:** `frontend/src/pages/PipelinesPage.tsx`

## 1. Purpose and route

The page creates and inspects **pipeline records**. The page keeps the name Pipelines; the record is
a pipeline. The record is an **assistant** when its `rag_strategy` is `vector`, `lexical`, `hybrid`,
`self_rag`, `corrective`, `adaptive`, `image_vision` or `structured`. An assistant is exposed as a
callable chat endpoint by the retrieval service.

An assistant holds five parts:

| Part | Required | What it does |
|---|---|---|
| One Knowledge Product | yes | The assistant reads the stores of that product |
| One RAG strategy | yes | Picks the store to search, or grades what the search found |
| One chat model | yes | The model writes the answer |
| One prompt template | no | Becomes the system message, and the scope NeMo Guardrails enforces |
| One guardrails config | no | Checks the question, the retrieved passages and the answer |

An assistant owns no document and no collection. It reads the Knowledge Product's stores, so the
form has no source picker, folder picker, chunking control or scraper control.

The page writes through the ingestion manager (`API_URL`, port `8007`); the endpoints it hands out
belong to the retrieval manager (`RAG_API_URL`, port `8001`).

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| Pipelines                                        [Refresh] [Create Pipeline]      |
+----------------------------------------------------------------------------------+
| Three stat cards: Total Pipelines | With Guardrails | With Prompt Templates        |
+----------------------------------------------------------------------------------+
| Card grid (newest first)                                                          |
|   name                                    [strategy chip]                         |
|   description                                                                     |
|   Knowledge Product: <name>        Chat model: <model>                            |
|   [prompt template | No prompt] [guardrails | No guardrails] [Memory]              |
|   Endpoint  http://127.0.0.1:8001/v1/assistants/<slug>                            |
|   [View] [Delete]                                                                 |
+----------------------------------------------------------------------------------+
```

Actions: **Create Pipeline** (primary) and **Refresh** (secondary). Creating, viewing and editing
open a dialog; the saved records render as a card grid. The **Knowledge Product** select offers only
products with at least one enabled retrieval destination. The whole card is a keyboard-operable
button; `View` and `Delete` stop propagation.

The create/edit dialog uses the shared `Modal` shell (`role="dialog"`, `aria-modal`, Escape closes,
click outside closes, body scroll locked, focus on open). The create dialog focuses the name field;
the view dialog shows the endpoint block, session memory, configuration and the stores read.

Stat cards: `Total Pipelines`, `With Guardrails` (count of records with a `guardrails_config_id`),
`With Prompt Templates` (count with a `prompt_template_id`).

Fields (`PipelineFields` serves create and edit):

| Field | Required | What it selects |
|---|---|---|
| `Internal name` | yes, 2+ chars | Record name; the API derives the `slug` |
| `Description` | yes, 8+ chars | Stored summary; the form hint reads "Shown as the assistant's name in chat" |
| `Knowledge Product` | yes | The product whose stores the assistant reads |
| `RAG Strategy` | yes | One retrieval mode or generation pattern the product can serve |
| `Prompt Template` | no | `None (default RAG prompt)`, or one saved template |
| `Guardrails Config` | no | `None`, or one config from the Knowledge Product's active guard-library version (inactive reads `{name} (inactive)`) |
| `Chat Model` | yes | Generator model from `getLiteLLMModels("chat")` against `8007` |
| Retrieval count | yes | 1–50, `retrieve_limit` |
| Rerank the retrieved chunks | — | `rerank_enabled` |
| Reranker model | — | Only while reranking is on; `Service default` or a proxy reranker |
| Rerank count | — | Only while reranking is on; 1–50, `rerank_top_k` |
| Model settings | — | `temperature`, `top_p`, `max_tokens` (not `top_k`) |
| Strategy configuration | — | Strategy-specific fields: `relevance_threshold` for self-reflective/corrective, `self_rag_max_revisions` for self-reflective, Adaptive RAG router model, max retrieval rounds and direct-answer toggle; Structured RAG needs no extra fields beyond the chat model |

The strategy select is rebuilt from the selected product's destinations. Options are grouped under
`Retrieval — chooses where to search` and `Reasoning — grades what it found`; the chosen strategy's
description shows below the select. With no product chosen the list is empty and the placeholder
reads `Choose a Knowledge Product first`. With the `image_vision` strategy the chat model field is
labelled `Multimodal chat model` and lists `model_kind=vision`. Both selectors are populated from
LiteLLM's `GET /v1/model/info` modes: `chat` and `completion` entries fill the chat selector, and
`vision` entries fill the multimodal selector. Opening the create or edit dialog requests
`refresh=true`, so models added in LiteLLM appear without reloading the page. The strategy
configuration section changes with the selected strategy and saves its values as
`strategy_config` on the pipeline.

## 3. API endpoints used

| Method | Path | Service / port | Client function |
|---|---|---|---|
| `GET` | `/api/pipelines` | `8007` | `listPipelines()` |
| `POST` | `/api/pipelines` | `8007` | `createPipeline(body)` |
| `PATCH` | `/api/pipelines/{id}` | `8007` | `updatePipeline(id, body)` |
| `DELETE` | `/api/pipelines/{id}` | `8007` | `deletePipeline(id)` |
| `GET` | `/api/knowledge-products` | `8007` | `listKnowledgeProducts()` |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=chat\|rerank\|vision` (`&refresh=true` on dialog open) | `8007` | `getLiteLLMModels(kind, refresh)` |
| `GET` | `/prompt-templates` | `8001` | `listPromptTemplates()` |
| `GET` | `/guardrails/configs?knowledge_product_id=<id>` | `8001` | `listGuardrailsConfigs()`; returns only the active guard-library version's configs for the product (legacy global configs when no library exists) |

Seven lists load in parallel on mount; one failure shows in an `.alert-error` above the form and
does not blank the page. Opening create or edit refreshes the chat, rerank and vision lists from
LiteLLM, bypassing the ingestion API's `/v1/model/info` cache.

The endpoints the page displays are built by `assistantBaseUrl(slug)`, `assistantChatUrl(slug)` and
`assistantSessionUrl(slug, "{session_id}")` in `api.ts`.

## 4. Backend behaviour

**Slug.** Derived from the name: lower case, runs of non-alphanumeric characters become one hyphen,
trimmed to 64 characters, empty becomes `assistant`. A slug held by another pipeline gets a numeric
suffix.

**Resolution.** `routes/assistants.py::_resolve_assistant` calls
`GET {ingestion}/api/pipelines/by-slug/{slug}` (10 s timeout), rejects a non-assistant with
`422 NOT_AN_ASSISTANT`, reads the enabled destinations and their store names
(`libs/rag-core/src/rag_core/assistant.py`), then checks that every store the strategy needs exists
(`resolve_strategy`; missing answers `422 RAG_STRATEGY_UNAVAILABLE`).

**Strategies.**

The pipeline API accepts `strategy_config` on create and patch; the ingestion migration adds the
`adaptive` enum value and the `pipelines.strategy_config` JSONB column.

| Strategy | Store read, or step added | Destination needed |
|---|---|---|
| `vector` | Qdrant dense vectors | `vector_qdrant` |
| `lexical` | OpenSearch BM25 | `lexical_opensearch` |
| `hybrid` | Both, fused by reciprocal rank fusion (k = 60) | both |
| `self_rag` | Grades passages, checks the answer is grounded, and rewrites up to `self_rag_max_revisions` times (default 1) | `vector_qdrant` or `lexical_opensearch` |
| `corrective` | Grades passages and answers only from the relevant ones, or abstains | `vector_qdrant` or `lexical_opensearch` |
| `adaptive` | Classifies query complexity and routes to direct answer, single-step retrieval, or iterative multi-step retrieval (up to `adaptive_max_retrieval_rounds`, default 2) | a text retrieval destination: `vector_qdrant` or `lexical_opensearch` |
| `image_vision` | Answers from the page images the fanout wrote | `vector_qdrant` |
| `structured` | Inspects the product schema, generates one read-only `SELECT`/`WITH`, executes it and answers from the returned rows | `relational_pgvector` |

`structured` performs schema inspection and sample-row discovery, asks the pipeline's chat model for one SQL query (16K token budget), rejects anything except a single read-only `SELECT`/`WITH`, executes it with a read-only connection, 8 s statement timeout and 100-row fetch cap, then generates the answer from the result rows. It does not read Qdrant/OpenSearch and does not rerank. It cites the source file(s) of the queried table(s). `cache_redisvl` serves no strategy; it caches answers. Store names come from the destination config
(`collection_name`, `index_name`, `schema_name` + `table_name`) and are derived as
`kp_<product-slug>_<id8>`. Self-reflective and corrective drop passages below the pipeline's
`strategy_config.relevance_threshold` (falling back to the deployment default 0.5) and abstain when
nothing passes. Adaptive RAG's direct-answer route skips retrieval and returns no sources; its
multi-step route runs follow-up queries and merges unique chunks before the final rerank.

**Endpoint reference** (all on `8001`, shared API key):

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/assistants/{slug}` | Resolved configuration, no secrets |
| `POST` | `/api/assistants/{slug}/chat` | Native chat, one JSON answer |
| `POST` | `/api/assistants/{slug}/chat/stream` | Native chat, SSE |
| `POST` | `/v1/assistants/{slug}/chat/completions` | OpenAI chat-completions shape |
| `GET` | `/api/assistants/{slug}/sessions/{session_id}` | What the assistant remembers |
| `POST` | `/api/assistants/{slug}/sessions/{session_id}/close` | End the conversation, export one trace, clear memory |
| `DELETE` | `/api/assistants/{slug}/sessions/{session_id}` | End the session, clear memory, export nothing |

`POST /chat` accepts `query` (required), `session_id`, `guardrails_config_id`,
`prompt_template_id`, `model_settings`, `retrieval_mode` (`hybrid`/`dense`/`sparse`, default
`dense`), `retrieve_limit`, `rerank_enabled`, `rerank_model` and `top_k`. Each retrieval value
resolves request first, then the pipeline's saved value, then the deployment setting. The response
is `message_id`, `session_id`, `answer`, `sources[]`, `trace_id`, `metrics_status`, `effective_query`.

`GET /api/assistants/{slug}` returns `slug`, `name`, `description`, `chat_model`, `strategy`,
`retrieval`, `strategies_available[]`, `knowledge_product`, `stores`, `prompt_template_id`,
`guardrails_config_id`, `session_memory` and `endpoints`.

Errors: `404 ASSISTANT_NOT_FOUND`, `422 NOT_AN_ASSISTANT`, `422 RAG_STRATEGY_UNAVAILABLE`,
`422 INVALID_SESSION_ID`, `422/503 SESSION_MEMORY_UNAVAILABLE`, `503 INGESTION_SERVICE_UNAVAILABLE`,
`401` on a bad key.

The view dialog's **Session memory** block is gated by the product's Redis destination, computed by
`sessionMemoryFor()` in `api.ts`, which mirrors `session_memory_for_product()` on the backend.
Redis enabled shows the TTL in hours plus the read and end endpoints; disabled reads
`Session memory is off.` with the reason.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `pipelines` row (name, description, `knowledge_product_id`, strategy, models, retrieval settings, `prompt_template_id`, `guardrails_config_id`, `slug`) | yes | create, update, delete |
| Knowledge Products and destination configs | yes | no |
| `prompt_templates`, `guardrails_configs` | yes | no |
| LiteLLM model lists | yes | no |

A pipeline record with a null slug is a legacy ingestion pipeline; its card reads
`No endpoint. This is a legacy ingestion pipeline.` and the assistant routes do not serve it.

## 6. Limits and notes

- `Create Pipeline` stays disabled until the name has 2 characters, the description 8, and the
  product, strategy and chat model are set. Field errors show under the field, API errors as
  `{code}: {message}`.
- `POST /api/pipelines` derives the slug; the dialog does not stay open to show the endpoint.
- Removing a pipeline writes nothing to Qdrant: the chunks belong to the Knowledge Product.
- The retrieval settings are part of the record; a turn may override them per request.
- The legacy ingestion tables and routes remain in the backend because the ingestion side and the
  web scraper still read pipeline runs; this page no longer creates them.
