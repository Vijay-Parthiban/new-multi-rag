# 08 — Retrieval and Chat Specification

This file specifies how the retrieval service resolves an assistant, retrieves and reranks, builds the prompt, generates and streams, runs guardrails, keeps session memory, persists a turn and computes metrics.

## 1. Process and libraries

`rag-api` (`apps/rag-api/src/rag_api`) listens on `8001` and builds `RAGPipeline`, `Retriever` and `Generator` in its lifespan. `eval-worker` consumes the RQ queue `eval`. Eight workspace libraries carry the logic.

| Library | Responsibility |
|---|---|
| `retrieval-core` | `KpRetriever`, legacy `Retriever` |
| `vector-core` | Qdrant/OpenSearch clients, RRF, embedding and sparse clients |
| `reranker-core` | `LiteLLMReranker`, `NoopReranker` |
| `generation-core` | prompt builder, `Generator`, `VisionGenerator` |
| `rag-core` | `RAGPipeline`, schemas, session memory, reflection graders, assistant helpers |
| `eval-core` | dataset schema/storage, metrics, runner, synthesis, guardrails runner, coverage preview, model catalog |
| `rag_shared` | settings, auth, guardrails client, tracing/metrics/logs, GenAI spans, chunk shape helpers |
| `rag_db` | models and repositories |

Database access is synchronous (`psycopg`). Redis carries the `eval` queue and per-session chat memory. Model traffic goes only to LiteLLM (`LITELLM_BASE_URL`, default `http://host.docker.internal:4000`).

## 2. Assistant resolution

`routes/assistants.py::_resolve_assistant(request, slug)`:

1. `rag_shared.ingestion_client.get_ingestion_client(settings).get_pipeline_by_slug_async(slug)` sends `GET /api/pipelines/by-slug/{slug}` through a pooled, authenticated client, validates the payload as `shared_contracts.pipelines.PipelineRuntimeRead`, and caches it for `ingestion_cache_ttl_s` (default 5 s).
2. Transport error → `503 INGESTION_SERVICE_UNAVAILABLE`; invalid payload → `502 INGESTION_SERVICE_ERROR`.
3. 404 → `404 ASSISTANT_NOT_FOUND`; any other non-200 → that status with `INGESTION_SERVICE_ERROR`.
4. `is_assistant` false → `422 NOT_AN_ASSISTANT`.
5. `stores_for_product(product.destinations, product.id)` builds `KpStores` from destination configs: `collection_name`, `index_name`, `schema_name`, `table_name`, plus the Knowledge Product id and Redis cache prefix/TTL.
6. `resolve_strategy(strategy, stores)` raises `422 RAG_STRATEGY_UNAVAILABLE` with `missing_destinations`.
7. `strategies_for_product` and `session_memory_for_product` fill `_strategies` and `_session_memory`.

The resolved pipeline snapshot travels with the request into the trace and session-close paths, so a
turn does not re-read the ingestion service to label its trace or find its session-memory prefix.
`RAGPipeline.retrieve` caches non-image retrieval hits in Redis under
`{cache_prefix}:ragcache:v1:{knowledge_product_id}:{sync_version}:{digest}`; the digest covers the
query, retrieval settings and store names. `sync_knowledge_product` increments the product's
`knowledge:sync:version` key whenever files are added, updated or deleted, making old entries
unreachable without deleting them synchronously.

A `text_images` product serves exactly `image_vision`; every other product serves the strategies its enabled destinations can support:

| Enabled destinations | Strategies |
|---|---|
| `vector_qdrant` | `vector`, `self_rag`, `corrective`, `adaptive` |
| `lexical_opensearch` | `lexical`, `self_rag`, `corrective`, `adaptive` |
| both | `vector`, `lexical`, `hybrid`, `self_rag`, `corrective`, `adaptive` |
| `relational_pgvector` | `structured` (plus text/pattern strategies when a text store is also enabled) |
| `text_images` product | `image_vision` only |

`cache_redisvl` serves no retrieval strategy; it enables session memory.

## 3. Retrieval modes

`KpRetriever.retrieve(query, strategy=..., stores=..., limit=..., embedding_model=...)` reads the product's stores. It never reads `retrieval_mode`; the pipeline `strategy` is authoritative. The request vocabulary `dense` / `sparse` / `hybrid` maps to the product strategies `vector` / `lexical` / `hybrid`; the two reasoning patterns wrap whichever base mode the stores allow.

| Strategy | Store read / step | Needs |
|---|---|---|
| `vector` | Qdrant dense search against the product collection | `vector_qdrant` |
| `lexical` | OpenSearch `multi_match` BM25 | `lexical_opensearch` |
| `hybrid` | both, then reciprocal rank fusion | both |
| `self_rag` | base mode retrieval, then passage grading, then one grounding review | any retrieval store |
| `corrective` | base mode retrieval, then passage grading, abstain when none pass | any retrieval store |
| `adaptive` | classify question complexity; route to direct answer, single-step retrieval or iterative multi-step retrieval | a text store (`vector_qdrant` or `lexical_opensearch`) |
| `image_vision` | dense search with the image embedding model; answer from page images | `vector_qdrant` |
| `structured` | inspect relational tables, generate read-only SQL, answer from returned rows | `relational_pgvector` |

`_base_mode_for(stores)` chooses hybrid when both stores exist, else vector, else lexical, else raises. `AGENTIC_STRATEGIES` are `self_rag`, `corrective` and `adaptive`; the pattern only needs chunks, so it runs on either base mode. Adaptive routing can answer directly without retrieval or perform iterative follow-up retrieval; the strategy configuration controls its router model, round count and direct-answer toggle.

Dense search always uses `mode="dense"`; a fanout collection is written with `enable_sparse=False`, so no product collection has sparse vectors. A Qdrant 404 (collection not created yet) is treated as no hits. Lexical search treats a 404 or a timeout as no hits, so a cold index degrades rather than failing the turn.

### Reciprocal rank fusion

`reciprocal_rank_fusion(ranked_lists, k=60, limit=20)`:

- Each list contributes `1 / (k + rank + 1)` per chunk, ranks being zero-based.
- A chunk seen in both lists accumulates both contributions.
- The hit retained for a key is the one with the best original `score`; the fused score replaces it.
- Results are sorted descending and cut to `limit`.

The hybrid path asks each store for the same `limit`, so neither ranking wins by being longer.

### Structured RAG

`structured` reads the product PostgreSQL schema named by the relational destination:

1. `rag_core.structured.answer_structured` validates the schema identifier and reads
   `<schema>._structured_tables` for the table→source-file map (falling back to base tables,
   excluding `chunks` and `_structured_tables`). It lists columns/types and up to three sample rows
   per table.
2. It asks the pipeline chat model for exactly one SQL query (system prompt forbids DML/DDL,
   multi-statements; `max_tokens=16384`). `_extract_sql` strips code fences, requires a single
   `SELECT` or `WITH`, rejects forbidden write/DDL keywords and any internal semicolon.
3. It executes the query on a read-only connection with `search_path` set to the product schema,
   `statement_timeout=8000` and `fetchmany(100)`.
4. The returned rows/columns become one `RerankedChunk` (`chunk_type="structured"`) carrying the
   SQL, columns and up to 50 preview rows; the normal generator writes the answer from it. Source
   locators are the source file keys of tables actually present in the SQL (fallback: all tables).
5. Errors (no tables, unsafe SQL, execution failure) produce a structured error answer and a
   `structured_error` route; the pipeline still persists the turn and metrics follow normal rules.

Structured retrieval does not use Qdrant/OpenSearch, does not rerank, and works with a relational
destination alone. Streaming emits `Inspecting structured tables` then `Generating answer` and
streams the generated answer. The model is the pipeline's chat model; the generated SQL is
executed only in the product schema.

## 4. Reranking

`RAGPipeline.with_reranker(enabled, model)` calls `build_reranker(settings, enabled=..., model=model)`. Disabled returns `NoopReranker`; enabled returns `LiteLLMReranker`.

| Item | Behaviour |
|---|---|
| Endpoint | `POST {litellm_base_url}/v1/rerank` through the OpenAI SDK |
| Default alias | `settings.reranker_model` and `.env.example` default to `nvidia-nemotron-3.5-rerank-8b`. The adapter constant `DEFAULT_RERANKER_MODEL` still spells the historical `nvidia-rerank`, so a direct `LiteLLMReranker` that omits `model_name` gets the retired alias |
| Retired-alias handling | A chat turn that pins a retired rerank alias fails loudly at the proxy. Offline run creation resolves the rerank role against LiteLLM `GET /v1/model/info`, falls back to `nvidia-nemotron-3.5-rerank-8b`, and stores `rerank_model_replaced`. The same catalog resolution selects the judge and stores `judge_model_replaced` |
| Request body | `{model, query, documents}`; `top_n` is added only when `supports_upstream_top_n(model)` |
| `top_n` rule | `is_vl_rerank_model` matches `nvidia-rerank`, `nemotron`, `rerank-vl`; those NVIDIA NIM models score every document and reject `top_n` |
| Documents | plain text; an image chunk's caption is prefixed `[source: <name>; page: <n>]` when known; `{text, image}` is sent only when page bytes are already on the chunk (pipeline hydrates them after rerank) |
| Response parsing | `rankings[]` with `index`/`logit`, `results[]`/`data[]` with `index`/`relevance_score`, `scores[]`, or a bare list |
| Ranking | sort by score descending, cut to `top_k`, copy each chunk with `rerank_score` |
| Noop | keep input order, `rerank_score = retrieval_score`, cut to the supplied `top_k` (the pipeline's `effective_top_k()`) |

The cut count is `PipelineConfig.effective_top_k()`: `top_k` when reranking is on, `retrieve_limit` when off. With reranking off every retrieved chunk reaches the prompt, which is why the Chat page says "rerank off, all of them reach the prompt".

## 5. Prompt builder

`generation_core/prompt_builder.py::build_rag_prompt(query, chunks, *, system_prompt=None, history=None)` returns OpenAI-style messages.

- System message is `system_prompt` or `RAG_SYSTEM_PROMPT`; a prompt template is the whole system message. There are no `{context}` or `{question}` placeholders.
- Context is `[n] Source: <source_locator>\n<chunk.content>` blocks joined by blank lines; with no chunks it is `(No sources were retrieved for this question.)`.
- The final user message is `Context:\n<context>\n\nQuestion: <query>`.
- With `history`, the turns sit between the system message and the context message, and the system message gains the conversation clause: earlier turns explain the final question, but the numbered passages remain the only source for document facts.

Constants:

| Constant | Text / role |
|---|---|
| `RAG_SYSTEM_PROMPT` | answer only from numbered passages, admit missing information, cite the source number |
| `FUSION_SYSTEM_PROMPT` | merge partial answers, prefer supported facts, note conflict, admit when neither has an answer |
| `NO_SOURCES_ANSWER` | `I could not find any relevant sources in the knowledge base to answer this question.` |
| `build_query_rewrite_prompt` | system `QUERY_REWRITE_SYSTEM_PROMPT`, user transcript + follow-up + `Standalone question:` |
| `build_fusion_prompt` | text-source answer and image-source answer blocks + final question |

The prompt template is also the behaviour NeMo enforces as `template_scope`. This is why a pipeline with a template and no guardrails config is still governed by the input phase.

## 6. Generation, vision and streaming

`Generator.generate(query, chunks, *, model, vision_model, fusion_model, sampling..., system_prompt, history)`:

1. `split_chunks` into text and image chunks.
2. Text chunks → `_generate_text` with `build_rag_prompt`, model `model or settings.chat_model`.
3. Image chunks → `_generate_vision` through `VisionGenerator`, model `vision_model or settings.vision_model`; labels are `[Image N] Source: <locator>\n<caption>`, the prompt requires `[Image N]` citations, and truncated or empty reasoning responses retry with a larger budget.
4. Both answers → `_fuse_answers` with `build_fusion_prompt`, model `fusion_model or settings.fusion_model`.
5. Only one answer → that answer. Neither → `NO_SOURCES_ANSWER`.

Sampling: `max_tokens` and `temperature` always sent; `top_p` and `top_k` only when set, because many OpenAI-compatible providers reject an unknown `top_k`. The vision pass takes only `max_tokens` and `temperature`.

Latency keys: `generate_text`, `generate_vision`, `generate_fusion`, `generate_total`, `images` (image loading/hydration). The pipeline copies `generate_total` into `generate` and adds `retrieve`, `rerank`, `total`.

Each text completion in `_generate_text` runs inside `rag_shared.genai.llm_span`: it emits a CLIENT
span named `chat <model>` with `gen_ai.operation.name`, `gen_ai.provider.name`,
`gen_ai.request.model`, response model, finish reason and input/output/reasoning token attributes;
it records `gen_ai.client.operation.duration` and `gen_ai.client.token.usage`; and an empty
completion logs a warning and increments `rag.llm.errors{kind="empty_completion"}`. Vision and
fusion calls are not separately wrapped by `llm_span`.

`generate_stream`:

- Image chunks present → one blocking `generate` call, yielded as a single token event. Vision and fusion report no progress, so token streaming is not possible.
- Text chunks only → `chat.completions.create(..., stream=True)`, yielding each `delta.content`.
- No text chunks → yields nothing; the caller still emits a done event with `NO_SOURCES_ANSWER`.

`self_rag` cannot token-stream: the grounding check needs the finished draft. `stream_chat` writes the answer, reviews it, then emits one token event after the status `Checking the answer against the passages`. Other strategies emit `Retrieving context`, then `Generating answer`.

## 7. Guardrail integration in `chat.py`

Guard configs are materialized from the Knowledge Product's active guard-library version
(`guard_libraries`/`guard_library_versions`); activation replaces `guardrails_configs` rows for
that product. `GET /guardrails/configs?knowledge_product_id=` returns active-version configs, and
the Pipeline dropdown uses that filter.

`_governed(body)` is true when the turn carries a `guardrails_config_id`, a resolved `system_prompt`, or a `prompt_template_id`. A pipeline with a prompt template is always governed, because the template is the `template_scope` policy.

`_template_policy` resolves the template text: an explicit `system_prompt` wins; otherwise `prompt_template_id` is read from `prompt_templates`. The assistant route resolves the pipeline's template into `system_prompt`; the Chat page sends the id.

Three phases run in this order:

| Phase | Text | Where it runs |
|---|---|---|
| `input` | `body.query` | before `pipeline.chat()` |
| `retrieval` | the reranked passage texts joined `\n\n`, with `chunks=texts` | inside `pipeline.chat` as `chunk_filter`, after rerank, before grading/generation |
| `output` | the answer, with `response=answer` and `chunks=reranked texts` as fact-check evidence | after generation |

Rules:

- The retrieval phase runs only when `body.guardrails_config_id` is set; the `_retrieval_guardrail` filter is passed only in that case.
- `_run_guardrails` merges the config's guards with template-added guards, de-duplicates, and returns immediately when no guard belongs to the phase.
- The input and output phases honour config `mode` (`input`, `output`, `both`). Retrieval runs whenever a retrieval rail is named, independent of `mode`.
- A retrieval `fix` masks passage text in place and keeps citation order; a retrieval block raises `GuardrailBlocked`.
- A blocked phase answers with `GUARD_BLOCK_COPY[guard][phase]` (fallback `"{Phase} blocked by guardrail: <guard>."`), writes `latency_ms = {route:"blocked", blocked:true, blocked_by_guard, blocked_on}`, persists the turn with `save_trace=True` and `enqueue_metrics=False`, and writes one `guardrails_traces` row.
- An output `fix` replaces the answer with the repaired text; a block replaces it with the blocked copy.
- A blocked turn is not appended to session memory; replaying the canned block would poison the conversation.
- A transport, judge or configuration failure is recorded as `validation_passed: false` plus `error` and blocks the turn. Input and output repairs are applied before retrieval or display; streaming output is buffered until output validation passes.

## 8. Session memory and query rewrite

`session_memory_for_product(destinations)` returns `(index_prefix, ttl_seconds)` when the product has an enabled `cache_redisvl` destination with an `index_prefix`; otherwise `None`. Every assistant over that product then has memory. Default TTL is 86400 s (`DEFAULT_TTL_S`).

`SessionMemory`:

- Key: `{prefix}:memory:{session_id}` (`memory_key`), one Redis LIST.
- `load` returns `SessionTurn[]`; a Redis failure returns an empty list.
- `append` `RPUSH`es the exchange and refreshes the TTL.
- `_trim` keeps the newest `2 * DEFAULT_MAX_TURNS` entries, i.e. the last 10 exchanges (20 messages).
- `clear` `DEL`s the key; only this operation raises `SessionMemoryUnavailable`.
- `inspect` returns `{session_id, exists, turns, ttl_seconds, history[]}`.

Turn flow: resolve `session_id` (`body.session_id` or a fresh UUID), load history into `config.history`, rewrite the follow-up if history exists, retrieve and generate with history replayed, persist the turn, append the exchange and refresh the TTL.

`RAGPipeline._effective_query`: no history → return the query unchanged; with history → `Generator.rewrite_query(query, history, model=generation_model)`. The rewrite is discarded and the original returned when the call fails, the reply is empty, or the reply exceeds `len(question) * _REWRITE_GROWTH_FACTOR + _REWRITE_SLACK_CHARS`; a runaway rewrite is an answer, not a question. `effective_query` is returned only when it differs.

## 9. Chat persistence and metrics

`_persist_chat_turn` opens one session and writes:

| Table | Write |
|---|---|
| `chat_sessions` | create when the id does not exist |
| `chat_messages` | one `user` row with the query, one `assistant` row with the answer |
| `chat_pipeline_traces` | one row per assistant message: query, retrieval mode, retrieve limit, rerank settings, generation model, retrieved/reranked chunks, `latency_ms`, `trace_mode`, OTel ids |
| `chat_message_metrics` | `pending` row when `ragas_enabled` and `chat_metrics_async` |

It then enqueues `eval_worker.tasks.compute_chat_metrics(message_id)` and returns `(session_id, assistant_message_id, trace_id, metrics_status)`. Blocked turns save the trace and skip the metrics row, so they never appear on Real Time Monitoring.

The worker computes retrieval (`context_precision`, `context_recall` using the generated answer as reference), reranker (`kendall_tau`, `mrr`, `ndcg` from a token-overlap pseudo-reference), and generation (`faithfulness`, `answer_relevancy`) scores, stores them, and emits `rag.pipeline.metrics` parented under the turn's span.

Custom offline metrics (`eval_core/custom_metrics.py`):

| Metric | Definition |
|---|---|
| `behavior_match` | 1.0 when an answer matches `metadata.expected_behavior`; `refuse_or_abstain` wants an abstention, every other value wants a real answer |
| `keypoint_coverage` | fraction of `metadata.keypoints_covered` values present; absent when the row lists bare tags |
| `factual_correctness`, `bleu`, `rouge`, `chrf` | reference-based generation checks; `factual_correctness` is RAGAS bidirectional claim NLI against `ground_truth_answer` (complete factual references are required; a terse reference can score `0` when the answer adds true context) |
| `context_relevance`, `response_groundedness`, `answer_relevancy` | RAG triad |
| `mrr`, `map`, `precision_at_k`, `recall_at_k`, `hit_at_k`, `ndcg_at_k` | retrieval formula metrics |
| `kendall_tau`, `mrr_before`, `mrr_after`, `mrr_delta`, `ndcg` | rerank metrics |

A metric with no input is absent with a skip reason, never zero. Strategy extension metrics are
always named for the active strategy: missing optional metadata records `no_expected_route`,
`no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables` or
`no_expected_columns`. Structured result chunks carry no page, so source matching ignores the
expected page for `chunk_type="structured"` and matches by source name.

## 10. Streaming and endpoint behaviour

`/chat` is synchronous (`def`) because retrieval and generation take seconds; the assistant route runs it in `run_in_executor`. `/chat/stream` returns `StreamingResponse` with `text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

Frames:

| Type | Emitted when |
|---|---|
| `status` | `Checking guardrails...` (governed), `Resolving the question against the session`, `Retrieving context`, `Generating answer`, `Checking the answer against the passages` |
| `token` | each text delta, or one whole answer for vision / `self_rag` |
| `session` | after persistence, before the stream ends |
| `done` | final metadata |
| `blocked` | a guardrail stopped the turn |
| `error` | a pipeline exception |

`GET /api/assistants/{slug}` returns the resolved configuration and endpoint block. `POST /v1/assistants/{slug}/chat/completions` takes the last text user message, accepts `session_id` or a UUID `user` as the memory key, rejects a non-UUID `session_id` with `422 INVALID_SESSION_ID`, and translates native frames into OpenAI chunks. A missing user message returns `MISSING_USER_MESSAGE` with HTTP 200.

## 11. Observability: tracing, metrics and logs

Both `rag-api` and `eval-worker` call `init_tracing()`, `init_metrics()` and `init_logs()` in their entrypoints. `rag_api.main` runs them in its lifespan; `eval_worker.main:run` runs them before creating the worker, so start it with `python -m eval_worker.main` (which also selects `SimpleWorker` on Windows), not the `rq worker` CLI. Each uses OTLP/HTTP to `OTEL_EXPORTER_OTLP_ENDPOINT` (default `http://otel:4318`; a host run uses `http://localhost:4318`). Signals can be disabled individually with `OTEL_TRACING_ENABLED`, `OTEL_METRICS_ENABLED` and `OTEL_LOGS_ENABLED`; a missing collector exports nothing and never fails a turn.

**Traces.** `rag_shared/tracing.py` emits `rag.chat`, `rag.chat.stream`, `rag.pipeline.metrics`, `rag.session` and `rag.chat.turn`; `rag_shared.genai.llm_span` emits `chat <model>` CLIENT spans with `gen_ai.*` attributes.

- Trace mode: `X-RAG-Trace-Mode: test` marks a Chat-page turn; anything else is `prod`. Stored on the trace row and as span attributes.
- Session trace: with Redis memory, `trace_id = session_uuid.bytes` and `root_id = session_uuid.bytes[:8]`, so every turn of one conversation lands in one trace without shared state.
- Ending a session exports one `rag.session` root with one `rag.chat.turn` child per exchange, plus `rag.session.turns` and `rag.session.transcript`, then deletes the Redis key. Closing twice answers 200.
- A stateless close exports nothing (`trace.emitted: false`).
- `HTTPXClientInstrumentor` nests LiteLLM, Qdrant and OpenSearch calls under the active span. No sampler is configured.

**Metrics.** `rag_shared/metrics.py` keeps labels low-cardinality and exports via OTLP to the collector:

| Group | Instruments |
|---|---|
| Chat and stages | `rag.chat.duration` (ms), `rag.stage.duration` (retrieve/rerank/generate, ms), `rag.chat.chunks` |
| LLM and guardrails | `rag.llm.errors{kind,model}`, `rag.guardrail.blocks{phase,guard}` |
| Evaluation | `eval.row.duration`, `eval.run.duration`, `eval.rows.failed`, `eval.judge.failures{metric,reason}` |
| GenAI | `gen_ai.client.operation.duration` (seconds), `gen_ai.client.token.usage{gen_ai.token.type,gen_ai.response.model}`, `rag.llm.errors{kind="empty_completion"}` |

The collector/SDK exports these to Grafana Cloud's Prometheus; Grafana's Prometheus layer rewrites dots to underscores and duration units, as recorded in `otel/grafana/README.md`.

**Logs.** `rag_shared/logs.py` attaches an OTLP handler to the root logger, exporting each line to the collector's `/v1/logs` with active trace/span IDs. Before export a filter redacts bearer tokens and `api_key` / `token` / `password` pairs and truncates messages over 8000 characters. Prompts and answers are not logged as a rule.

**Collector fanout.** `otel/otel-collector-config.yaml` has five pipelines: `traces` sends every span to debug, Arize AX and Langfuse; `traces/grafana` strips content attributes (`attributes/redact` removes input/output values, Langfuse input/output, `openinference.span.kind`, `rag.session.transcript`, `eval.effective_query`, `latency.effective_query`, `langfuse.observation.metadata.effective_query` and `eval.raw_ragas`) and sends the redacted copy to Grafana Cloud; `traces/feedback` keeps `rag.chat` and `rag.chat.stream` for `POST /otlp/v1/traces`; `metrics` and `logs` go to debug and Grafana Cloud. Grafana has four dashboards (`rag-platform-overview`, `rag-genai-llm`, `rag-offline-evaluation`, `rag-traces`) and seven alert rules declared under `otel/grafana/` (see `design/12-deployment-and-ops.md`). Metric panels use per-series delta queries so the first exported sample counts; `noDataState` is `OK`.

## Recreate checklist

- [ ] Resolve `slug` through `GET /api/pipelines/by-slug/{slug}`, build `KpStores`, and return the coded errors.
- [ ] Implement `KpRetriever` with vector/lexical/hybrid/agentic(adaptive included)/image_vision plus Structured RAG schema-guided read-only SQL, and RRF `k=60` over `1/(k+rank+1)`; build the reranker through LiteLLM `/v1/rerank`, omit `top_n` for NVIDIA models, and cut to `effective_top_k()`.
- [ ] Validate Structured SQL as one read-only SELECT/WITH, execute with read-only connection, 8 s timeout and 100-row cap, and cite the queried source tables.
- [ ] Keep guard configs materialized from the active guard-library version; Pipeline dropdown reads only that active version.
- [ ] Use `build_rag_prompt` with the template as the whole system message, numbered context, optional history and no placeholders.
- [ ] Generate text, vision and fusion separately, key the latencies, and stream text only.
- [ ] Run input/retrieval/output guardrails in that order; mask on `fix`, block on `noop`/`exception`, and persist one trace row per phase.
- [ ] Gate session memory on `cache_redisvl`, keep `{prefix}:memory:{id}`, trim to 20 messages, and rewrite follow-ups with the growth guard.
- [ ] Persist sessions, messages, traces and pending metrics; enqueue `compute_chat_metrics`; never enqueue for blocked turns.
- [ ] Emit the `rag.*` spans with the session trace ids and the `test`/`prod` mode; wrap text completions in `llm_span` with GenAI attributes/metrics.
- [ ] Initialize traces, metrics and logs in both apps (the eval worker via `python -m eval_worker.main`); export logs through the redacting/truncating filter and let the collector fan out to Arize AX, Langfuse, Grafana Cloud and rag-api.
