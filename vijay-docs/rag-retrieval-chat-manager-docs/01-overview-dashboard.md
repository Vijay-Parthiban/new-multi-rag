# 01 — Overview Dashboard

**Sidebar label:** Overview · **Route:** `/` · **Component:** `frontend/src/pages/HomePage.tsx`

## 1. Purpose and route

The landing page of the retrieval frontend. It reads live counts and recent quality numbers from
two backends and offers six quick-launch cards to the rest of the workspace. It writes nothing.

`AppLayout.tsx` mounts it persistently for `path === "/"` (`isHome`), so it loads once per browser
session and keeps its state while the user navigates elsewhere.

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| Page header: Retrieval & Chat Overview                                            |
|   "Manage RAG pipelines, synthesize answers, monitor retrieval latency, and        |
|    evaluate model performance."                                                   |
+----------------------------------------------------------------------------------+
| Four stat cards                                                                   |
|   Active RAG Pipelines | Avg Retrieval Latency | Ragas Faithfulness | Linked KP    |
+----------------------------------------------------------------------------------+
| Six quick-launch cards (icon, title, description, CTA)                            |
|   Chat & Synthesis | Pipeline Management | Prompt Studio                          |
|   Knowledge Store  | Real-Time Monitoring | Guardrail Policy Rules                |
+----------------------------------------------------------------------------------+
| Panel "Active Retrieval & Synthesis Pipeline Features"                            |
|   action link -> /pipelines ("Configure Pipelines")                               |
|   Hybrid Reciprocal Rank Fusion | Cross-Encoder Reranker                          |
|   Real-Time Moderation          | Ragas Offline Benchmarking                       |
+----------------------------------------------------------------------------------+
```

Stat cards:

| Card | Value | Source |
|---|---|---|
| Active RAG Pipelines | number of rows | `listPipelines()` |
| Avg Retrieval Latency | mean `latency_ms.retrieve` of the last 50 turns, `N ms` or `—` | `getChatStats(50)` |
| Ragas Faithfulness | mean of the non-null `faithfulness` values in the same response, `N.N%` or `—` | `getChatStats(50)` |
| Linked Knowledge Products | number of rows | `listKnowledgeProducts()` |

Each read is wrapped in `.catch()` on its own, so one unreachable service leaves its own card at
`—` or `0` instead of blanking the page. The latency and faithfulness cards describe the most
recent 50 turns only, and they show `—` until the eval worker has scored at least one turn.

Quick-launch cards:

| Destination | Card title | CTA | Sidebar label |
|---|---|---|---|
| `/chat` | RAG Chat & Synthesis | Launch Chat | Chat |
| `/pipelines` | Pipeline Management | Manage Pipelines | Pipelines |
| `/prompts` | Prompt Studio | Edit Prompts | Prompts |
| `/knowledge-store` | Knowledge Store | View Knowledge Store | Knowledge Store |
| `/evaluations` | Real-Time Monitoring | Monitor Quality | Real Time Monitoring |
| `/guardrails/config` | Guardrail Policy Rules | Configure Guardrails | Guard Config |

The cards and the feature panel are static copy. The reranker named "Cohere" in the copy is
implemented by the LiteLLM reranker (`libs/reranker-core/src/reranker_core/litellm_reranker.py`,
default deployment alias `nvidia-nemotron-3.5-rerank-8b`), and the "Ragas & DeepEval" wording
covers the Ragas metrics plus the DeepEval synthesizer used by the Synthetic Datasets page.

## 3. API endpoints used

| Method | Path | Service / port | Client function |
|---|---|---|---|
| `GET` | `/api/pipelines` | ingestion `8007` | `listPipelines()` |
| `GET` | `/api/knowledge-products` | ingestion `8007` | `listKnowledgeProducts()` |
| `GET` | `/chat/stats?limit=50` | rag-api `8001` | `getChatStats(50)` |

`apiFetch` targets `API_URL = VITE_API_URL ?? "http://127.0.0.1:8007"`; `ragFetch` targets
`RAG_API_URL = VITE_RAG_API_URL ?? "http://127.0.0.1:8001"` (`frontend/src/api.ts`). Both send
`Authorization: Bearer <Keycloak access token>` from `src/auth.ts` (`keycloak-js` OIDC + PKCE).
The RAG and ingestion APIs validate the bearer token through the shared `verify_request` dependency
and enforce `rag-viewer` / `rag-editor` / `rag-admin` roles; internal calls keep `X-API-Key`.

The RAG API also mounts a same-prefix `/api/knowledge-products` proxy (`routes/knowledge.py`), but
this page does not use it. The count comes straight from `8007`.

## 4. Backend behaviour

- `GET /api/pipelines` → ingestion `pipelines` table, ordered `created_at DESC`.
- `GET /api/knowledge-products` → ingestion Knowledge Product rows.
- `GET /chat/stats` → `ChatRepository.list_recent_metrics_stats(limit)`: inner join of
  `chat_message_metrics` and assistant `chat_messages`, outer join `chat_pipeline_traces`, ordered
  newest first. Only turns that had an async metrics job enqueued appear; blocked turns are excluded.
  Each item carries `metrics`, `metrics_status`, `latency_ms`, `retrieval_mode`, `rerank_enabled`,
  `generation_model`, `trace_mode` and `otel_trace_id`.

Quality scoring is asynchronous: `routes/chat.py` inserts a `pending` metrics row and enqueues
`eval_worker.tasks.compute_chat_metrics` on the RQ `eval` queue when `ragas_enabled` and
`chat_metrics_async` are true. The worker writes the scores and flips the status to `completed` or
`failed`. That is why the two derived cards lag the chat page.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `pipelines` (ingestion) | yes | no |
| Knowledge Products (ingestion) | yes | no |
| `chat_message_metrics`, `chat_messages`, `chat_pipeline_traces` | yes | no |
| `VITE_API_URL`, `VITE_RAG_API_URL`, `VITE_KEYCLOAK_*` | build time | — |

## 6. Limits and notes

- No polling and no health checks; values change only on a page reload. Because `AppLayout` keeps
  pages mounted, "page load" means the browser session.
- The page links to `/browse`, `/sources`, `/upload` and the dataset pages through no card; those
  routes are reached by URL, by the Upload page, or by the sidebar.
- The average latency uses `latency_ms.retrieve` only. Rerank, generation and total timings are on
  the Real Time Monitoring page.
- A blocked turn has no metrics row, so it never contributes to either derived card.

## 7. Navigation from the page

| Card | Destination | What the user then does |
|---|---|---|
| RAG Chat & Synthesis | `/chat` | Picks a pipeline, opens a conversation, streams answers |
| Pipeline Management | `/pipelines` | Creates or edits an assistant, copies its endpoint |
| Prompt Studio | `/prompts` | Edits the system message a pipeline attaches |
| Knowledge Store | `/knowledge-store` | Inspects a product; `View` opens the read-only detail page |
| Real-Time Monitoring | `/evaluations` | Reads recent latencies and metrics, opens Arize AX or Langfuse (the header's `Open Phoenix` link is legacy) |
| Guardrail Policy Rules | `/guardrails/config` | Selects guards and their failure actions |

The page has no link to Browse, Sources, Upload, either dataset authoring page or Offline
Evaluation. Those are reached from the sidebar, from `/upload`, or by URL.

Because `AppLayout` keeps every page mounted, a value read here stays until the browser reloads;
the page is not re-fetched on navigation. A stat card that shows `—` becomes a number only after a
reload and after the worker has written at least one metrics row.

## 8. Failure and empty behaviour

| Failure | Effect |
|---|---|
| Ingestion API on `8007` unreachable | Pipelines and products show `0`; latency and faithfulness still load from `8001` |
| RAG API on `8001` unreachable | Latency and faithfulness show `—`; the two counts still load |
| No turn has been scored | Both derived cards show `—`, because the averages skip a null score |
| Turn with no `latency_ms.retrieve` | Skipped by the average; it does not count as zero |
| Metrics job still `pending` | The row is present but its scores are null, so it contributes only the latency |

The page renders no alert on a failure. Each card is independent on purpose: a single backend
outage must not turn the landing page into an error screen. There is no retry beyond a reload.
