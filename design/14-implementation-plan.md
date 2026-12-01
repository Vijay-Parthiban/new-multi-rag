# 14 — Implementation Plan and Current Status

Purpose: the order in which to build the platform, what to write in each step, how to prove it, and
how far the existing implementation has got.

Status legend: **Done** (built and verified), **Partial** (built with a known limitation), **Open**.

## M0 — Foundations

| Task | Evidence file |
|---|---|
| Repo split: two projects + shared libs + guardrails service + otel + golden | `README.md`, `scripts/dev.sh` |
| Compose for Postgres, Redis, Qdrant, MinIO, OpenSearch, OTel, guardrails | `rag-ingestion-manager/docker-compose.yaml` |
| Settings per backend; env files `.env`, `.env.local`, `.env.guardrails` | `libs/shared/src/rag_shared/config.py`, `src/shared/config/settings.py` |
| Alembic for both databases; boot-time migrate scripts | `rag-db-migrate`, `ingestion-db-migrate` |

**Acceptance:** `./scripts/dev.sh status` reports every port; both migrations reach head.
**Status:** Done.

## M1 — Ingestion core

| Task | Evidence file |
|---|---|
| Source CRUD, connector catalogue, manual buckets | `apps/api/routes/sources.py` |
| Polling: live 3 s or schedule in seconds/minutes | `apps/worker`, APScheduler |
| File and directory APIs | `routes/files.py`, `routes/directories.py` |
| Page parsing (PDF, DOCX, CSV, JSON, MD, TXT) | `src/ingestion_service/core/page_yielder.py` |
| Chunked upload API (kept, no UI caller) | `routes/uploads.py` |

**Acceptance:** a manual source syncs a PDF, a DOCX and a CSV into files.
**Status:** Done.

## M2 — Chunking, profiles, fanout

| Task | Evidence file |
|---|---|
| Eight chunk strategies with `chunk_config` | strategy modules, `GET /api/ingestion-profiles/chunk-strategies` |
| Modality `text` and `text_images` (150 dpi pages under `_pages/`) | `universal_fanout.py` |
| Embedding batching (256) and dimension derivation | `platform_common/embeddings/dense.py` |
| Four destinations, per-file isolation | `universal_fanout.py`, `knowledge_destination_schemas.py` |
| Purge on change/delete | purge helpers |

**Acceptance:** one file lands in all enabled stores; changing it purges the old records.
**Status:** Done; embeddings now `nvidia-embed-nemo3.5-1B-multimodal` (2048).

## M3 — Knowledge Products and pipelines

| Task | Evidence file |
|---|---|
| Product CRUD, sources, destinations, files, inspectors | `routes/knowledge_products.py` |
| Ingestion profiles with fingerprint and Apply Profile | `routes/ingestion_profiles.py` |
| Pipeline records with slug, retrieval settings, chat model | `routes/pipelines.py` |
| Sync lock per product | `sync_knowledge_product` |

**Acceptance:** Apply Profile after a model change purges and re-syncs; two products never share a
store.
**Status:** Done.

## M4 — Retrieval core

| Task | Evidence file |
|---|---|
| Dense, sparse and hybrid retrieval with RRF | `libs/vector-core`, `libs/retrieval-core` |
| Reranker adapter (optional) | `libs/reranker-core` |
| Generation, streaming, vision, fusion | `libs/generation-core` |
| `/search`, `/retrieve`, `/rerank`, `/generate` | `routes/*.py` |

**Acceptance:** a query returns ranked passages; rerank off by default; a stream emits deltas.
**Status:** Done; rerank is unusable until a live model replaces the EOL `nvidia-rerank`.

## M5 — Chat and assistants

| Task | Evidence file |
|---|---|
| Assistant resolution by slug | `routes/assistants.py` |
| Chat route with guardrail phases, persistence, metrics enqueue | `routes/chat.py` |
| Session memory and query rewrite | `PipelineConfig.session_memory*`, Redis |
| OpenAI-compatible endpoint | `/v1/assistants/{slug}/chat/completions` |
| Chat page | `frontend/src/pages/ChatPage.tsx` |

**Acceptance:** a turn returns an answer with sources; a follow-up resolves its pronouns; a session
survives a restart when Redis memory is enabled.
**Status:** Done.

## M6 — Prompts

| Task | Evidence file |
|---|---|
| Prompt library and templates | `routes/prompts.py`, `routes/prompt_templates.py` |
| Template as guardrail policy input | `template_guardrails` |

**Acceptance:** a pipeline resolves its template; the template rail sees it.
**Status:** Done.

## M7 — Observability and monitoring

| Task | Evidence file |
|---|---|
| OTel spans per turn and per stage | `libs/shared/tracing.py` |
| Collector to Phoenix and Langfuse | `otel/` |
| Chat metrics worker (RAGAS triad) | `tasks.compute_chat_metrics` |
| Monitoring page and trace detail | `pages/...Monitoring`, `Trace` routes |

**Acceptance:** a turn appears in both backends; metrics land on the message trace.
**Status:** Done.

## M8 — Guardrails

| Task | Evidence file |
|---|---|
| Guardrails service catalog and `/validate` | `guardrails-service/server.py`, `config.py`, `nemo.py` |
| Config CRUD, traces, stats | `routes/guardrails.py` |
| Config and Traces pages | `GuardrailsConfigPage`, `GuardrailsTracesPage` |
| `on_fail` honoured by `check_blocked` | `rag_shared/guardrails_client.py` |

**Acceptance:** a config blocks, repairs and reports as configured; every phase writes a trace.
**Status:** Done.

## M9 — Datasets

| Task | Evidence file |
|---|---|
| Golden dataset schema (CSV/JSON/JSONL aliases, `turns`) | `eval_core/dataset_schema.py` |
| Uploaded datasets: profiles, versions, storage | `routes/uploaded_datasets.py` |
| Dataset validator: conversations, rows, output datasets | `routes/dataset_validator.py` |
| Synthetic datasets: evolutions, single/multi, quality fields | `routes/synthetic_datasets.py`, `eval_core/synthesis.py` |
| Pages: uploaded, synthetic, validator | `pages/*` |

**Acceptance:** each source produces a dataset the Offline Evaluation page can select; rows follow
the canonical schema; files land in `dataset-fabric`.
**Status:** Done; `reference_context` is stored but not scored.

## M10 — Offline evaluation

| Task | Evidence file |
|---|---|
| Run creation, queue, worker loop | `routes/evaluate.py`, `tasks.run_evaluation` |
| Metric blocks and skip reasons | `eval_core/runner.py` |
| Aggregate with coverage and percentiles | `eval_core/aggregate*` |
| Judge wave, concurrency, timeouts | `eval_core/ragas_client.py`, `run_config` |
| Evaluation pages and run detail | `GoldenEvaluationsPage`, `EvalRunDetailPage` |

**Acceptance:** a run reports retrieval, rerank, judge and latency blocks; undefined metrics are
absent with reasons; a multi-turn row replays its turns.
**Status:** Done; metric set as in `design/10-evaluation-spec.md`.

## M11 — Guard evaluation

| Task | Evidence file |
|---|---|
| `mode` and `pipeline_slug` on runs (migration 016) | `models/guardrails.py`, `routes/guardrails_evaluate.py` |
| Worker task, service and pipeline scorers | `tasks.run_guardrails_evaluation`, `eval_core/guardrails_runner.py` |
| Trace lookup by query and run start | `repositories/guardrails_repository.py` |
| Detection metrics, unverified flags, rail skip | `guardrails_runner.py` |
| Rail matrix dataset | `golden/guardrails_rail_matrix.json` |
| Evaluation page with mode picker and polling | `GuardrailsEvaluationPage.tsx` |

**Acceptance:** service run per rail; pipeline run reads traces; a rail absent from the config is
skipped; a rail behind an earlier block is unverified.
**Status:** Done; pipeline mode depends on the chat path being healthy (model quota, embeddings).

## M12 — Hardening and documentation

| Task | Evidence file |
|---|---|
| Docs: `vijay-docs/` per page, `design/` SDD set | both folders |
| Tests: unit suites, typecheck, smoke scripts | `tests/`, `npx tsc -b` |
| Known baselines documented | `design/13-testing-and-acceptance.md` |

**Status:** Done for the current scope.

## Known gaps carried into the next iteration

1. `reference_context` is parsed and stored but never scored; the judge path uses only the reference
   answer.
2. Synthetic rows name one source file and no page, so retrieval precision is pessimistic.
3. Multi-turn rows score the final answer only; no conversational metric.
4. No confidence intervals on judge metrics with small row counts.
5. Rerank is unavailable until a live model replaces the EOL one.
6. Guardrails LLM rails depend on the shared proxy; a provider quota failure fails rails open.

## Order to rebuild in a new environment

1. M0 (infra) → 2. M1 → 3. M2 → 4. M3 → 5. M4 → 6. M5 → 7. M6 → 8. M7 → 9. M8 → 10. M9 →
11. M10 → 12. M11 → 13. M12.

Each milestone ends with its acceptance check from this file and the matching section of
`design/13-testing-and-acceptance.md`.

## Recreate checklist

- [ ] Milestones completed in the order above.
- [ ] Every acceptance check run, not assumed.
- [ ] Migration heads: ingestion `019`, retrieval `016`.
- [ ] One `eval` worker.
- [ ] Known gaps listed and reproduced before they are "fixed".
