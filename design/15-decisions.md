# 15 — Architectural Decisions (ADR log)

Purpose: record the decisions that shape the code, with the context and the cost of each, so a
later change is a deliberate reversal rather than an accident. Format follows Nygard's ADR: status,
context, decision, consequences, alternatives considered.

## ADR-001 — Two services over one, sharing a data tier

**Status:** accepted.
**Context:** ingestion is long-running and write-heavy; chat must stay responsive and read-only.
**Decision:** separate ingestion and retrieval applications, separate databases, shared MinIO,
Qdrant, OpenSearch and Redis. Retrieval resolves a product through the ingestion API and reads the
stores directly.
**Consequences:** clear write ownership; two deploys and two migrations; the ingestion API becomes a
runtime dependency of chat.
**Alternatives:** one service with an ingest endpoint (rejected: couples long jobs to chat), a
message bus between them (rejected: no consumer needs events today).

## ADR-002 — One store set per Knowledge Product

**Status:** accepted.
**Context:** several products with different chunking, models and destinations must coexist.
**Decision:** names are `kp_<slug>_<id8>` in Qdrant and OpenSearch, a Postgres schema per product
for relational chunks, a RedisVL prefix per product. Deleting a product purges all four.
**Consequences:** strong isolation, simple deletes, more objects to provision.
**Alternatives:** one collection with a product filter (rejected: mixed vector dimensions and
unsafe deletes), one deployment per product (rejected: too heavy for a laptop).

## ADR-003 — LiteLLM is the only model gateway

**Status:** accepted.
**Context:** models change frequently, providers differ, keys must not live in code.
**Decision:** every chat, embedding, rerank and judge call targets `litellm_base_url`; model names
are the proxy's names.
**Consequences:** an EOL model fails with a visible HTTP error and a clear fix; switching models is
configuration plus, for embeddings, re-indexing.
**Alternatives:** provider SDKs directly (rejected: keys and retry logic per provider), an internal
model router (rejected: duplicates the proxy).

## ADR-004 — Profiles with a fingerprint, purge on change

**Status:** accepted.
**Context:** changing chunking or the embedding model leaves stale vectors that silently poison
retrieval.
**Decision:** an Ingestion Profile owns chunking, modality and both embedding models. Apply Profile
hashes those settings; a different hash purges the product's destinations, and the next sync
rewrites them.
**Consequences:** one deliberate action re-indexes a product; a destination whose config changed is
purged even when the fingerprint did not.
**Alternatives:** manual purge (rejected: forgotten), per-file re-index (rejected: dimension changes
need a rebuild anyway).

## ADR-005 — Datasets live outside the corpus namespace

**Status:** accepted.
**Context:** the ingestion fanout indexes every object in a source bucket; a dataset there becomes
chunks and pollutes retrieval.
**Decision:** all dataset files go to the `dataset-fabric` bucket, and no source lists it. Dataset
rows live in `golden_datasets`/`golden_dataset_items`; the evaluator reads rows, not objects.
**Consequences:** datasets can never be ingested; moving an object does not break a run.
**Alternatives:** a source flag "do not ingest" (rejected: one forgotten flag is a leak).

## ADR-006 — Long work runs on RQ, one worker per queue

**Status:** accepted.
**Context:** evaluation rows, guard runs and synthesis take minutes; HTTP requests must not.
**Decision:** the API writes a row, enqueues a task and returns; the page polls. Queues: `eval` for
everything evaluation-related.
**Consequences:** bounded request latency, visible partial results; healthy workers are part of
correctness.
**Alternatives:** background threads in the API (rejected: reload kills them), Celery (rejected:
heavier than needed).

## ADR-007 — Undefined metrics are absent, never zero

**Status:** accepted.
**Context:** zeros averaged into a KPI lie: a run with no expected sources looked like a retriever
that scored nothing.
**Decision:** a metric with a missing input is omitted and recorded in the block's `skipped` map
with `no_expected_sources`, `no_reference`, `no_reference_contexts`, `no_contexts`, `refusal_row`,
`tier_fast`, `ragas_disabled`, `not_reasoning_strategy`, `not_self_reflective`, `grader_fail_open`,
`grader_unavailable`, `grounding_unavailable`, `image_evidence_not_in_text_context`,
`no_adaptive_queries`, `no_expected_pages`, `no_visual_citations`, `route_unavailable`,
`no_expected_route`, `no_expected_subqueries`, `no_expected_sql`, `no_expected_result`,
`no_expected_tables` or `no_expected_columns`; a judge timeout or error is stored as
`judge_timeout`/`judge_error` and counted in `judge_failures`/`judge_error_rate`; the aggregate
stores coverage per stage, `categories`, `scopes` for paired runs, plus `stderr_*` and 95 %
intervals for means. The page says "Not scored" for no value, `Partial · reason` when some rows
scored and some skipped, and `not_recorded` for legacy strategy checks.
The dataset coverage preview states before a run which metric families the rows can support.
**Consequences:** dashboards show what was measured and how uncertain the means are; averages
cover only the rows that had the input; a failed judge metric is visible rather than hidden.
**Alternatives:** treat missing as zero (rejected: dishonest), drop the row (rejected: hides
coverage).

## ADR-008 — `on_fail` decides the block, in one function

**Status:** accepted.
**Context:** guard actions were ignored; a `fix` rail blocked the turn, and a `noop` rail's meaning
was ambiguous.
**Decision:** the catalogue defines `noop` as "record and block", `exception` as "block and raise",
`fix` as "repair and continue". `check_blocked(results, settings)` implements exactly that and is
used by the chat route and by evaluation.
**Consequences:** policy is configuration; a config that repairs PII never blocks a turn.
**Alternatives:** per-guard code (rejected: two sources of truth).

## ADR-009 — Pipeline-mode guard evaluation reuses the chat route

**Status:** accepted.
**Context:** a guard-only check cannot see rail order, masking or the final answer.
**Decision:** a pipeline-mode row posts the query to `/api/assistants/<slug>/chat` with the config
override and reads the `guardrails_traces` rows the route writes. Traces are looked up by query text
plus the row's start time, because the message id does not exist when the trace is written.
**Consequences:** the evaluation measures the real turn; it is slow (one retrieval and one
generation per row) and must run on the worker.
**Alternatives:** duplicate the route logic in the evaluator (rejected: drift), thread a
pre-generated message id through the route (rejected: invasive without benefit).

## ADR-010 — "Both" is two runs, not one run with a flag

**Status:** accepted.
**Context:** service and pipeline modes answer different questions and have different costs.
**Decision:** a run stores one `mode`; the page issues two runs for "Both" and shows two cards.
**Consequences:** each mode keeps its own scores and coverage; no grouping schema.
**Alternatives:** a `group_id` (rejected: schema for a UI affordance).

## ADR-011 — Rail matrix dataset with config-derived block labels

**Status:** accepted.
**Context:** use-case datasets mix many rails; a row cannot know whether a config blocks.
**Decision:** `golden/guardrails_rail_matrix.json` names one rail per row with `expected_flags`,
and `derive_block` makes the expected block follow the config's `on_fail` for those rails.
`acceptable_guards` allows any rail that legitimately stops the turn. Rows for rails the config
does not select are skipped; rails hidden behind an earlier block are unverified.
**Consequences:** one dataset scores correctly under any config; block accuracy measures the turn,
detection metrics measure the rails.
**Alternatives:** one config per rail (rejected: many runs), static block labels (rejected: wrong
for repair configs).

## ADR-012 — Move to a 2048-dimension embedding model, reject 4096 without a rebuild

**Status:** accepted (2026-11-23).
**Context:** `nvidia-embed-textonly` and `nvidia-embed-multimodal` reached end of life; the
collections are 2048-dimensional.
**Decision:** `nvidia-embed-nemo3.5-1B-multimodal` (2048) is the default for text and page images.
The 8B variant returns 4096 and requires deleting the collection and re-ingesting.
**Consequences:** no data migration; a model upgrade to 4096 is a planned rebuild, not a config
edit.
**Alternatives:** pad/truncate vectors (rejected: corrupts similarity), per-collection mixed sizes
(rejected: Qdrant refuses).

## ADR-013 — Plain CSS with design tokens, no component library

**Status:** accepted.
**Context:** a small internal tool, two apps, one operator; a UI kit adds weight and a second
styling system.
**Decision:** React 19 + Vite + TypeScript, one `index.css` with tokens for light and dark,
hand-rolled components (`PageHeader`, tables, drawers, bars).
**Consequences:** full control and no version churn; every shared pattern must be maintained here.
**Alternatives:** MUI/AntD (rejected: weight, theming drift), Tailwind (rejected: a second
convention beside the tokens).

## ADR-014 — Documentation as an agent-readable design set

**Status:** accepted (2026-12-01).
**Context:** the platform must be recreatable in a new environment by a coding agent.
**Decision:** `design/` holds an arc42-structured SDD as numbered Markdown files plus `AGENTS.md`
and an ADR log. `vijay-docs/` holds per-page product documentation. Research rationale:
`outputs/agent-ready-sdd-brief.md`.
**Consequences:** docs are diffable and reviewable; they are part of the definition of done.
**Alternatives:** a single Word document (rejected: not agent-readable, merge-hostile).

## ADR-015 — Rerank is optional; defaults and evaluation resolve live proxy aliases

**Status:** superseded (2026-12-15) by ADR-017.
**Context:** `nvidia-rerank` (and its alternative Hugging Face rerankers) was retired at the proxy;
the deployment now serves `nvidia-nemotron-3.5-rerank-8b`.
**Decision:** rerank remains optional per pipeline (`rerank_enabled`); the code/.env default is the
live alias; offline run creation resolves a requested rerank alias against `GET /v1/model/info`,
falls back to the live model, and records `rerank_model_replaced`. Chat still fails loudly when a
pipeline pins a retired alias.
**Consequences:** evaluation is no longer blocked by an EOL alias; rerank remains opt-in and its
quality is measurable.
**Alternatives:** remove rerank (rejected: the contract is useful), silently ignore a dead alias
(rejected: hides a real pipeline failure).

## ADR-016 — Gold passages are a real column and score a judge-free context pair

**Status:** accepted (2026-12-15).
**Context:** retrieval precision was scored only against file-name `expected_sources`; a single
`metadata.reference_context` string was stored but never scored, and a judge-dependent context
metric is slow and can fail.
**Decision:** `golden_dataset_items.reference_contexts` is a JSONB list (migration `017`), every
producer fills it (synthetic slice texts, validator trace passages, upload/API aliases), and RAGAS
`NonLLMContextRecall` / `NonLLMContextPrecisionWithReference` score it without a judge. A pure
`preview_coverage(rows)` function and `GET /evaluate/datasets/{id}/coverage` state the expected
per-family status before a run.
**Consequences:** gold-passage context scores work even when the judge is off; legacy rows are
backfilled by splitting the blank-line mirror; missing passages are reported as coverage warnings and
`no_reference_contexts`, not zeros.
**Alternatives:** keep a single string in metadata (rejected: ambiguous list shape), use only LLM
context precision/recall (rejected: expensive and unavailable with the judge off), block runs with
poor coverage (rejected: import-time blocking hides partial datasets).

## ADR-017 — Evaluation models are resolved from the proxy catalog

**Status:** accepted (2026-12-15).
**Context:** defaults and saved pipelines can pin aliases the proxy has retired (`nvidia-rerank`,
old chat/judge names); a run failed late, after retrieval, and looked like an evaluator bug.
**Decision:** run creation calls `eval_core.model_catalog.resolve_model` against LiteLLM
`GET /v1/model/info` (300 s cache) for the judge and rerank roles. Unserved aliases fall back to
`og-muse-ember-1.1` / `nvidia-nemotron-3.5-rerank-8b` and the replaced name is stored on the run.
`ragas_context_entity_recall_enabled` defaults to false and `eval_row_concurrency` defaults to 4.
**Consequences:** retired aliases do not waste a run; the run explains which model actually scored;
judge-free context metrics cover the ground lost by disabling the slow entity-recall call. A proxy
that is unreachable during creation falls back to the compiled defaults.
**Alternatives:** fix only the `.env` defaults (rejected: saved pipelines and deployments still pin
old names), let the run fail at the proxy (rejected: late failure, misleading diagnosis).

## ADR-018 — Judge failures are recorded and means carry uncertainty

**Status:** accepted (2026-12-15).
**Context:** failed judge calls silently shortened the metric set, and a three-row mean looked as
precise as a forty-row one.
**Decision:** a judge timeout/error is stored as a `judge_timeout`/`judge_error` skip on the metric;
the aggregate adds `judge_failures` and `judge_error_rate` (failed over failed plus scored judge
metrics). Each mean over more than one row also carries `stderr_*` and `ci95_low_*`/`ci95_high_*`.
**Consequences:** the KPI header shows judge failures; the page prints the 95 % interval under the
mean and hides auxiliary keys and BLEU/ROUGE/chrF from the headline grid; failed measurements cannot
look clean.
**Alternatives:** average missing metrics as zero (rejected: dishonest), hide failures (rejected:
unexplained metric gaps), show only means (rejected: false precision).

## ADR-019 — Synthetic regeneration is copy-on-write

**Status:** accepted (2026-12-15).
**Context:** regenerating a synthetic dataset deleted its rows first; once an evaluation had scored
them, `evaluation_run_items_dataset_item_id_fkey` blocked the regenerate and history was at risk.
**Decision:** `Regenerate` creates a new dataset slot (`… · regen <UTC stamp>`), moves the version's
`version_id` link, and releases the previous dataset (`version_id = NULL`); the worker clears only
the target dataset's items before generating. Uploaded re-upload inside a version keeps the explicit
delete-and-replace path (new version required to retain history).
**Consequences:** old rows and evaluation runs survive a regenerate; the dataset list keeps both
rows (the released one has no version link); uploaded replacement remains destructive.
**Alternatives:** keep delete-before-generate and cascade runs (rejected: destroys history), make
every regenerate create a new version (rejected: users wanted a fresh dataset in the same slot).

## ADR-020 — Grafana Cloud observability with redaction, GenAI spans and versioned dashboards

**Status:** accepted (2026-12-15); updated 2026-12-29 for Arize AX, expanded redaction and
  first-sample-safe queries.
**Context:** Phoenix and Langfuse covered trace inspection, but the team needed metrics, logs,
dashboards and alerts in Grafana Cloud without sending prompt/answer text to a shared backend.
Phoenix Cloud was later retired; Arize AX replaced it as the active full-trace backend.
**Decision:** the collector fans full traces to Arize AX (`otlp_grpc/arize`) and Langfuse, a
redacted trace copy (`attributes/redact` removes `input.value`, `output.value`,
`langfuse.trace.input`, `langfuse.trace.output`, `langfuse.observation.input`,
`langfuse.observation.output`, `openinference.span.kind`, `rag.session.transcript`,
`eval.effective_query`, `latency.effective_query`,
`langfuse.observation.metadata.effective_query` and `eval.raw_ragas`) plus OTLP metrics and logs to
Grafana Cloud, and chat spans to rag-api. The apps emit low-cardinality metrics (`rag.*`, `eval.*`,
`gen_ai.client.*`), redacted and truncated logs, and `chat <model>` GenAI CLIENT spans. Four
dashboards (`rag-platform-overview`, `rag-genai-llm`, `rag-offline-evaluation`, `rag-traces`),
seven alert rules and `apply.py` live in `otel/grafana/` and are applied idempotently. Metric
queries use per-series clamped deltas so the first exported sample counts; rate panels use a
1-minute delta/60; alert rules keep `noDataState: OK` for idle traffic.
**Consequences:** latency/token/error/guardrail/eval signals are queryable in Grafana; prompts and
answers never leave the redacted trace path to Grafana; the collector/env must be configured (`otel/.env`)
and apply needs a Grafana service-account token plus Prometheus/Mimir (and Tempo for the Traces
dashboard). Phoenix Cloud endpoints are no longer active.
**Alternatives:** send full traces to Grafana (rejected: data exposure), build dashboards by hand in
the UI (rejected: drift, no review), keep metrics only in Phoenix/Langfuse (rejected: no alerting
stack).

## ADR-021 — Structured RAG reuses the relational store with read-only SQL

**Status:** accepted (2026-12-23).
**Context:** SQL, CSV, Excel, Parquet, JSON and XML sources need exact tabular answers, not text-chunk
similarity. Adding a separate query engine or graph store would duplicate ingestion and isolation.
**Decision:** When `relational_pgvector` is enabled, `structured_loader.py` loads supported
structured files as tables in the product schema beside `chunks` and records table/file/source
metadata in `_structured_tables`; reload/delete purges those tables. Retrieval (`structured`
strategy) inspects columns and sample rows, asks the pipeline chat model for one SQL query,
extracts only a single read-only `SELECT`/`WITH`, rejects writes/DDL/multiple statements, executes on
a read-only connection with `statement_timeout=8000` and a 100-row fetch cap, and answers from the
returned rows. `.sql` source files execute as trusted ingestion scripts in the product schema.
**Consequences:** no new store; structured answers cite the queried source files; table changes
follow the fanout ledger and purge; security depends on trusted `.sql` ingestion and read-only
execution for generated SQL (statement timeout and row cap bound cost). Model quality determines
SQL correctness.
**Alternatives:** a separate DuckDB/warehouse (rejected: duplicate lifecycle), free SQL execution on
the main connection (rejected: mutation risk), chunk-only RAG on tabular text (rejected: poor exact
aggregation).

## ADR-022 — Guard configs are versioned per Knowledge Product like prompt libraries

**Status:** accepted (2026-12-23).
**Context:** Prompt templates became Git-backed libraries per Knowledge Product; guard configs had
only a flat mutable list, so inactive variants and rollback were hard and the Pipeline dropdown
could not be scoped to the Knowledge Product's chosen version.
**Decision:** migration `020` adds `guard_libraries` and `guard_library_versions` (one bare Git repo
per Knowledge Product, numbered versions, branch/tag snapshots, one active pointer). The Guard
Config page edits configs inside a version and commits with `message` + `expected_head`; activation
materializes the active version into `guardrails_configs` (with `knowledge_product_id` and `slug`).
`GET /guardrails/configs?knowledge_product_id=` returns active-version configs, or legacy globals
when no library exists. Pipelines read the materialized row by id.
**Consequences:** editing an inactive version cannot affect chat; activation is the explicit
cutover; version diffs and history are available; the existing `guardrails_configs` table remains
the runtime read surface. A pipeline created against an replaced config id should be checked after
activation; legacy global configs remain readable.
**Alternatives:** a mutable flat list (rejected: no rollback/history), a separate versioned tables
duplicated in chat (rejected: runtime complexity), versioning only in frontend state (rejected:
lost across restarts).

## ADR-023 — Adaptive RAG routes by question complexity

**Status:** accepted (2026-12-23).
**Context:** The `adaptive` pipeline strategy was listed in configuration but had no implementation;
easy questions paid full retrieval cost and multi-hop questions got only one retrieval pass.
**Decision:** migration `020` adds `adaptive` to the ingestion `RagStrategy` enum and
`strategy_config` JSONB holds `adaptive_router_model`, `adaptive_max_retrieval_rounds` and
`adaptive_allow_direct_answer`. `rag_core.adaptive` classifies the question into direct answer,
single-step retrieval or multi-step retrieval; multi-step runs follow-up queries and merges unique
chunks before the final rerank. Direct answer skips retrieval and returns no sources.
**Consequences:** the strategy is selectable wherever a text retrieval store exists (Qdrant or
OpenSearch); `PipelineConfig` carries the strategy settings; offline evaluation measures it through
the same pipeline; routing adds a model call and is nondeterministic unless the router model is
pinned/fixed.
**Alternatives:** always retrieve (rejected: ignores easy questions and multi-hop), a separate
graph/agent framework (rejected: added runtime), deterministic keyword-only routing (rejected:
limited multi-hop detection).

## ADR-024 — Typed ingestion boundary and versioned retrieval cache

**Status:** accepted (2026-12-24).
**Context:** Retrieval called ingestion with ad hoc `httpx` requests in several routes, repeated
pipeline/KP reads on every turn and trace, and had no versioned boundary or invalidation path for
caching retrieval hits.
**Decision:** `shared_contracts` owns request/response (`PipelineRuntimeRead`, `KnowledgeProductRead`)
and store contracts (`storage.py`, `STORE_CONTRACT_VERSION`, `sync_version_key`). Retrieval uses one
pooled, validated `IngestionClient` with a short metadata TTL cache; the resolved pipeline snapshot
is passed into trace/session-close instead of re-fetched. `execute_universal_fanout_sync` results
increment the product's Redis sync version on changed files, and `RAGPipeline.retrieve` caches
non-image retrieval hits under that version plus query/config digest.
**Consequences:** contract drift and malformed upstream payloads fail at the boundary; repeated
turns avoid extra HTTP hops; cache entries expire naturally and are bypassed when the sync version
changes; retrieval caches only retrieval, not generation or guarded answers.
**Alternatives:** keep per-call `httpx` clients (rejected: repeated handshake/duplicate fields),
cache without a version key (rejected: stale hits after resync), cache generated answers (rejected:
guardrails and per-turn model settings must still run).

## ADR-025 — Dataset profiles scope validation and paired offline runs

**Status:** accepted (2026-12-28).
**Context:** A Knowledge Product has one Core benchmark per author/source and multiple strategy
profiles that may share a pipeline. The Dataset Validator previously hid traces for Core profiles
and preview/edit depended on a legacy Fabric profile id; Offline Evaluation showed all Core
profiles at once and could send a row count larger than the clamped count displayed.
**Decision:** Profile type is the scope boundary. Core covers every pipeline of its Knowledge
Product (resolved via `GET /api/pipelines`); strategy covers only its linked `pipeline_slug`.
Synthetic/Manual source tabs filter both Core and strategy profiles. The Validator preview/edit
route accepts the synthetic/manual profile id through `golden_datasets.version_id` (legacy Fabric
ids stay accepted), and its conversation/append queries take one or many slugs. Offline
Evaluation filters both profile types to the selected pipeline's KP and source, shows every
strategy profile linked to the pipeline, and computes
`effectiveRows = min(Rows to test, strategy rows, Core rows)`; that clamped value is sent as
`sample_size` with the Core dataset in `paired_dataset_id`. Single-turn and multi-turn remain
separate runs.
**Consequences:** Core traces expose all KP pipelines and can append from any of them; strategy
traces stay pipeline-scoped; datasets work without a Fabric profile; paired runs always contain the
same clamped count from Core and strategy; preview/edit legacy routes remain compatible.
**Alternatives:** keep Core pipeline-less (rejected: cannot mine KP traces for the shared
benchmark); require Fabric profiles (rejected: breaks when Fabric profiles are absent); split
`Rows to test` between profiles (rejected: small samples lose coverage on both sides).

## ADR-026 — Guardrails datasets are versioned profiles independent of Knowledge Products

**Status:** accepted (2026-12-28).
**Context:** Guard Evaluation needed replaceable, versioned datasets while guard behavior is not
bound to a single Knowledge Product; legacy seed/upload rows had to keep working.
**Decision:** Migration `022_guardrails_dataset_versions` adds `guardrails_dataset_profiles` and
`guardrails_dataset_versions`; each version holds at most one JSON file under
`guardrails_datasets/<profile>/v<version>/<file>` and links its `guardrails_golden_datasets` row
through `profile_id`/`version_id`. The Guardrails Dataset page owns profile/version CRUD, upload
replacement, activation and row preview. Guard Evaluation lists versioned datasets only
(`versioned_only=true`), loads active Guard Config configs for the selected pipeline's KP (legacy
globals fallback), and stores a random-row `sample_size` in `config_snapshot` (default 5).
**Consequences:** upload replacement keeps the existing dataset/runs semantics; activation is only
a profile marker and never filters Guard Evaluation; legacy unversioned seed/upload rows remain
reachable through the legacy routes.
**Alternatives:** bind guardrails datasets to Knowledge Products (rejected: datasets test guards,
not a single corpus); version only the JSON file in MinIO (rejected: rows and runs need DB
identity); make Guard Evaluation filter to the active version (rejected: operators need to score
any uploaded version).

## ADR-027 — Knowledge Product deletion archives linked records

**Status:** accepted (2026-12-28).
**Context:** Deleting a Knowledge Product left prompt libraries, guard libraries and dataset
profiles referencing a product that no longer existed; hard deletion would destroy reusable
version history.
**Decision:** Migration `021_archive_state` adds `archived_at` to `prompt_libraries`,
`guard_libraries` and `synthetic_dataset_profiles`. `POST
/api/internal/knowledge-products/{kp}/archive` stamps those rows, records the product name where
missing, and clears materialized prompt-template/guard-config rows. Normal list endpoints exclude
archived rows; `/archived/:section` and archived list/detail endpoints expose them for inspection
and explicit permanent deletion.
**Consequences:** deleting a KP no longer loses prompt/guard/dataset history; archived items stay
out of normal pickers; permanent deletion is a separate confirmed action.
**Alternatives:** cascade delete (rejected: destructive), leave orphan rows active (rejected:
stale pickers), soft-delete without a viewer (rejected: no way to inspect or purge).

## ADR-028 — Evaluation tiers, deep diagnostics and full prompt pinning

**Status:** accepted (2026-12-28).
**Context:** every offline run paid for slow judge calls even when the operator needed a fast
deterministic check, deep diagnostics were hidden deployment flags, and a run did not record the
prompt version that produced its answers.
**Decision:** `EvalRunConfig.evaluation_tier` is `fast` (deterministic retrieval/non-LLM checks,
LLM judge keys skipped with `tier_fast`), `standard` (core judge suite, respecting
`deep_judge_metrics`) or `deep` (forces context-entity recall and deep diagnostics). Run creation
resolves the pipeline's active prompt template (or explicit `prompt_template_id`) and pins
`prompt_template_id`, `name`, `version_no`, `commit_sha` and `system_prompt` on the run; the worker
passes `system_prompt` into `PipelineConfig` but still excludes the pipeline guardrails config.
Multi-turn rows add conversation-level judge metrics (`conversation_completeness`,
`conversation_relevancy`, `knowledge_retention`) over the generated transcript. Run comparison
(`GET /evaluate/runs/{id}/compare`) and the Performance Leaderboard (`/leaderboard`) compare paired
rows with bootstrap intervals/permutation p-values.
**Consequences:** fast runs avoid judge cost while recording why metrics are absent; standard/deep
runs stay comparable only when tier and pinned prompt are recorded; a prompt change now changes an
offline score and is visible in the run; guardrail behaviour still needs live or Guard Evaluation.
**Alternatives:** keep judge calls always-on (rejected: slow/expensive), store triggers in a
separate prompt-version table only (rejected: run config would lose the exact system prompt), score
only the last answer (rejected: misses conversation failures).

## ADR-029 — Worker telemetry entrypoint and first-sample-safe dashboards

**Status:** accepted (2026-12-29).
**Context:** the retrieval eval worker was often started with the generic `rq worker` CLI, which
bypassed `eval_worker.main:run()`, so `init_metrics()`/`init_logs()` never ran and eval metrics
never reached Grafana. Also, Prometheus `increase()`/`rate()` returned zero for a counter or
histogram observed for the first time after an event, hiding low-traffic turns, eval rows and
alerts.
**Decision:** `python -m eval_worker.main` is the canonical eval-worker command; it initializes
tracing, metrics and logs and selects `SimpleWorker` on Windows. `scripts/dev.sh`,
`scripts/run-worker.sh` and the run docs use it. Grafana range totals and quantiles use per-series
clamped deltas `clamp_min((metric - (metric offset ...)) or metric, 0)`; rate panels use a 1-minute
delta divided by 60; alerts use fixed-window deltas and `noDataState: OK`; counters use
`or vector(0)` where absence means zero.
**Consequences:** eval metrics and logs flow whenever the documented worker entrypoint is used;
the first event after restart counts in dashboards and alerts; idle dashboards/alerts do not raise
false `DatasourceNoData`. A direct `rq worker` invocation remains possible but loses metrics/logs.
**Alternatives:** patch each metric recorder to initialize lazily (rejected: hides startup/config
errors and misses logs), keep `increase()` and document the first-event blind spot (rejected:
alerts on failed eval rows need the first failure), set alerts to fire on `NoData` (rejected:
idle traffic would page).

## ADR-030 — Strategy checks are first-class in every run view

**Status:** accepted (2026-12-29).
**Context:** The evaluator emitted strategy-specific metrics and skips, but optional metadata
skips disappeared silently, legacy runs omitted checks, partial rows read as fully skipped, and
some strategy paths (structured source matching, image-vision embedding/sampling) diverged from
live turns.
**Decision:** `strategy_metrics.extension_metric_names` always names the strategy-appropriate
route, subquery and SQL checks; `strategy_extension_metrics` records explicit `no_expected_*` skips
when metadata is absent. Structured result chunks (`chunk_type="structured"`) match paged expected
sources by name because SQL results have no page. Offline run creation resolves
`image_embedding_model` for `image_vision` and pins pipeline `model_settings`; the worker passes
both into `PipelineConfig`. The UI's selected-run **Strategy checks** panel, Full metrics details,
profile comparison and Leaderboard comparison show strategy metrics by default; partial metrics
render `Partial · reason` with coverage, legacy missing checks render `not_recorded`, and the
Dataset Validator row editor accepts optional strategy metadata.
**Consequences:** every run states which strategy checks scored or why they did not; historical
runs remain transparent without rewriting stored metrics; synthetic rows need no fabricated SQL or
route labels; image-vision and sampled runs match the live assistant path.
**Alternatives:** omit absent optional checks silently (rejected: hides coverage gaps), zero them
(rejected: dishonest), synthesize expected SQL/route labels (rejected: invents ground truth), let
the UI hide strategy metrics behind diagnostics (rejected: strategy behaviour is not a diagnostic).

## ADR-031 — Dataset Validator seeds missing dataset kinds and scopes detail/delete

**Status:** accepted (2026-12-29).
**Context:** The Dataset Validator refused to open a version without datasets and rendered only
kinds already present in the active version, so a profile with traces of a missing kind (for
example Valero single-only active dataset with a multi-turn trace) could not add it; conversation
detail computed `added` across every dataset, and dataset deletion checked only the legacy Fabric
profile id.
**Decision:** Both single-turn and multi-turn kind tabs always render; `Edit dataset` is enabled
whenever an active version exists (zero datasets included), and the first valid trace append for a
kind creates that kind's dataset. `GET /api/dataset-validator/profiles/{id}/conversations/{session_id}`
requires `kind` and computes `added` only against the active-version dataset of that kind. Dataset
preview, row edits and `DELETE /api/dataset-profiles/{id}/datasets/{dataset_id}` use the shared
profile/version scope (legacy Fabric ids still accepted); version-scoped deletion refreshes the
version's `row_count_single`/`row_count_multi` for that kind.
**Consequences:** an active version can be populated completely from traces; missing-kind empty
states replace disabled controls; `added` is consistent between list and detail; trace-created
datasets delete cleanly by profile id and leave accurate version counts.
**Alternatives:** pre-create both kinds for every version (rejected: empty placeholder datasets
bloat storage and Offline Evaluation), leave zero-dataset versions uneditable (rejected: blocks the
first trace add), keep global `added` (rejected: misreports a session already in another kind).

## ADR-032 — Offline Evaluation auto-selects an available kind; factual correctness needs complete references

**Status:** accepted (2026-12-29).
**Context:** Switching from a multi-turn profile to a single-only profile left `kind="multi_turn"`,
hiding coverage cards and showing `— available` even though single-turn datasets existed. Separately,
`factual_correctness` is RAGAS claim-level NLI in both directions; terse Valero ground truths scored
`0` when generated answers added source context, while expanded references can lower recall when
answers omit details.
**Decision:** When the current kind lacks a dataset on either paired profile while the other kind
has datasets, `GoldenEvaluationsPage` switches to the available kind (single-turn preferred); if
neither kind is available the radios remain disabled. Coverage lines (`sources · reference contexts
· answers`) and warning alerts stay under the kind radios. Ground-truth authoring guidance is part
of the evaluation docs: write complete factual answers supported by the source, and treat parsed
claim verdicts with `judge_failures=0` as a reference-alignment result rather than a judge error.
**Consequences:** coverage stays visible after profile/pipeline/source switches; Valero Core and
Strategy ground truths now produce full factual-correctness scores in the verified run; strict
claim NLI remains sensitive to generated-answer wording changes across runs.
**Alternatives:** keep the last selected kind and hide coverage (rejected: hides missing-dataset
state), force single-turn globally (rejected: blocks multi-turn runs), replace factual correctness
with a semantic metric (rejected: changes the benchmark definition; ground-truth quality is the
documented fix).

## ADR-033 — Intentional triad skips are not a run problem; profile source follows availability

**Status:** accepted (2026-12-29).
**Context:** Image-vision runs intentionally skip `context_relevance` and
`response_groundedness` (`image_evidence_not_in_text_context`) because answers use page images.
`diagnose` treated the partial triad as `unknown`, so `_diagnosis_summary` printed “No row produced
a readable score ... run problem” despite scored Answer relevance. Selecting a pipeline whose
profiles exist only under the other author tab also left the page showing “No synthetic profile”
and a disabled run button.
**Decision:** `diagnose` accepts the stored triad skip reasons and returns a `not_applicable`
stage when remaining Answer relevance is scored and missing text-context metrics were skipped for
`image_evidence_not_in_text_context`, `no_contexts` or `refusal_row`. Stage counts/summaries
distinguish page-image skips from missing text-passage skips and never call them a run problem.
The Offline Evaluation page auto-selects the Synthetic/Manual source that has profiles for the
selected pipeline's Knowledge Product.
**Consequences:** RAG triad summaries and per-row diagnosis are accurate for image-vision and
contextless rows; detail page shows `TEXT-CONTEXT SKIPPED: 4`; Valero opens its Manual core and
strategy profiles without a manual tab switch. Grounded failures still outrank intentional skips.
**Alternatives:** report all partial triads as unknown (rejected: false run failures for image
vision), treat image-vision triads as healthy (rejected: only Answer relevance scored), hide the
empty-source tabs (rejected: users can still inspect them), force manual source globally (rejected:
BoB and Structured have synthetic profiles).

## ADR-034 — Keycloak OIDC for browser identity, role-gated APIs and internal service keys

**Status:** accepted (2026-12-30).
**Context:** Both Vite apps called every API with a shared `VITE_API_KEY` exposed in the browser
bundle, and FastAPI only checked `X-API-Key` when configured. There was no user identity or
separation between read/chat, edits/evaluation runs and destructive deletes.
**Decision:** Run Keycloak as an external dev container (`quay.io/keycloak/keycloak:26.4.0`,
`start-dev --import-realm`, host `8081`) and import `keycloak/realm-multi-rag.json`. Both React apps
use `keycloak-js` OIDC Authorization Code + PKCE with public client `rag-web`, render the signed-in
user/sign-out, and send `Authorization: Bearer` through a shared `authFetch`.
`platform_common.auth.verify_request` validates the JWT via realm JWKS (`iss`, `aud=rag-api`, `exp`, RS/ES algorithms),
checks realm/client roles (`rag-viewer` read/chat, `rag-editor` writes/eval runs, `rag-admin`
deletes/archive), and still accepts `X-API-Key` for workers/internal calls. Browser `VITE_*_API_KEY`
variables are removed; file previews/downloads fetch authenticated blobs because browser media
elements cannot attach a bearer header. Keycloak is the identity layer only; KP/org ownership is a
later phase.
**Consequences:** Shared workspace with user identity, SSO across both UIs and auditable role gates;
browser bundles no longer contain the shared API key; local realm contains dev-only users that must
be removed for production. Tests override `KEYCLOAK_ENABLED=false` / `API_KEY=""` for legacy open
unit fixtures, while `test_auth.py` covers token validation, role matrix and public paths.
**Alternatives:** validate JWT in each frontend (rejected: forgeable), call Keycloak Admin API per
request (rejected: latency), keep browser API key (rejected: exposed shared secret), cookie BFF
session (deferred: requires CSRF/extra gateway).

## Recreate checklist

- [ ] Each decision above is reflected in code or configuration, not only in prose.
- [ ] A reversed decision updates its ADR status instead of deleting it.
- [ ] New structural choices are appended with the next number.
