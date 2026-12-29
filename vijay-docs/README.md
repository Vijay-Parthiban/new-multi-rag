# new-multi-rag — Documentation Index

**Last updated:** 2026-12-29

This folder is the canonical documentation set for the `new-multi-rag` platform. Each project
folder holds one document per frontend page plus one overall document. Service READMEs point here
rather than duplicating architecture content at the repository root.

## Start here

| Document | Description |
|---|---|
| [two_project_run.md](./two_project_run.md) | The run guide: ports, containers, environment, start order, first-run walkthrough, verification and troubleshooting |
| [overall-detailed.md](./overall-detailed.md) | End-to-end architecture of both projects: data lifecycle, stores, models, guardrails, evaluation, and the recent changes that shape the current state |

## RAG Ingestion Manager (`rag-ingestion-manager-docs/`)

| Document | Description |
|---|---|
| [overall-rag-ingestion-manager.md](./rag-ingestion-manager-docs/overall-rag-ingestion-manager.md) | Project topology, source sync, fanout engine, destinations, and codebase map |
| [01 — Overview Dashboard](./rag-ingestion-manager-docs/01-overview-dashboard.md) | Home page: product and source counts, sync state, quick links |
| [02 — Fabric Viewer](./rag-ingestion-manager-docs/02-fabric-viewer.md) | `/browse` and directory workspaces, file listing, preview, upload surface, parsing support |
| [03 — Knowledge Fabric](./rag-ingestion-manager-docs/03-knowledge-fabric.md) | `/sources` and `/sources/:id`: connectors, manual buckets, polling, sync, file management |
| [04 — Ingestion Profiles](./rag-ingestion-manager-docs/04-ingestion-profiles.md) | Profile fields, chunk strategies, modality, both embedding models, destinations, Apply Profile |
| [05 — Knowledge Hub](./rag-ingestion-manager-docs/05-knowledge-hub.md) | `/knowledge-store` and product detail: sources, destinations, pipelines, sync ledger, inspectors |

## RAG Retrieval & Chat Manager (`rag-retrieval-chat-manager-docs/`)

| Document | Description |
|---|---|
| [overall-rag-retrieval-chat-manager.md](./rag-retrieval-chat-manager-docs/overall-rag-retrieval-chat-manager.md) | Retrieval, rerank, generation, guardrails and evaluation architecture |
| [01 — Overview Dashboard](./rag-retrieval-chat-manager-docs/01-overview-dashboard.md) | Landing page: pipeline, product and chat statistics, quick links |
| [02 — Knowledge Store](./rag-retrieval-chat-manager-docs/02-knowledge-store.md) | Read-only mirror of the ingestion Knowledge Products and their destinations |
| [03 — Browse and Files](./rag-retrieval-chat-manager-docs/03-browse-and-files.md) | `/browse`, folder workspaces, file preview and the MinIO browsing rules |
| [04 — Sources](./rag-retrieval-chat-manager-docs/04-sources.md) | `/sources` and source detail: connectors, manual buckets, polling and file browser |
| [05 — Upload](./rag-retrieval-chat-manager-docs/05-upload.md) | `/upload`: source-bucket target, chunked folder target and the server limits |
| [06 — Pipelines](./rag-retrieval-chat-manager-docs/06-pipelines.md) | Assistant creation, stores, retrieval settings, model settings, strategy configuration (including Adaptive and Structured RAG), slug and the four assistant endpoints |
| [07 — Chat](./rag-retrieval-chat-manager-docs/07-chat.md) | Chat UI, SSE streaming, guardrail phases, session memory, sources panel |
| [08 — Prompts](./rag-retrieval-chat-manager-docs/08-prompts.md) | Git-backed prompt libraries per Knowledge Product, version diff/activation and the template-to-guardrail link |
| [09 — Real Time Monitoring](./rag-retrieval-chat-manager-docs/09-realtime-monitoring.md) | Live statistics, trace rows and detail, Chat Metrics View, Langfuse/Arize AX export, Grafana dashboards and alerts |
| [10 — Dataset Validator](./rag-retrieval-chat-manager-docs/10-dataset-validator.md) | Profile-scoped trace validation, Core vs strategy pipeline coverage, both dataset kinds (including creation from a trace when missing), kind-scoped conversation detail, dataset row editing and optional strategy check metadata |
| [11 — Uploaded Datasets](./rag-retrieval-chat-manager-docs/11-uploaded-datasets.md) | Profiles, versions, single- and multi-turn uploads, the dataset-fabric bucket, produced datasets |
| [12 — Synthetic Datasets](./rag-retrieval-chat-manager-docs/12-synthetic-datasets.md) | Core and strategy profiles, strategy-aware presets (including structured-source guard), evolutions, single and multi generation, hard quality filtration, per-context scaling, reference contexts and output datasets |
| [13 — Offline Evaluation](./rag-retrieval-chat-manager-docs/13-offline-evaluation.md) | Pipeline-scoped runs, paired Core + strategy datasets, automatic fallback to an available dataset kind, coverage preview cards and warnings, strategy checks/explicit skips and partial statuses, eval-run detail, run comparison and the Performance Leaderboard, the full metric set, skip and coverage rules, factual-correctness ground-truth guidance, multi-turn replay |
| [14 — Guard Config](./rag-retrieval-chat-manager-docs/14-guard-config.md) | Git-backed guard libraries per Knowledge Product, editable versions, activation, validator catalogue, per-guard settings and the shared LLM judge |
| [15 — Guard Traces](./rag-retrieval-chat-manager-docs/15-guard-traces.md) | Guardrail audit trail, blocked breakdown, per-validator failures, trace drawer |
| [16 — Guard Evaluation](./rag-retrieval-chat-manager-docs/16-guard-evaluation.md) | Service, pipeline and both modes, versioned guardrails datasets, KP-scoped Guard Configs, random-row sampling, detection metrics, rail coverage |
| [17 — Guardrails Dataset](./rag-retrieval-chat-manager-docs/17-guardrails-dataset.md) | Guardrails dataset profiles, numbered versions, JSON upload/replace, row preview, Guard Evaluation visibility |

## Service map

| Service | Port | Project |
|---|---|---|
| Ingestion API | 8007 | rag-ingestion-manager |
| Ingestion frontend | 5173 | rag-ingestion-manager |
| Ingestion worker, pathway worker | — | rag-ingestion-manager |
| Retrieval / Chat API | 8001 | rag-retrieval-chat-manager |
| Retrieval frontend | 5174 | rag-retrieval-chat-manager |
| Evaluation worker (`eval` queue) | — | rag-retrieval-chat-manager |
| Guardrails service | 18000 | `guardrails-service` (started by the ingestion compose) |
| LiteLLM proxy | 4000 | external (`~/CursorProjects/docker-services/litellm`) |
| Postgres, Redis, Qdrant, MinIO, OpenSearch, OTel collector | 5432, 6379, 6333, 9000, 9200, 4317 | ingestion compose |

## Current model facts (2026-12-29)

- Embeddings: `nvidia-embed-nemo3.5-1B-multimodal` (2048 dimensions) for both `text_embedding_model` and `image_embedding_model`. The older `nvidia-embed-textonly` and `nvidia-embed-multimodal` reached end of life on 2026-11-23 and are not served by the proxy. Code defaults and `.env.example` use the 2048 model; check any local `.env` override. `collab-embeddinggemma-2` (768 dimensions) is also served and accepts both text and page images; a profile may select it when its stores are sized for 768 dimensions.
- The corpus collections are 2048-dimensional. The 8B model returns 4096 and needs a rebuilt collection.
- The proxy serves a fixed model list; `GET /v1/model/info` is the authority for model names and modes (`chat`, `embedding`, `rerank`, `vision`). Current chat/judge default is `og-muse-ember-1.1`; the vision chat default is `og-muse-ember-1.1-vision`. Chat and judge models are selected per pipeline or guard.
- `nvidia-rerank` is end of life. Code defaults and `.env.example` use the live `nvidia-nemotron-3.5-rerank-8b`; rerank remains enabled by default in retrieval config, and a pipeline or local `.env` still pinning `nvidia-rerank` must be repointed (chat fails loudly; offline run creation resolves judge/rerank from `GET /v1/model/info`, falls back to live aliases and records `*_model_replaced`).
- `ragas_context_entity_recall_enabled` defaults to **false** and `eval_row_concurrency` to **4**. The LLM `context_entity_recall` is omitted unless enabled; the judge-free `nonllm_context_recall`/`nonllm_context_precision` pair covers gold passages.

## Recent changes that shape the docs

| Change | Date | Effect on the platform |
|---|---|---|
| Embedding model replacement | 2026-11-23 | Ingestion defaults and the two profile columns moved to `nvidia-embed-nemo3.5-1B-multimodal`; profiles and code defaults changed together |
| Guard evaluation run modes | 2026-11-23 | A guardrails run records `mode` (service or pipeline) and `pipeline_slug`; pipeline rows run the real chat route and read the traces; rows run on the eval worker |
| Guard evaluation honesty | 2026-11-24 | `on_fail` is honoured (`fix` continues only when repaired; `noop`/`exception`/errors block); detection metrics, unverified flags, per-rail categories, and `expected_flags`/`derive_block`/`acceptable_guards` in the dataset |
| Guardrails fail closed | 2026-12-24 | Transport, judge, engine and action errors block; `on_fail=fix` requires a repair and is limited to PII guards; streaming output waits for output rails; retrieval PII masks each passage; `both` includes retrieval; official fact-check flow and prompt token budgets; judge model is `og-muse-ember-1.1` with 4096-token budget |
| Validator matrix dataset | 2026-11-26 | `golden/guardrails_rail_matrix.json` evaluates each rail the Guard Config offers, with no use-case labels |
| Offline evaluation metric set | 2026-11 | Retrieval `ndcg_at_k`, rerank `ndcg*`, judge context precision/recall/entity recall, similarity, factual correctness, BLEU/ROUGE/chrF, latency p50/p95, per-stage coverage and skip reasons |
| Dataset schema | 2026-11 | One row format for Uploaded and Synthetic datasets: `question`, `ground_truth_answer`, `expected_sources` (`{name, page?}`), `reference_contexts`, `turns`, `metadata`, stored as JSONL in the dataset-fabric bucket |
| Gold passages | 2026-12 | `golden_dataset_items.reference_contexts` (jsonb, migration 017) holds the row's gold passages; every producer fills it and the judge-free `nonllm_context_recall`/`nonllm_context_precision` pair scores against it |
| Dataset coverage preview | 2026-12 | `GET /evaluate/datasets/{id}/coverage` states counts, a full/partial/none status per metric family, and warnings before a run starts; the Offline Evaluation page shows it under the kind radios |
| Evaluation models from the proxy | 2026-12 | Current default chat/judge `og-muse-ember-1.1`, vision `og-muse-ember-1.1-vision`, reranker `nvidia-nemotron-3.5-rerank-8b`, embeddings `nvidia-embed-nemo3.5-1B-multimodal`; judge/rerank roles are resolved against `GET /v1/model/info` and a retired name is replaced and recorded on the run |
| Evaluation uncertainty and judge health | 2026-12 | A run's means now carry `stderr_*` and `ci95_*`; a timed-out or failed judge call is recorded as `judge_timeout`/`judge_error` and counted in `judge_failures` / `judge_error_rate` instead of silently shrinking the metric set |
| Grafana Cloud observability | 2026-12 | The collector exports traces to Arize AX and Langfuse and OTLP metrics/logs to the Grafana Cloud OTLP gateway (credentials in gitignored `otel/.env`); Phoenix Cloud is retired; the app emits chat/stage latency, chunks, tokens, LLM errors, guardrail blocks and eval run/judge metrics |
| Grafana logs, redaction and GenAI spans | 2026-12-29 | App logs go to the collector's `/v1/logs` and on to Grafana with trace/span ids and a secret-redacting, truncating filter; the Grafana trace copy deletes `input.value`, `output.value`, `langfuse.trace.input/output`, `langfuse.observation.input/output`, `openinference.span.kind`, `rag.session.transcript`, `eval.effective_query`, `latency.effective_query`, `langfuse.observation.metadata.effective_query` and `eval.raw_ragas`; completions are `chat <model>` CLIENT spans with `gen_ai.*` attributes and the standard `gen_ai.client.*` metrics |
| Synthetic regeneration is copy-on-write | 2026-12 | Regenerate now creates a new dataset (`… · regen <UTC stamp>`) and releases the old one with its rows and evaluation runs intact; the delete-before-generate foreign-key failure on evaluated datasets is gone |
| Guard Config controls | 2026-12 | One **Judge model** dropdown writes `model` into every selected guard that accepts one; stored settings stay per-guard and there is no config-level judge column. Guard configs now live in per-KP Git libraries with editable versions |
| Guard configuration libraries | 2026-12 | Each Knowledge Product has a bare Git repo (`guard_libraries`, `guard_library_versions`, migration 020) with editable `v<N>` versions; activation materializes active rows in `guardrails_configs`; the Pipeline Guard Config dropdown reads only the active version for its Knowledge Product |
| Adaptive and Structured RAG | 2026-12 | Ingestion migrations 020 and 021 add `adaptive` and `structured`; Structured RAG loads SQL, CSV, Excel, Parquet, JSON and XML into per-product PostgreSQL tables beside `chunks` (`_structured_tables` metadata), and retrieval generates one read-only SELECT against the inspected schema |
| Strategy profiles and paired offline evaluation | 2026-12 | Migration 019 adds Core and strategy-specific dataset profiles; the Offline Evaluation run samples the Core profile and the pipeline-linked strategy profile together and stores the paired dataset id and scope |
| Guard evaluation Both | 2026-12 | The page's `Both` mode submits two runs (`service` then `pipeline`) over the `eval` queue; only `service` and `pipeline` are stored modes |
| Evaluation hardening | 2026-12 | Judge timeouts/errors are recorded as `judge_timeout`/`judge_error` and counted (`judge_failures`, `judge_error_rate`); means carry `stderr_*` and 95% `ci95_*`; `eval_row_concurrency` defaults to 4 with a per-event-loop judge client; skipped metrics cannot leak numeric scores; contextless rows still score reference metrics and `answer_relevancy` |
| Grafana provisioning assets | 2026-12-29 | `otel/grafana/` ships four dashboards (`rag-platform-overview`, `rag-genai-llm`, `rag-offline-evaluation`, `rag-traces`), seven alert rules and an idempotent `apply.py`; metric panels use per-series clamped delta queries so the first sample counts, rate panels use a 1-minute delta/60, alert rules keep `noDataState: OK`, and `outputs/grafana-overview.png` is the applied overview |
| Eval worker telemetry entrypoint | 2026-12-29 | Run the eval worker with `python -m eval_worker.main` (also in `scripts/dev.sh` and `scripts/run-worker.sh`): it initializes tracing, metrics and logs and selects `SimpleWorker` on Windows. The bare `rq worker` CLI bypasses telemetry setup. |
| Offline evaluation prompt template and tiers | 2026-12-28 | A run resolves the pipeline's active prompt template (or explicit `prompt_template_id`), pins template id/name/version/commit and `system_prompt`, and supports `evaluation_tier` `fast`/`standard`/`deep` plus deep-judge diagnostics; guardrails config is still not applied. Multi-turn rows also score conversation metrics. |
| Prompt libraries | 2026-12 | Prompts are versioned per Knowledge Product in a bare Dulwich Git repo (`prompt_libraries`, `prompt_library_versions`, migration 018); each version is an editable branch/tag snapshot holding multiple templates, activation materializes active `prompt_templates`, the Pipeline dropdown reads only the active version for its Knowledge Product, and chat turns record prompt version/commit |
| Typed service boundary and result cache | 2026-12 | Retrieval-to-ingestion calls use the pooled validated `IngestionClient` with a short metadata cache; shared contracts define runtime payloads and store fields (`STORE_CONTRACT_VERSION`); retrieval cache entries are versioned by `knowledge:sync:version:{product_id}` and invalidated on fanout changes |
| End-to-end UI verification | 2026-12-24 | Live browser sweep across all ingestion and retrieval routes with no JS/network errors; Structured RAG chat answered from `csv_orders.csv`; Offline Evaluation showed paired `7/7` coverage and accepted `structured` pipelines (image-vision support followed 2026-12-28) |
| Guardrails Dataset versioning | 2026-12-27 | New `/guardrails/dataset` page: guardrails dataset profiles with numbered versions, JSON upload/replace, row preview and activation; files live in MinIO under `guardrails_datasets/` and rows in `guardrails_golden_datasets`; Guard Evaluation lists versioned datasets only |
| Guard Evaluation config and sampling | 2026-12-27 | Guard Evaluation loads active configs from Guard Config for the selected pipeline's Knowledge Product (falling back to legacy globals when no library exists) and takes a random-row count (default 5) stored in `config_snapshot.sample_size` and applied by the eval worker |
| Dataset Validator profile scope | 2026-12-28 | Synthetic/Manual source tabs filter both the Core profile and strategy profiles; Core lists traces from every pipeline on its Knowledge Product and can append from any of them, while a strategy profile lists only its linked pipeline; preview/edit is scoped by the synthetic/manual profile/version (legacy Fabric profile id still accepted) |
| Offline Evaluation paired profile scope | 2026-12-28 | Synthetic/Manual tabs filter both Core and strategy profiles to the selected pipeline's Knowledge Product; every strategy profile linked to that pipeline appears; `Rows to test` is clamped to the smaller available dataset and sent as `sample_size` per profile; single-turn and multi-turn runs remain separate pipeline-scoped runs |
| Archived Knowledge Product records | 2026-12-28 | Deleting a KP stamps `archived_at` on linked prompt libraries, guard libraries and dataset profiles and clears materialized active rows; each affected page links to `/archived/:section` for version/dataset inspection and permanent delete |
| Offline Evaluation strategy coverage | 2026-12-28 | `image_vision` is evaluable offline (LLM/non-LLM context metrics, `context_relevance` and `response_groundedness` skipped with `image_evidence_not_in_text_context`); optional metadata extensions add route/round/subquery, SQL/result/table/column, visual-citation and refusal-calibration metrics without changing the unified core schema; structured/adaptive `ChatResult` carries the execution fields |
| Strategy checks, explicit skips and pipeline parity | 2026-12-29 | Strategy extension metadata gaps now record explicit `no_expected_*` skips; the Offline Evaluation selected-run **Strategy checks** panel, Full metrics details, profile comparison and Leaderboard comparison show strategy metrics by default, with `Partial · reason` for partial rows and `not_recorded` for legacy runs. Structured result chunks match paged sources by name; `image_vision` offline runs resolve `image_embedding_model`; pipeline `model_settings` are pinned. The Dataset Validator row editor accepts optional strategy metadata. Synthetic profiles enforce `NO_STRUCTURED_FILES`, hard quality filtering, structured presets and `_effective_per_context` scaling for small corpora |
| Evaluation compare and leaderboard | 2026-12-28 | `GET /evaluate/runs/{id}/compare`, `/evaluate/leaderboard` and `/evaluate/leaderboard/compare` power paired row deltas/bootstrap p-values and the `/leaderboard` page |
| Trace UI legacy link | 2026-12-29 | The Real Time Monitoring header still renders an `Open Phoenix` button controlled by `VITE_PHOENIX_URL`; its default `https://app.phoenix.arize.com` is retired. Actual exports go to Arize AX (`openinference.project.name`) and Langfuse; point that variable at Arize AX if the link is kept. |
| Dataset Validator missing-kind and scoped detail flow | 2026-12-29 | Both single-turn and multi-turn kinds always render; an active version with zero datasets is editable and adding a trace creates the missing kind's dataset. `GET /api/dataset-validator/profiles/{id}/conversations/{session_id}` requires `kind` and scopes `added` to that kind's active-version dataset. `DELETE /api/dataset-profiles/{profile_id}/datasets/{dataset_id}` uses the profile/version scope (legacy Fabric ids still accepted) and refreshes the affected version row count. |
| Offline Evaluation kind fallback, coverage and factual correctness | 2026-12-29 | When the selected dataset kind disappears on a pipeline/profile/source switch, the page automatically selects an available kind (single-turn preferred), so coverage cards and paired counts stay visible. Coverage lines show sources/reference contexts/answers plus warnings under the kind radios. `factual_correctness` is bidirectional claim NLI against `ground_truth_answer`; Valero Core and Strategy ground truths were expanded to complete factual answers and the rerun completed `4/4` with mean factual correctness `1.0` and answer correctness `0.9883`. |

## Operations docs

- [two_project_run.md](./two_project_run.md) — start order, host/container runs, verification, troubleshooting.
- `otel/grafana/README.md` — dashboard and alert provisioning (`apply.py`), datasource discovery, service-account token requirements.
- `design/` — build specification, data model, API contracts, evaluation/guardrail specs and ADRs.

## Shared libraries

- `shared-libs/platform-common/` — API key auth, dense and sparse embedding clients, SSRF URL
  validation, Qdrant store helpers, and the retrieval hit/payload contract used by both the
  ingestion fanout and retrieval search.
- `shared-contracts/` — cross-service wire models (`KnowledgeProductRead`, `PipelineRuntimeRead`)
  and store contracts (`STORE_CONTRACT_VERSION`, field lists, `STRUCTURED_META_TABLE`,
  `sync_version_key`), consumed by both backends.
- `rag-retrieval-chat-manager/backend/libs/shared/src/rag_shared/ingestion_client.py` — pooled,
  validated ingestion HTTP client with a 5 s metadata TTL cache.
