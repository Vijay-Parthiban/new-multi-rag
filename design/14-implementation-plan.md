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
| Structured file loading into product tables and table purge (SQL, CSV, Excel, Parquet, JSON, XML) | `core/structured_loader.py`, migration `021`, `tests/unit/test_structured.py` |

**Acceptance:** one file lands in all enabled stores; changing it purges the old records.
**Status:** Done; embeddings now `nvidia-embed-nemo3.5-1B-multimodal` (2048).

## M3 — Knowledge Products and pipelines

| Task | Evidence file |
|---|---|
| Product CRUD, sources, destinations, files, inspectors | `routes/knowledge_products.py` |
| Ingestion profiles with fingerprint and Apply Profile | `routes/ingestion_profiles.py` |
| Pipeline records with slug, retrieval settings, chat model, `strategy_config` and adaptive/structured strategy enum values | `routes/pipelines.py`, migrations `020`/`021` |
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
| Adaptive routing (`adaptive`) and Structured RAG read-only SQL (`structured`) | `libs/rag-core/src/rag_core/adaptive.py`, `libs/rag-core/src/rag_core/structured.py` |
| `/search`, `/retrieve`, `/rerank`, `/generate` | `routes/*.py` |

**Acceptance:** a query returns ranked passages; reranking is enabled by default on the live
`nvidia-nemotron-3.5-rerank-8b` alias (a pipeline can disable it); a stream emits deltas.
**Status:** Done; the live rerank default replaced the retired `nvidia-rerank`, and offline run
creation resolves/records retired aliases.
2026-12-24 UI verification: `Structured RAG Local` answered `699.93 USD` from `csv_orders.csv`;
the Create Pipeline dialog offers only `Structured RAG` for `Structured RAG KP`.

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
| Prompt library and templates | `routes/prompt_libraries.py`, `routes/prompt_templates.py`, `prompt_git.py` |
| Template as guardrail policy input | `template_guardrails` |

**Acceptance:** a pipeline resolves its template; the template rail sees it.
**Status:** Done.

## M7 — Observability and monitoring

| Task | Evidence file |
|---|---|
| OTel spans per turn/stage and GenAI client spans | `libs/shared/tracing.py`, `libs/shared/genai.py` |
| OTLP metrics, logs and collector fanout | `libs/shared/metrics.py`, `libs/shared/logs.py`, `eval_worker/main.py`, `otel/otel-collector-config.yaml` (Arize AX, Langfuse, Grafana Cloud redacted traces, metrics/logs, feedback) |
| Chat metrics worker (RAGAS triad) | `tasks.compute_chat_metrics` |
| Monitoring page, trace detail, Grafana provisioning | `pages/...Monitoring`, `otel/grafana/apply.py`, `otel/grafana/dashboards/`, `otel/grafana/alerts/rules.json` |

**Acceptance:** a turn appears in Arize AX and Langfuse and (redacted) in Grafana Cloud; metrics and logs reach Grafana; the four dashboards (`rag-platform-overview`, `rag-genai-llm`, `rag-offline-evaluation`, `rag-traces`) and seven alert rules apply through `apply.py`.
**Status:** Done; Grafana dashboards and alerts were applied through the service-account token; the collector routes traces, a redacted trace copy, metrics and logs to their backends. The eval worker entrypoint initializes tracing/metrics/logs and selects `SimpleWorker` on Windows; Phoenix Cloud is retired.

## M8 — Guardrails

| Task | Evidence file |
|---|---|
| Guardrails service catalog and `/validate` | `guardrails-service/server.py`, `config.py`, `nemo.py` |
| Git-backed guard config libraries (versions, diff, active materialization) | `routes/guard_libraries.py`, `models/guard_library.py`, migration `020`, `GuardrailsConfigPage.tsx` |
| Config CRUD (shared judge dropdown), traces, stats | `routes/guardrails.py`, `GuardrailsConfigPage.tsx` |
| Config and Traces pages | `GuardrailsConfigPage`, `GuardrailsTracesPage` |
| `on_fail` honoured by `check_blocked` | `rag_shared/guardrails_client.py` |

**Acceptance:** a config blocks, repairs and reports as configured; every phase writes a trace.
**Status:** Done.

## M9 — Datasets

| Task | Evidence file |
|---|---|
| Golden dataset schema (CSV/JSON/JSONL aliases, `turns`) | `eval_core/dataset_schema.py` |
| Uploaded datasets: profiles, versions, storage | `routes/uploaded_datasets.py` |
| Dataset validator: conversations, rows, output datasets; profile/version preview/edit scope | `routes/dataset_validator.py`, `routes/dataset_profiles.py` |
| Validator profile scoping: Core covers all KP pipelines, strategy linked pipeline, source filter filters both; multi-slug conversation repository | `dataset_validator.py::_profile_pipeline_slugs`, `conversation_turn_repository.py`, `DatasetValidatorPage.tsx` |
| Validator missing-kind/zero-dataset UI, kind-scoped `added`, version-scoped dataset delete + row-count refresh | `DatasetValidatorPage.tsx` (both kinds always shown, `Edit dataset` enabled for active zero-dataset version), `dataset_validator.py::get_conversation` (`kind` required), `dataset_profiles.py::delete_dataset`, `tests/unit/test_dataset_validator.py`, `tests/unit/test_dataset_fabric.py` |
| Synthetic datasets: evolutions, single/multi, quality fields, Core/strategy profiles and strategy presets, structured-source guard, dynamic per-context scaling | `routes/synthetic_datasets.py`, `eval_core/synthesis.py`, `eval_core/synthesis_constants.py`, `eval_core/synthesis_strategy.py`, migration `019` |
| Pages: uploaded, synthetic, validator | `pages/*` |

**Acceptance:** each source produces a dataset the Offline Evaluation page can select; rows follow
the canonical schema with `reference_contexts`; files land in `dataset-fabric`.
**Status:** Done; every producer populates `reference_contexts` (migration `017`), synthetic regeneration is copy-on-write, the Dataset Validator enriches rows from the graded turn's trace, its Core/strategy profile scoping and profile/version-scoped preview/edit were verified on 2026-12-28, and the row editor exposes optional strategy check metadata. On 2026-12-29 the validator was verified to render both kinds and enter an active version with zero datasets, create a missing kind from the first trace append, require `kind` on conversation detail with kind-scoped `added`, and delete a trace-created dataset through the profile/version scope while refreshing the version row count. Synthetic generation enforces the hard filtration threshold, low-information chunk drop and single-turn validity filter, uses a dedicated `structured` preset with `NO_STRUCTURED_FILES` guards, exposes `reference_contexts`, and raises the effective per-context golden request when contexts are fewer than the row target.

## M10 — Offline evaluation

| Task | Evidence file |
|---|---|
| Run creation with LiteLLM model-role resolution, queue, worker loop | `routes/evaluate.py`, `eval_core/model_catalog.py`, `tasks.run_evaluation` |
| Metric blocks and skip reasons (incl. judge failures) | `eval_core/runner.py`, `ragas_client.py` |
| Judge-free context metrics on `reference_contexts` | `eval_core/ragas_client.py` (`nonllm_context_*`), migration `017` |
| Coverage preview API + UI card | `eval_core/coverage.py`, `GET /evaluate/datasets/{id}/coverage`, `GoldenEvaluationsPage.tsx` |
| Aggregate with coverage, percentiles, standard error/95% CI, judge health | `repositories/evaluation_repository.py` |
| Judge wave, concurrency default 4, timeouts | `eval_core/ragas_client.py`, `run_config` (`eval_row_concurrency=4`) |
| Evaluation pages, run detail, compare and leaderboard | `GoldenEvaluationsPage`, `EvalRunDetailPage`, `LeaderboardPage` |
| Evaluation tiers, deep diagnostics, prompt-template pinning and conversation metrics | `routes/evaluate.py`, `eval_worker/tasks.py`, `eval_core/runner.py`, `eval_core/ragas_client.py` |
| Profile/source filtering, paired row clamping and full metrics/row UI verified | `GoldenEvaluationsPage.tsx` (`effectiveRows` → `sample_size`), `EvalRunDetailPage.tsx` |
| Strategy-specific metrics/skips and strategy checks UI | `eval_core/strategy_metrics.py`, `EvalRunDetailPage.tsx`, `GoldenEvaluationsPage.tsx`, `LeaderboardPage.tsx` |
| Strategy execution parity: structured source matching, image-vision embedding model and pipeline sampling | `eval_core/source_match.py`, `routes/evaluate.py`, `tasks.py`, `GoldenEvaluationsPage.tsx` |
| Dataset-kind auto-fallback and coverage/factual-correctness UI behavior | `GoldenEvaluationsPage.tsx` (switch to an available kind when the selected kind disappears; coverage lines/warnings), `eval_core/coverage.py`, `eval_core/ragas_client.py` (strict bidirectional claim NLI) |

**Acceptance:** a run reports retrieval, rerank, judge, judge-free context and latency blocks; undefined metrics are absent with reasons (including `no_reference_contexts`, `judge_timeout`, `judge_error`); the aggregate carries `stderr_*`/`ci95_*`, coverage and `judge_failures`/`judge_error_rate`; the coverage preview states per-family status before a run; a multi-turn row replays its turns; retired judge/rerank aliases are recorded when replaced.
**Status:** Done; metric set as in `design/10-evaluation-spec.md`. Offline runs apply the pipeline's active prompt template, sampling settings and image-vision embedding model (pinned on the run) but not its guardrails config. The Offline Evaluation page accepts every assistant strategy including `structured` and `image_vision`, shows truthful strategy path/settings in the pipeline summary, filters Core/strategy profiles by the selected pipeline's Knowledge Product and source tab, shows every strategy profile linked to that pipeline, and sends clamped `effectiveRows` as paired `sample_size`; single-turn and multi-turn runs are separate. When a profile/pipeline/source switch leaves the selected kind without datasets, the page auto-selects an available kind (single-turn preferred), keeping coverage and paired counts visible. Coverage lines/warnings and factual-correctness ground-truth guidance were verified on 2026-12-29 (Valero paired run `4a9e4e93-18e9-48ce-b77e-4db0f06eec29`: `4/4`, `0` failed, mean factual correctness `1.0`). It supports `fast`/`standard`/`deep` tiers, deep-judge diagnostics, paired run comparison and the Performance Leaderboard. Strategy extension metrics record explicit `no_expected_*` skips when metadata is absent; strategy checks are shown in the selected-run panel, full metrics, profile table and leaderboard comparison, with legacy `not_recorded` and `Partial · reason` states. Structured result chunks match paged sources by name. `image_vision` skips LLM/non-LLM context metrics plus `context_relevance`/`response_groundedness` with `image_evidence_not_in_text_context`. Verified 2026-12-29 with all non-vision pipeline runs and strategy checks/skip/partial UI coverage; unit tests cover image-vision and extension behavior.

## M11 — Guard evaluation

| Task | Evidence file |
|---|---|
| `mode` and `pipeline_slug` on runs (migration 016) | `models/guardrails.py`, `routes/guardrails_evaluate.py` |
| Worker task, service and pipeline scorers | `tasks.run_guardrails_evaluation`, `eval_core/guardrails_runner.py` |
| Trace lookup by query and run start | `repositories/guardrails_repository.py` |
| Detection metrics, unverified flags, rail skip | `guardrails_runner.py` |
| Rail matrix dataset | `golden/guardrails_rail_matrix.json` |
| Evaluation page with mode picker and polling | `GuardrailsEvaluationPage.tsx` |
| Guardrails dataset profiles/versions; versioned dataset selector, KP-scoped active Guard Config selector and sample-size setting | `routes/guardrails_datasets.py`, migration `022`, `GuardrailsDatasetPage.tsx`, `GuardrailsEvaluationPage.tsx` |

**Acceptance:** service run per rail; pipeline run reads traces; a rail absent from the config is
skipped; a rail behind an earlier block is unverified.
**Status:** Done; page Both issues two sequential runs; pipeline mode depends on the chat path being healthy (model quota, embeddings). Guard Evaluation consumes versioned Guardrails Dataset uploads (`versioned_only=true`), active Guard Config configs for the selected pipeline's KP (legacy globals fallback) and a stored `config_snapshot.sample_size` (default 5). Verified on 2026-12-27/28 in browser and unit tests.

## M12 — Hardening and documentation

| Task | Evidence file |
|---|---|
| Docs: `vijay-docs/` per page, `design/` SDD set | both folders |
| Tests: unit suites, typecheck, smoke scripts | `tests/`, `npx tsc -b` |
| Known baselines documented | `design/13-testing-and-acceptance.md` |
| Typed ingestion boundary, store contracts and sync-versioned retrieval result cache | `libs/shared/src/rag_shared/ingestion_client.py`, `shared-contracts/shared_contracts/storage.py`, `libs/rag-core/src/rag_core/result_cache.py` |
| Live browser verification of all ingestion/retrieval routes and Structured RAG chat | `design/13-testing-and-acceptance.md` §11 |

**Status:** Done for the current scope; verified 2026-12-29 with retrieval/dataset/offline/guardrails
test files, frontend `npx tsc -b`, live browser verification of all non-vision pipeline runs,
strategy checks/skip/partial rendering, and Guardrails Dataset/Guard Evaluation flows.

## Known gaps carried into the next iteration

1. Multi-turn rows replay every user turn; the final answer plus conversation metrics score. There are no per-turn scores beyond the stored generated transcript.
2. `image_vision` skips LLM/non-LLM context metrics plus `context_relevance`/`response_groundedness` offline (`image_evidence_not_in_text_context`); reference/custom and visual-citation metrics score. Strategy extension metrics score from optional metadata fields or appear as explicit `no_expected_*` skips; the Dataset Validator row editor can add those fields, and gold SQL is not executed.
3. Offline evaluation uses the pipeline's retrieval strategy, stores, models, session memory and active prompt template (pinned on the run); it does not apply the pipeline's guardrails config. Guardrails are measured only live or through Guard Evaluation.
4. GraphRAG is still not implemented. Adaptive routing and Structured RAG are implemented (ingestion migrations `020`/`021`, `structured_loader.py`, `adaptive.py`, `structured.py`); structured synthetic profiles use the `structured` preset and require at least one structured source file, but do not generate SQL/result expectation metadata.
5. Uploaded dataset re-upload inside a version and dataset/version deletion cascade evaluation runs; synthetic Regenerate is copy-on-write. Prompt and guard configs have Git-backed libraries (migrations `018`/`020`); pipelines and ingestion profiles still have no version history.
6. Guardrails LLM rails depend on the shared proxy and fail closed on provider failures; the turn is blocked and the trace records the error. Offline judge failures are recorded and counted (`judge_timeout`/`judge_error`, `judge_failures`, `judge_error_rate`), but the affected scores are still absent.
7. Both ingestion and retrieval import `shared-contracts` for wire/store models; `scripts/e2e_kp_contract.py` remains the HTTP wire-equality check.
8. `eval_row_concurrency` defaults to 4 with a per-row judge client; the eval worker's stdout must still be drained to a file/supervisor, and the worker restarted after `eval_core` changes.
9. Structured `.sql` ingestion executes trusted scripts against the product schema; generated Structured RAG SQL is guarded to one read-only SELECT/WITH but its correctness still depends on the chat model and a retry/policy failover is outside this scope.

## Order to rebuild in a new environment

1. M0 (infra) → 2. M1 → 3. M2 → 4. M3 → 5. M4 → 6. M5 → 7. M6 → 8. M7 → 9. M8 → 10. M9 →
11. M10 → 12. M11 → 13. M12.

Each milestone ends with its acceptance check from this file and the matching section of
`design/13-testing-and-acceptance.md`.

## Recreate checklist

- [ ] Milestones completed in the order above.
- [ ] Every acceptance check run, not assumed.
- [ ] Migration heads: ingestion `021`, retrieval `022`.
- [ ] One `eval` worker, output drained to a file/supervisor, `eval_row_concurrency=4`.
- [ ] Structured RAG and Adaptive RAG acceptance checks pass; prompt/guard libraries activate and materialize their active version.
- [ ] Coverage preview, reference-context non-LLM metrics, model-catalog resolution, profile/version-scoped validation/preview, paired row clamping and copy-on-write regeneration are in place; guardrails dataset profiles/versions and archive stamps are in place.
- [ ] Strategy-specific metrics/skips, Strategy checks panel, partial `Partial · reason` / legacy `not_recorded` states, structured source matching, image-vision embedding/sampling parity and Dataset Validator strategy metadata fields are in place.
- [ ] Dataset Validator missing-kind/zero-dataset flow, kind-scoped `added`, version-scoped dataset delete + row-count refresh, Offline Evaluation kind auto-fallback and factual-correctness ground-truth guidance are in place and tested.
- [ ] Typed `IngestionClient`, store-contract constants and sync-versioned retrieval cache are in place; the browser smoke record is current.
- [ ] Known gaps listed and reproduced before they are "fixed".
