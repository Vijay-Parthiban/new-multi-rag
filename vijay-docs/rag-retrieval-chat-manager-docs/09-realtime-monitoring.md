# 09 — Real Time Monitoring, Trace Persistence and Observability

**Sidebar label:** Real Time Monitoring · **Route:** `/evaluations` · **Component:** `frontend/src/pages/EvaluationsPage.tsx`

## 1. Purpose and route

The page shows *recent* chat turns that have an async quality-metrics row, with their pipeline
latencies and stage scores, read from one endpoint: `GET /chat/stats?limit=N`. It is a
manual-refresh table, not a live stream.

Traces themselves are stored in Postgres as rows, and the OpenTelemetry side is export-only. The
collector fans the full span stream out to Arize AX and Langfuse, and a redacted copy to Grafana
Cloud: the `traces/grafana` pipeline deletes `input.value`, `output.value`, `langfuse.trace.input`,
`langfuse.trace.output`, `langfuse.observation.input`, `langfuse.observation.output`,
`openinference.span.kind`, `rag.session.transcript`, `eval.effective_query`,
`latency.effective_query`, `langfuse.observation.metadata.effective_query` and `eval.raw_ragas`.
Grafana shows latency, token counts, scores and metadata, never prompt or answer text. Phoenix Cloud
is retired; Arize AX is the active OpenInference backend.

The application also exports OTLP **metrics** to the same collector, which forwards them to Grafana
Cloud's Prometheus: `rag.chat.duration`, `rag.stage.duration` (retrieve/rerank/generate),
`rag.chat.chunks`, `rag.llm.errors`, `rag.guardrail.blocks`, `eval.row.duration`, `eval.run.duration`,
`eval.rows.failed`, `eval.judge.failures`, plus the OTel GenAI conventions
`gen_ai.client.operation.duration` (seconds) and `gen_ai.client.token.usage` (`gen_ai.token.type`).
Every completion is also a CLIENT span named `chat <model>` with `gen_ai.request.model`,
`gen_ai.response.model`, finish reasons and token usage. Instrument names and labels live in
`libs/shared/src/rag_shared/metrics.py` and `libs/shared/src/rag_shared/genai.py`; labels are
low-cardinality by design (no query, session or chunk id). `OTEL_METRICS_ENABLED=false` turns the
app metrics off.

Logs take the same route: `init_logs()` attaches an OTLP handler to the root logger, so every line
is exported to the collector's `/v1/logs` and forwarded to Grafana. The handler stamps the active
trace and span ids, so a log row links to its trace; a filter redacts bearer tokens and
`api_key`/`token`/`password` pairs and truncates a message over 8000 characters.
`OTEL_LOGS_ENABLED=false` turns the export off.

There is no detail route under `/evaluations`. Per-message metrics are reached from the Chat page
(`GET /chat/messages/{id}/metrics`); a trace is read in Arize AX or Langfuse through the header
links. The header button is still labelled `Open Phoenix` and reads `VITE_PHOENIX_URL`; its default
`https://app.phoenix.arize.com` is the retired Phoenix Cloud app, so point `VITE_PHOENIX_URL` at
Arize AX (or remove/relabel the button in a frontend change).

## 2. UI layout and sections

```
+-----------------------------------------------------------------------------------------+
| Real Time Monitoring                    [Open Langfuse] [Open Phoenix] [Refresh]        |
| "Monitor LLM response quality metrics across chats and pipeline configurations."         |
+-----------------------------------------------------------------------------------------+
| [Latency View] [Metrics View]                                  Limit [10|20|50|100]     |
+-----------------------------------------------------------------------------------------+
| Message ID / Query | Time | Retrieval ms | Rerank ms | Generation ms | Total ms | Config |
+-----------------------------------------------------------------------------------------+
| Metrics View columns: Retrieval (context precision / recall) | Reranker (MRR / NDCG /     |
| Kendall tau) | Generation (faithfulness / answer relevancy) | Status | Config            |
+-----------------------------------------------------------------------------------------+
| [Previous] Page N of M [Next]      (10 rows per page, client-side)                      |
+-----------------------------------------------------------------------------------------+
```

- Message id is the first 8 characters, with a `test` or `prod` tag from `trace_mode`. A row written
  before migration `004` has a null mode and shows no tag.
- Time is relative; latency columns fall back through `retrieve || retrieval`,
  `reranking || rerank`, `generate || generation`, `total`, and render `—` when missing.
- Metrics View reads the staged `metrics` object: `retrieval.context_precision` /
  `context_recall`, `reranker.mrr` / `ndcg` / `kendall_tau`, `generation.faithfulness` /
  `answer_relevancy`.
- Status badge: `completed` green, `pending` amber, anything else red.
- Config column: `retrieval_mode`, `rerank_enabled` (Yes/No) and `generation_model` when set.
- Score bars are green at >= 0.85, blue at >= 0.65, red below.
- Controls: view toggle (Latency default), `Limit` 10/20/50/100 (default 20), `Refresh`, and the
  two backend links. `VITE_LANGFUSE_TRACES_URL` and the legacy `VITE_PHOENIX_URL` are read at build
  time; the Phoenix label/URL predates the Arize AX switch.
- States: error alert, `Loading...`, `No stats available for the selected limit.`

## 3. API endpoints used

| Method | Path | Service | Purpose |
|---|---|---|---|
| `GET` | `/chat/stats?limit=N` | rag-api `8001` | The only endpoint this page calls |
| `GET` | `/chat/messages/{message_id}/metrics` | `8001` | Per-message detail, used by the Chat page |
| `GET` | `/evaluate/stats?limit=N` | `8001` | Offline run aggregates; no frontend caller |
| `GET` | `/guardrails/stats` | `8001` | Guardrail counters; no frontend caller |

`/chat/stats` defaults to `limit=20` and rejects values outside 1–100. The page reloads on mount,
when `limit` changes, and on `Refresh`. There is no interval and no SSE on this page.

## 4. Backend behaviour

**Query.** `ChatRepository.list_recent_metrics_stats(limit)` inner-joins `chat_message_metrics` and
assistant `chat_messages`, outer-joins `chat_pipeline_traces`, and orders by
`chat_messages.created_at DESC`. Only turns for which a metrics job was enqueued appear; blocked
turns are excluded. Each item also carries `trace_mode` and `otel_trace_id`.

**Metric computation.** `compute_chat_metrics(message_id)` in `eval_worker/tasks.py` loads the
trace and the assistant message, calls
`eval_core.chat_metrics.compute_chat_pipeline_metrics(...)` with the stored `retrieved_chunks` and
`reranked_chunks`, flattens the result and calls `ChatRepository.update_metrics(..., status="completed")`.
It then emits a `rag.pipeline.metrics` span parented under the turn's own span, so one question stays
one trace. An exception is stored as `failed` with `error_message`.

Live-chat metric rules:

- Retrieval: Ragas `ContextPrecision` and `ContextRecall`, with the generated answer as the
  reference (there are no gold labels live). Skipped when the answer or the context list is empty.
- Reranker: `kendall_tau_rank_correlation(before, after)` plus `compute_rerank_metrics` for `mrr`
  and `ndcg`; the pseudo expected sources come from a token-overlap heuristic against the answer.
- Generation: Ragas `Faithfulness` and `AnswerRelevancy` over the post-rerank chunks.
- A missing or non-finite score is stored as absent and rendered `—`; it is never a zero.

**Trace persistence.** `ChatPipelineTrace` (`chat_pipeline_traces`) holds one row per assistant
message: `query`, `retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`,
`generation_model`, `retrieved_chunks`, `reranked_chunks`, `latency_ms`, `trace_mode`,
`otel_trace_id`, `otel_span_id`, `created_at`. `save_pipeline_trace` is called by
`_persist_chat_turn` for normal and blocked turns on both `/chat` and `/chat/stream`.

Read surfaces: `GET /chat/sessions/{id}/messages` (per-message trace summary and sources),
`GET /chat/messages/{id}/metrics` (staged metrics plus flat scores), `GET /chat/stats` and
`GET /chat/sessions`. There is no `GET /guardrails/traces/{id}` and no trace-detail endpoint.

`latency_ms` keys written: `retrieve`, `rerank`, `total`, `grade`, `grounding`, `revise` for the
agentic strategies, `generate_text` / `generate_vision` / `generate_fusion` / `generate_total`, and
`generate`; blocked turns store `route`, `blocked`, `blocked_by_guard`, `blocked_on`.

**OTel export.** `libs/shared/src/rag_shared/tracing.py` configures an OTLP HTTP exporter:

| Env var | Default | Effect |
|---|---|---|
| `OTEL_TRACING_ENABLED` | `true` | `false` creates spans but exports none |
| `OTEL_SERVICE_NAME` | `rag-platform` | tracer and `service.name` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://otel:4318` | OTLP HTTP base; `/v1/traces` appended |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | unset | overrides the base verbatim |
| `OTEL_EXPORTER_OTLP_HEADERS` | unset | comma-separated `key=value` |
| `OTEL_CONSOLE_EXPORT` | `false` | adds a console span processor |
| `OTEL_DEPLOYMENT_ENVIRONMENT` | `production` | resource attribute |
| `OTEL_SERVICE_NAMESPACE` | `rag-platform` | resource attribute |

A batched `OTLPSpanExporter` ships to the collector; `HTTPXClientInstrumentor` nests LiteLLM, Qdrant
and OpenSearch calls under the active span. No sampler is configured, so every created span is
exported. `force_flush` is called at the end of a chat turn and by the worker before it exits.
The eval worker must be started with `python -m eval_worker.main`; that entrypoint initializes
tracing, metrics and logs and selects `SimpleWorker` on Windows. The bare `rq worker` CLI bypasses
that telemetry setup, so eval metrics and logs are lost even though the worker runs jobs.

Spans emitted by application code: `rag.chat`, `rag.chat.stream`, `rag.pipeline.metrics`,
`rag.session` and `rag.chat.turn`.

**Two trace modes.** `X-RAG-Trace-Mode: test` marks a Chat-page turn. Anything without the header is
production, the safe default. The mode is a span attribute (`deployment.environment`,
`rag.trace_mode`) and a stored column. `turn_tags()` adds the memory state, producing
`test-session`, `test-stateless`, `prod-session` or `prod-stateless`; both the Langfuse array
encoding and the OpenInference/Arize `tag.tags` JSON-string encoding are written.

**Session traces.** With Redis enabled, one trace id is derived arithmetically from the session UUID
(`trace_id = uuid.bytes`, `root_id = uuid.bytes[:8]`), so every turn of a conversation lands in one
trace without shared state. No span is emitted for `root_id`. A turn that joins a session trace also
carries `rag.session_trace: true`. Ending the session writes one `rag.session` root with one
`rag.chat.turn` child per pair, `rag.session.turns` and `rag.session.transcript`.

**Collector.** `otel/otel-collector-config.yaml` receives OTLP on `4317` (gRPC) and `4318` (HTTP)
and applies `memory_limiter`, resource attributes and `batch` before five pipelines:
`traces` → `debug`, Arize AX (`otlp_grpc/arize`, full spans) and Langfuse; `traces/grafana` →
`attributes/redact` (the content-key list above) → Grafana Cloud; `traces/feedback` → filter keeping
only `rag.chat`/`rag.chat.stream` → rag-api `POST /otlp/v1/traces`; `metrics` → `debug` and Grafana
Cloud; `logs` → `debug` and Grafana Cloud. All credentials come from `otel/.env` (gitignored);
`otel/.env.example` is the template. Four dashboards (`rag-platform-overview`, `rag-genai-llm`,
`rag-offline-evaluation`, `rag-traces`) and seven alert rules are declared in `otel/grafana/` and
applied with `python otel/grafana/apply.py` (see `otel/grafana/README.md`). Metric panels use
per-series clamped delta queries so the first exported sample counts, per-second panels use a
1-minute delta / 60, and alerts keep `noDataState: OK`.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `chat_message_metrics` (faithfulness, answer_relevancy, context_precision, context_recall, `raw_ragas`, status) | yes | worker |
| `chat_messages` (role, query, answer, created_at) | yes | chat route |
| `chat_pipeline_traces` (all columns above) | yes | chat route |
| OTel spans | export only | — |
| OTel metrics | export only | — |
| OTel logs | export only | — |

`VITE_LANGFUSE_TRACES_URL` and the legacy `VITE_PHOENIX_URL` are build-time settings (the latter
still drives the header's `Open Phoenix` link; its default Phoenix Cloud URL is retired). The active
collector endpoints are `ARIZE_OTLP_ENDPOINT`, `ARIZE_API_KEY`, `ARIZE_SPACE_ID`,
`ARIZE_PROJECT_NAME`, `LANGFUSE_OTLP_ENDPOINT`, `LANGFUSE_AUTH_HEADER`,
`GRAFANA_OTLP_ENDPOINT` and `GRAFANA_AUTH_HEADER` in `otel/.env`; `PHOENIX_*` keys are legacy and
unused by the Docker collector. The backend also reads `ARIZE_MODEL_ID` and `ARIZE_PROJECT_NAME`
from its own `.env` for `model_id`/`arize.project.name` resource attributes. The Grafana header is
`Basic <base64(instanceId:token)>`; an SDK (not the collector) needs `Basic%20` instead of the
space.

## 6. Limits and notes

- The page shows no percentile, cache-hit, cost or token aggregates; those are exported as OTel
  metrics to Grafana (`gen_ai.client.token.usage`, `gen_ai.client.operation.duration`,
  `rag.chat.duration`, `rag.stage.duration`, ...), not stored in Postgres.
- The page never polls. The Chat page polls one message's metrics until `completed` or `failed`.
- A trace row is written even for a blocked turn, but a blocked turn has no metrics row, so it does
  not appear in this table.
- The `CRAG · N loops` badge and the iteration expander read `metrics.generation.sc_iterations` and
  `latency_ms.sc_loops`; nothing writes either key, so both stay inactive.
- Token counts are recorded from the LiteLLM response's `usage` as the
  `gen_ai.client.token.usage` metric and on the completion's `gen_ai.usage.*` span attributes;
  they are not written into `latency_ms`, so the Postgres trace row still does not carry them.
- Tracing never fails a turn: a missing collector, a rejected credential or a full queue costs
  traces, not answers. The target host must match where the API runs (`otel:4318` in compose,
  `localhost:4318` on the host).
- Adding a backend is a collector change: add an exporter, add its credentials to `otel/.env` and
  `.env.example`, and name it in the `traces`/`traces/grafana` pipeline (or the `metrics`/`logs`
  pipeline for those signals).
- `otel/grafana/apply.py` is separate from the collector: it talks to the Grafana HTTP API and
  needs `GRAFANA_URL` plus a Grafana service-account token (`dashboards:write`, `folders:write`,
  `alert.rules:write`, `datasources:read`). A `glc_…` grafana.com Cloud API key is not accepted by
  the stack API. Run `python otel/grafana/apply.py --dry-run` to validate the bundled assets offline.
  The bundled assets are four dashboards (Overview, GenAI / LLM, Offline Evaluation, Traces) and
  seven alert rules; `rag-traces` needs Tempo, and dashboards use `overwrite: true` while
  `X-Disable-Provenance` is sent for alert rules/contact points.
- The `Open Phoenix` UI link is a known legacy label; actual traces go to Arize AX and Langfuse.
  Update `VITE_PHOENIX_URL` to the Arize AX URL or relabel the button separately.
