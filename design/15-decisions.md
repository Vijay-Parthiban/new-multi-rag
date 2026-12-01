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
with `no_expected_sources`, `no_reference` or `no_contexts`; the aggregate stores coverage per
stage; the page says "Not scored".
**Consequences:** dashboards show what was measured; averages cover only the rows that had the
input.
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

## ADR-015 — Rerank stays optional and off until a live model exists

**Status:** accepted (operational).
**Context:** `nvidia-rerank` is EOL; the alternative Hugging Face rerankers are unreachable from
the proxy.
**Decision:** the pipeline setting stays, the default deployment runs with rerank disabled, and a
pipeline may name a live rerank model later.
**Consequences:** retrieval quality relies on fusion and on the top-k cut; enabling a dead model
fails the turn.
**Alternatives:** remove rerank (rejected: the contract is useful once a model is available).

## Recreate checklist

- [ ] Each decision above is reflected in code or configuration, not only in prose.
- [ ] A reversed decision updates its ADR status instead of deleting it.
- [ ] New structural choices are appended with the next number.
