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
| Evaluate retrieval, generation and guardrails objectively | retrieval manager | Offline runs with per-stage metrics and explicit coverage |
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
| Reproducibility | A run stores its config, seed, dataset and per-row scores; the same input reproduces the sample |
| Honesty | A metric without input is absent with a reason; coverage is reported per stage |
| Operability | One command starts dependencies; each app process has its own port and log |
| Extensibility | A new destination, chunk strategy, guard or metric is additive, not a rewrite |

## 4. Constraints

| Constraint | Consequence |
|---|---|
| LiteLLM is the only model gateway; the proxy's model list is the authority | Model names in code are proxy names; an EOL model fails loudly (410/400) |
| The embedding model is fixed per collection dimension (2048 today) | A 4096-dimension model needs a rebuilt collection |
| `nvidia-rerank` is end of life | Rerank must be disabled per pipeline or pointed at a live model |
| The corpus and datasets share one MinIO deployment | Dataset files go to `dataset-fabric`, never to a source bucket |
| Windows is a supported dev host | RQ workers need `SimpleWorker`; `npx vite` must be run through `node` |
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
                                                     └──▶ OTel collector :4318 → Phoenix / Langfuse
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

### Retrieval and chat

- RET-1 Resolve an assistant by slug to a Knowledge Product and its stores.
- RET-2 Retrieve in dense, sparse or hybrid mode; fuse with reciprocal rank fusion.
- RET-3 Optionally rerank to a top-k.
- RET-4 Answer with a prompt template, streaming, with citations; support vision chunks.
- RET-5 Keep session memory when the product has a Redis destination; rewrite follow-ups.
- RET-6 Expose OpenAI-compatible chat completions.

### Guardrails

- GRD-1 Configure a guard list, mode and per-guard settings including `on_fail`.
- GRD-2 Run input, retrieval and output rails on every turn; record a trace per phase.
- GRD-3 Evaluate a config against a golden dataset in service or pipeline mode.

### Datasets and evaluation

- EVL-1 Import datasets (CSV/JSON/JSONL), generate them (synthetic, validator), or use the golden set.
- EVL-2 Score retrieval, rerank, generation and latency per row; aggregate with coverage.
- EVL-3 Report undefined metrics as absent with a reason.
- EVL-4 Replay multi-turn rows and score the final answer.
- EVL-5 Verify each guardrail rail independently, per config.

### Operations

- OPS-1 One command for dependencies; one process per app component.
- OPS-2 Migrations for both databases, idempotent at boot.
- OPS-3 Traces and metrics exported over OTLP.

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
| Golden dataset | A set of questions with reference answers and expected sources |
| Rail | One guardrail check in a phase |
| Run | One evaluation execution with stored config, rows and aggregate |

## Recreate checklist

- [ ] Both services and their ports exist and answer `/health`.
- [ ] A source sync reaches all four destination types.
- [ ] A chat turn returns a grounded answer with sources.
- [ ] An offline run reports per-stage metrics with coverage.
- [ ] A guard evaluation run executes in service and pipeline modes.
- [ ] Every model call goes through LiteLLM.
- [ ] The invariants in `design/README.md` hold.
