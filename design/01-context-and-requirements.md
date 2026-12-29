# 01 — Context, Goals and Requirements

Purpose: fix what the platform must do, for whom, and under which constraints, so every later
decision can be traced back to a requirement.

## 1. Product goals

`new-multi-rag` is a self-hosted RAG platform that takes documents from external sources to
grounded chat answers, and proves the quality of both halves. Two projects split that job:

| Goal | Owner | Measure |
|---|---|---|
| Ingest any document source into a queryable Knowledge Product | ingestion manager | A source syncs, parses, chunks and writes all enabled destinations |
| Answer questions with citations, streaming and guardrails | retrieval manager | A chat turn returns an answer grounded in retrieved passages |
| Evaluate retrieval, generation and guardrails objectively | retrieval manager | Offline runs with per-stage metrics, explicit coverage, gold-passage context checks and a pre-run coverage preview |
| Keep datasets, evaluation and guardrails reproducible | both | Every run stores its config, dataset and per-row results |
| Run on a developer laptop, no cloud dependency beyond the model proxy | both | Host processes + local containers |

## 2. Stakeholders

| Stakeholder | Concern |
|---|---|
| Platform engineer | Runs the stack, migrates the databases, debugs stores |
| RAG author | Creates pipelines, prompt templates, guardrail configs |
| Data owner | Owns sources, profiles and Knowledge Products |
| Evaluator | Builds datasets, runs offline and guard evaluations, reads coverage |
| Reviewer / auditor | Reads traces, guardrail decisions and stored runs |
| Integrator | Calls the assistant endpoints from another application |

## 3. Quality goals

| Quality | Scenario |
|---|---|
| Grounding | An answer cites the passages it used; an unsupported answer can be blocked by the fact rail |
| Isolation | Two Knowledge Products never share a vector collection, index or relational schema |
| Reproducibility | A run stores its config, seed, dataset and per-row scores; the same input reproduces the sample. Judge and rerank aliases are resolved against LiteLLM and any replacement is stored on the run |
| Honesty | A metric without input is absent with a reason; coverage is reported per stage. A failed judge call is recorded (`judge_timeout`/`judge_error`) and counted in `judge_failures` / `judge_error_rate`, never hidden |
| Operability | One command starts dependencies; each app process has its own port and log; metrics and logs export beside traces |
| Extensibility | A new destination, chunk strategy, guard or metric is additive, not a rewrite |
| Observability | Traces, metrics and logs reach Grafana Cloud (Grafana traces are redacted); full traces reach Arize AX and Langfuse; four dashboards and seven alert rules live under `otel/grafana/` |

## 4. Constraints

| Constraint | Consequence |
|---|---|
| LiteLLM is the only model gateway; the proxy's model list is the authority | Model names in code are proxy names; an EOL model fails loudly in chat (410/400). Offline evaluation resolves judge/rerank roles against `GET /v1/model/info` and stores the replacement name on the run |
| The embedding model is fixed per collection dimension (2048 today) | A 4096-dimension model needs a rebuilt collection. Code defaults and `.env.example` use `nvidia-embed-nemo3.5-1B-multimodal`; a local `.env` can still override with a retired alias |
| Live defaults are `og-muse-ember-1.1` (chat/judge/fusion), `og-muse-ember-1.1-vision` (vision) and `nvidia-nemotron-3.5-rerank-8b` (rerank) | Older aliases such as `nvidia-rerank` and `nvidia-embed-textonly` are retired; a pipeline must name a live model or disable rerank |
| The corpus and datasets share one MinIO deployment | Dataset files go to `dataset-fabric`, never to a source bucket |
| Windows is a supported dev host | The eval worker entrypoint selects `SimpleWorker`; the scraper worker CLI uses `--worker-class rq.worker.SimpleWorker`; `npx vite` must be run through `node` |
| Single Postgres pair, single Redis, single Qdrant | No multi-tenant row-level isolation beyond per-product names |
| Python 3.12 for retrieval, 3.11+ for ingestion | Two venvs or one workspace per project; never share site-packages |

## 5. System context (C4 level 1)

```
                ┌──────────────────────────┐
  browser ─────▶│ ingestion frontend :5173 │──▶ ingestion API :8007
                └──────────────────────────┘         │
                                                     ├──▶ MinIO (source buckets, _pages/)
                                                     ├──▶ Postgres (sources, files, profiles, products)
                                                     ├──▶ Qdrant / OpenSearch / Postgres schema (per product)
                                                     └──▶ LiteLLM :4000 (embeddings)

                ┌──────────────────────────┐
  browser ─────▶│ retrieval frontend :5174 │──▶ retrieval API :8001 ──▶ ingestion API :8007 (resolve, proxy)
                └──────────────────────────┘         │                  └─▶ Postgres (ingestion DB, read)
                                                     ├──▶ Qdrant / OpenSearch / Postgres schema (read)
                                                     ├──▶ LiteLLM :4000 (chat, embeddings, rerank)
                                                     ├──▶ guardrails :18000 (rails)
                                                     ├──▶ Redis (sessions, eval queue)
                                                     └──▶ OTel collector :4318 → traces: Arize AX / Langfuse / Grafana Cloud (redacted),
                                                          metrics+logs: Grafana Cloud; feedback spans → rag-api /otlp/v1/traces
```

External systems: document providers (Google Drive, S3, Azure Blob via NiFi; manual uploads),
LiteLLM and its upstream providers, the guardrails service, the observability backends.

## 6. Functional requirements

### Ingestion

- ING-1 Define a source: connector (NiFi-backed) or manual upload bucket.
- ING-2 Poll it live (3 s) or on a schedule in seconds or minutes.
- ING-3 Parse PDF, DOCX, CSV, JSON, Markdown, text; render page images when the profile asks.
- ING-4 Chunk with one of eight strategies, configured per profile.
- ING-5 Embed text or page images with the profile's models, batched, one dimension per product.
- ING-6 Write every enabled destination: Qdrant, OpenSearch, Postgres pgvector, Redis cache.
- ING-7 Detect changes by ETag and size; purge changed or deleted files from every destination.
- ING-8 Apply a profile to a product, purging destinations when chunking, modality or models change.
- ING-9 Expose a read-only inspector per destination.
- ING-10 Load structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) into
  the product's relational schema as queryable tables beside `chunks`, and purge their tables
  when the source file changes or is removed.

### Retrieval and chat

- RET-1 Resolve an assistant by slug to a Knowledge Product and its stores.
- RET-2 Retrieve in dense, sparse or hybrid mode; fuse with reciprocal rank fusion.
- RET-3 Optionally rerank to a top-k.
- RET-4 Answer with a prompt template, streaming, with citations; support vision chunks.
- RET-5 Keep session memory when the product has a Redis destination; rewrite follow-ups.
- RET-6 Expose OpenAI-compatible chat completions.
- RET-7 Support `adaptive` routing (direct answer, single-step, iterative) and `structured`
  text-to-SQL over the product's relational tables with a read-only generated query.

### Guardrails

- GRD-1 Configure a guard list, mode and per-guard settings including `on_fail`.
- GRD-2 Run input, retrieval and output rails on every turn; record a trace per phase.
- GRD-3 Evaluate a config against a golden dataset in service mode (/validate) or pipeline mode
  (the real assistant chat route); the page's Both choice issues two sequential runs.
- GRD-4 Maintain guard configs in a Git-backed library per Knowledge Product with editable
  versions; only the active version is materialized for chat and shown in the Pipeline dropdown.

### Datasets and evaluation

- EVL-1 Import datasets (CSV/JSON/JSONL), generate them (synthetic, validator), or use the golden set
  and preview what the rows can score before a run starts; maintain one Core profile and
  pipeline-linked strategy profiles per Knowledge Product.
- EVL-2 Score retrieval, rerank, judge-free context metrics against gold passages, LLM-judge
  generation metrics, custom checks and latency per row; aggregate with coverage, standard error and
  a 95% interval.
- EVL-3 Report undefined metrics as absent with a reason, including judge failures and explicit
  `no_expected_*` strategy metadata skips; never zero. Strategy checks stay visible in the UI for
  every run, with `Partial · reason` for partial rows and `not_recorded` for legacy records.
- EVL-4 Replay multi-turn rows; score the final answer plus conversation-level metrics
  (`conversation_completeness`, `conversation_relevancy`, `knowledge_retention`) over the generated transcript.
- EVL-5 Verify each guardrail rail independently, per config, in service and pipeline modes.
- EVL-6 Sample the pipeline's Core profile and linked strategy profile together in one paired run,
  recording each row's `benchmark_scope` (`core` / `strategy`); filter Core and strategy profiles by
  the selected Synthetic/Manual source and pipeline Knowledge Product, show every strategy profile
  linked to the pipeline, and clamp the requested row count to the smaller dataset before sampling.
  If a pipeline/profile/source change leaves the chosen kind unavailable while the other kind is
  available, the page automatically selects the available kind (single-turn preferred).
- EVL-7 Scope Dataset Validator traces by profile type: a Core profile covers every pipeline of
  its Knowledge Product and a strategy profile covers only its linked pipeline; both single-turn
  and multi-turn kinds always render, an active version with no datasets is editable, and the first
  valid trace append creates the missing kind's dataset. Conversation detail requires `kind` and
  scopes `added` to that kind's dataset. Preview, row edits and dataset deletion use the
  profile/version scope (optional Fabric profile link); deleting a version-scoped dataset refreshes
  that version's row count. Row editing exposes optional strategy check metadata
  (`expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`,
  `expected_columns`).
- EVL-8 Match the live pipeline path in offline runs: `image_vision` uses the product's
  `image_embedding_model`, pipeline `model_settings` are pinned, structured result chunks match
  paged sources by name, and synthetic structured profiles require a structured source file.

### Operations

- OPS-1 One command for dependencies; one process per app component.
- OPS-2 Migrations for both databases, idempotent at boot.
- OPS-3 Traces, metrics and logs exported over OTLP; Grafana dashboards and alert rules are
  versioned in `otel/grafana/` and applied through its API script.

## 7. Out of scope

- Multi-tenant authentication and per-user authorisation. The deployment trusts its network.
- Horizontal scaling of the workers beyond "run more workers" (except the single-eval-worker rule).
- Cloud-managed vector stores; the platform reads Qdrant and OpenSearch directly.
- Fine-tuning or hosting models. LiteLLM fronts everything.

## 8. Glossary

| Term | Meaning |
|---|---|
| Knowledge Product (KP) | The unit that owns sources, destinations, pipelines and stores |
| Pipeline / assistant | A chat configuration for one KP, addressable by `slug` |
| Ingestion Profile | A reusable bundle of chunking, modality and embedding settings plus destinations |
| Destination | One of the four store types a profile enables |
| Golden dataset | A set of questions with reference answers, expected sources and optional gold passages |
| Reference contexts | The row's gold passages (`golden_dataset_items.reference_contexts`) scored by the judge-free `nonllm_context_*` pair |
| Core / strategy profile | A shared benchmark for a Knowledge Product, or a profile linked to one of its pipelines |
| Prompt / guard library | A per-Knowledge-Product Git repository whose numbered versions hold templates or guard configs and whose active version is materialized at runtime |
| Structured RAG | Schema-guided, read-only SQL over tables loaded from structured source files |
| Rail | One guardrail check in a phase |
| Run | One evaluation execution with stored config, rows and aggregate |

## Recreate checklist

- [ ] Both services and their ports exist and answer `/health`.
- [ ] A source sync reaches all four destination types, and structured files become tables with `_structured_tables` metadata.
- [ ] A chat turn returns a grounded answer with sources; the strategy set covers vector, lexical, hybrid, self-reflective, corrective, adaptive, image-vision and structured.
- [ ] Guard and prompt libraries activate a version and materialize the active rows; Pipeline dropdowns read only the active versions.
- [ ] An offline run reports per-stage metrics with coverage.
- [ ] A dataset with `reference_contexts` scores `nonllm_context_recall` / `nonllm_context_precision`, and the coverage preview names every unscoreable family before a run.
- [ ] A guard evaluation run executes in service and pipeline modes.
- [ ] The collector fans traces to Arize AX/Langfuse, a redacted copy to Grafana Cloud, and metrics/logs to Grafana Cloud; `otel/grafana/apply.py --dry-run` validates the four dashboards and seven alert rules.
- [ ] Every model call goes through LiteLLM.
- [ ] The invariants in `design/README.md` hold.
