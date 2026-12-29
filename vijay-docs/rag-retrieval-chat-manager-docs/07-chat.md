# 07 — Chat and Session Memory

**Sidebar label:** Chat · **Route:** `/chat` · **Component:** `frontend/src/pages/ChatPage.tsx`

## 1. Purpose and route

The conversational playground for a RAG pipeline. It selects a pipeline, a guardrails config and
per-query retrieval overrides, streams the answer over Server-Sent Events, renders cited sources,
and then polls per-message Ragas metrics.

Two request paths exist. A pipeline with a slug is an assistant and streams from
`/api/assistants/{slug}/chat/stream`; a pipeline with a null slug is a legacy ingestion pipeline and
streams from `/chat/stream`. All requests go to `RAG_API_URL` (port `8001`) and carry
`Authorization: Bearer <Keycloak access token>` from `src/auth.ts`; `authFetch` refreshes the token
before the streaming request.

Session memory is a property of the assistant, not a toggle on this page: when the Knowledge
Product has an enabled `cache_redisvl` destination, every assistant over it keeps a session.

## 2. UI layout and sections

```
+-----------------------------------------------------------------------------------------+
| Conversations            | [<- History] Strategy: hybrid  Model: <model>                |
| [+ New]                  | session: <id prefix> or New Session [End Session] [Settings]  |
| ------------------------ |---------------------------------------------------------------|
| Pipeline  [select]       | [Retrieval mode][Retrieval count][Rerank][Rerank count]       |
|  Strategy / Product /    | [Prompt template][Guardrails]                                 |
|  Model / Endpoint /      |                                                               |
|  Memory                  | You      14:22                                                |
| Chat History             | Find senior engineers with PyTorch and Qdrant experience.      |
|  <preview> 12 msg 14:22  | Assistant [Normal RAG]                    14:22               |
|                          | Based on the indexed resumes, **Alex Chen** is ...            |
|                          | Faithful 92%  Relevance 88%  Ctx Prec 75%  2 sources          |
|                          | resume_alex_chen.pdf (Score: 0.94)                            |
|                          | [ Type your message ... ] [Send]                              |
+-----------------------------------------------------------------------------------------+
| Evaluation & Metrics (collapsible): golden dataset picker, eval progress, history         |
+-----------------------------------------------------------------------------------------+
```

The pipeline block shows `Strategy`, `Knowledge Product` (name and chunk strategy), `Model`,
`Endpoint` (raw slug), and `Memory` (`available · Nh TTL` in green or `not available` in amber).
The last line is computed by `sessionMemoryFor(selectedPipeline.knowledge_product.destinations)` and
is what decides the End button label.

Conversation lifecycle:

| Step | What the page shows |
|---|---|
| Load | `Click New to start chatting`; composer disabled |
| **+ New** | `New conversation`, live composer, End button |
| Send turns | Normal Q/A; with memory a follow-up is understood in context |
| End | `window.confirm`, then the conversation closes and the first state returns |
| Open a history row | Stored messages and a live composer |

`+ New` clears local state only; the server creates the session on the first message. History rows
show the 120-character preview or `Session <first 8>`, the message count and the last time, with a
kebab menu offering **Delete conversation**.

**Page refresh and pipeline selection.** `ChatPage` is mounted persistently by `AppLayout`, so it
refreshes on every visit to `/chat` rather than remounting: pipelines, sessions, stats, datasets,
guardrails configs and prompt templates reload, and the active session's messages reload when one
is open. The chosen pipeline id is stored in `localStorage` under `chat.selectedPipelineId`; a
refresh restores that pipeline, ignores stale responses, and updates its details in place. Changing
pipeline clears the active conversation and seeds the retrieval mode, retrieval settings, prompt,
guardrails and model settings from the saved pipeline. When saved pipeline settings change on a
later visit, the working copies re-seed to the new values.

Assistant messages render through `MarkdownMessage` (react-markdown, GFM, math, KaTeX). Source
citations show the first 3 reranked chunks as `<source_locator> (Score: <rerank_score to 2dp>)`
plus an `N sources` badge. There is no chunk inspector.

The collapsible **Evaluation & Metrics** panel holds a golden-dataset picker, `Run Pipeline Eval`,
live progress (status, `items_completed/items_total`, aggregate metrics) and historical averages from
`GET /chat/stats?limit=10`.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/chat/sessions?limit=50` | History list |
| `GET` | `/chat/sessions/{session_id}/messages` | Stored transcript |
| `POST` | `/api/assistants/{slug}/chat/stream` or `/chat/stream` | Streaming turn (SSE) |
| `POST` | `/chat/sessions/{session_id}/close` | End the conversation |
| `DELETE` | `/chat/sessions/{session_id}` | Delete a conversation |
| `DELETE` | `/chat/messages/{message_id}` | Delete one message |
| `GET` | `/chat/messages/{message_id}/metrics` | Per-message metrics (polled) |
| `GET` | `/chat/stats?limit=10` | Historical averages |
| `GET` | `/api/pipelines` | Pipeline selector (8007), refreshed on every `/chat` visit |
| `GET` | `/prompt-templates`, `/guardrails/configs` | Override selects (8001) |
| `GET` | `/evaluate/datasets` | Golden dataset picker |
| `POST` | `/evaluate/runs`, `GET /evaluate/runs/{id}` | In-page evaluation run |

The page sends `pipeline_id`, `session_id`, `retrieval_mode`, `retrieve_limit`, `rerank_enabled`,
`top_k`, `guardrails_config_id` (omitted when `None`), `prompt_template_id` (omitted when empty) and
`model_settings`. The legacy path also sends `collection`, `embedding_model` and
`sparse_embedding_model` from the record. It sends **no** `rerank_model`, so a Chat turn cannot
override the reranker a pipeline pins.

Every turn from this page carries `X-RAG-Trace-Mode: test`. An external caller does not send it, so
its turn is production.

## 4. Backend behaviour

**Assistant turn.** `routes/assistants.py` resolves the slug to the pipeline record and stores,
then delegates to the chat handler. `_build_chat_request` resolves each retrieval value
(request → pipeline → deployment). `PipelineConfig.effective_top_k()` returns `top_k` while reranking
is on and `retrieve_limit` while it is off, so a disabled reranker sends every retrieved chunk to the
model.

**Three guardrail phases.** The turn runs `_run_guardrails(config_id, phase, ...)` around the
pipeline:

1. `input` before `pipeline.chat()`.
2. `retrieval` on the reranked passages, through the pipeline's `chunk_filter`; a mask rewrites the
   passage text in place, a block raises `GuardrailBlocked`.
3. `output` on the generated answer together with the reranked passages, which are the fact check's
   evidence.

A blocked phase replaces the answer with `GUARD_BLOCK_COPY[guard][phase]`, stores
`latency_ms = {route: "blocked", blocked: true, blocked_by_guard, blocked_on}`, writes a
`guardrails_traces` row, and does not enqueue metrics. A prompt template also governs the turn: the
template text becomes the `template_scope` rail's policy, so the input phase runs even with no config.

**SSE frames.** `data: <json>` per frame, `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

| `type` | Payload |
|---|---|
| `status` | `message` (`Checking guardrails...`, `Retrieving context`, `Generating answer`) |
| `token` | `content` |
| `done` | `metadata` with `answer`, `sources`, `retrieved_chunks`, `reranked_chunks`, `latency_ms`, `route: "normal"` |
| `session` | `session_id`, `message_id`, `route`, `metrics_status` |
| `blocked` | `content`, `blocked_by_guard`, `blocked_on`, `blocked_title`, ids, `route`, `metrics_status` |
| `error` | `content` |

The page prefers the `session` event's real ids over the `done` metadata.

**Persistence.** `_persist_chat_turn` writes session/message/trace rows and, when `ragas_enabled`
and `chat_metrics_async` are true, inserts a `pending` metrics row and enqueues
`eval_worker.tasks.compute_chat_metrics`. The page polls that message's metrics until `completed`
or `failed`.

**Session memory.** With Redis enabled on the product, a turn:

1. Resolves the session id (yours, or a fresh UUID).
2. Loads remembered turns from `{index_prefix}:memory:{session_id}` (`[]` on a new session).
3. With history, rewrites the follow-up into a standalone question; that form drives retrieval,
   rerank and the prompt, and is returned as `effective_query`.
4. Retrieves and generates with earlier turns replayed between the system message and the context
   message.
5. Persists the turn in Postgres.
6. Appends the exchange to Redis and refreshes the TTL.

The built-in RAG system prompt gains a conversation clause only when history is present. A
stateless turn gets the system message unchanged.

Ending a session (`POST /chat/sessions/{id}/close`) exports the whole conversation as one
`rag.session` trace with one `rag.chat.turn` child per pair, then deletes the Redis key. The export
is best effort; closing twice answers 200. A stateless pipeline exports nothing (`trace.emitted:
false`) and its tag reads `test-stateless` instead of `test-session`.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `pipelines`, Knowledge Products, destination configs | yes | no |
| `prompt_templates`, `guardrails_configs` | yes | no |
| `chat_sessions`, `chat_messages`, `chat_pipeline_traces`, `chat_message_metrics` | yes | yes |
| `guardrails_traces` | — | yes, one row per phase that ran |
| Redis session keys | yes | append and delete |
| `evaluation_runs`, `evaluation_run_items` | yes | yes when a run is started here |

Session keys use the destination's `index_prefix` and `ttl_seconds` (default 86400). The full key is
`{index_prefix}:memory:{session_id}`.

## 6. Limits and notes

- Remembered messages per session: 20 (the last 10 exchanges); the trim keeps the newest.
- Session ids are UUIDs everywhere. A malformed id on the OpenAI route answers
  `422 INVALID_SESSION_ID`.
- The reranker model and the sparse model lines are gone from the sidebar block: an assistant
  resolves them from its Knowledge Product.
- The Router, Classifier, RAG Mode and Max Loops controls are removed; the backend emits only
  `route: normal` and `route: blocked`.
- A `CRAG · N loops` chip renders when `latency_ms.sc_loops > 1`, but nothing writes that key, so it
  stays hidden.
- The page polls metrics for a bounded number of attempts and stops on `completed` or `failed`.
