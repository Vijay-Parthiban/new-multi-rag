# 02 — Solution Strategy

Purpose: state the handful of ideas the whole system is built on, so an implementer makes the same
choices without rediscovering them.

## 1. Two services, one data tier

Ingestion and retrieval are separate applications with separate databases, joined by a shared data
tier (MinIO, Qdrant, OpenSearch, Redis) and by the ingestion API. Retrieval never writes a vector.
This split lets the ingestion side scan, parse and embed slowly while chat stays responsive, and it
makes "who wrote this chunk" unambiguous.

**Alternative rejected:** one service with an ingest endpoint. It couples a long fanout job to the
chat process and lets a bug in one corrupt the other's runtime state.

## 2. Per-Knowledge-Product stores

A product is the isolation unit. Every product owns a Qdrant collection, an OpenSearch index, a
Postgres schema (relational chunks) and a RedisVL prefix, all named `kp_<slug>_<id8>`. A pipeline
belongs to a product and reads only those stores. Deleting a product purges all four.

**Consequence:** a new product costs storage, not configuration. Two products can use different
chunking, modalities and embedding models without interference.

## 3. One model gateway

Every model call — chat, embeddings, rerank, judge — goes through LiteLLM. The proxy's model list
is the deployment's vocabulary. Keys, retries, fallbacks and quotas live in the proxy, not in the
code. The code holds model *names*, never provider SDK configurations.

**Consequence:** an EOL model is a configuration error with a clear HTTP status, and switching a
model is a config edit plus, for embeddings, a re-index. Offline evaluation does not trust a name
blindly: before creating a run it resolves the judge and rerank roles against `GET /v1/model/info`,
falls back to a live served model, and stores the replaced alias on the run.

## 4. Profiles make ingestion reproducible

An Ingestion Profile carries `chunk_strategy`, `chunk_config`, `modality_mode`,
`text_embedding_model`, `image_embedding_model` and the enabled destinations. A product references
a profile; Apply Profile copies it, computes a fingerprint of the settings that decide what a
writer produces, and purges the destinations when the fingerprint changes. Re-indexing after a
model change is therefore one action, not a manual wipe.

## 5. Datasets are a separate namespace

Golden datasets, uploaded datasets and generated datasets live in the `dataset-fabric` bucket and
in the retrieval database. No ingestion source lists that bucket, so a dataset can never become
corpus. The evaluation worker reads dataset rows from `golden_dataset_items`, never from MinIO, so
an object move cannot break a run.

## 6. Evaluation is a worker, not a request

Every long job runs on RQ: online chat metrics on the `eval` queue, offline evaluation rows, guard
evaluation rows, synthetic generation. The API writes a row, enqueues, and returns; the page polls.
This keeps request latency bounded and lets a crashed worker leave partial results that are
visible rather than a hung request. Guard evaluation exposes `service` and `pipeline` modes; the
page's `Both` option submits two sequential runs rather than a third stored mode.

**Consequence:** one worker process per queue, and exactly one `eval` worker in a dev deployment.

## 7. Honest metrics

A metric with no input is absent with a reason (`no_expected_sources`, `no_reference`,
`no_reference_contexts`, `no_contexts`, `refusal_row`, `tier_fast`, `ragas_disabled`,
`not_reasoning_strategy`, `not_self_reflective`, `grader_fail_open`, `grader_unavailable`,
`grounding_unavailable`, `image_evidence_not_in_text_context`, `no_adaptive_queries`,
`no_expected_pages`, `no_visual_citations`, `route_unavailable`, `no_expected_route`,
`no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables`,
`no_expected_columns`), and the aggregate carries coverage per stage. A metric with partial rows
shows `Partial · reason`; legacy strategy checks show `not_recorded`. A judge timeout or error is
recorded as `judge_timeout` / `judge_error`, counted in `judge_failures` and `judge_error_rate`,
and never disappears from the denominator. `factual_correctness` is strict bidirectional claim NLI
over `ground_truth_answer`; complete factual references are required and parsed zeros are
reference-alignment results, not judge failures. Means over more than one row carry `stderr_*` and a
95 % interval (`ci95_low_*` / `ci95_high_*`), and the dataset coverage preview states what a
dataset can score before a run starts. Guard evaluation
extends the rule: a rail the config does not select is skipped, and a rail hidden behind an
earlier block is unverified, never a miss. This trades a clean dashboard for a truthful one, and
it is the reason the platform can be audited.

## 8. Guardrail actions are data

`on_fail` lives in each guard's settings: `fix` continues only when the service reports a repair
(`repaired: true`), while `noop`, `exception`, an error or a failed repair stop the turn. The
client's `check_blocked(results, settings)` implements exactly that rule, and both the chat route
and the evaluation use it. A policy change is a config edit, never a code change.

## 9. Two web apps, one stack

Both frontends are React 19 + Vite 6 + TypeScript with plain CSS and a small hand-written API
client. No state library: local state plus polling suits a tool with one operator. The design
tokens in `index.css` give light and dark mode from one set of variables.

## 10. Documentation as a build artifact

The design is a folder of Markdown files with arc42 views, ADRs and an AGENTS.md. The same files
serve humans and coding agents: the page docs in `vijay-docs/` state what a user sees, these files
state what to build.

## 11. Structured data and configuration libraries

Structured RAG keeps the queryable data in the existing relational destination: `.sql`, `.csv`,
`.xlsx`/`.xls`, `.parquet`, `.json` and `.xml` files are loaded into tables in the product's
Postgres schema beside `chunks`, with file/table metadata in `_structured_tables`. The retrieval
side inspects that schema, generates one read-only `SELECT`/`WITH`, and executes it with a
read-only connection, statement timeout and row cap. This reuses the per-product isolation model
and avoids a separate graph or vector path for tabular data.

Prompt templates and guard configurations use the same per-Knowledge-Product Git library model:
numbered versions are editable commits, and activation materializes the active version into the
runtime table (`prompt_templates` or `guardrails_configs`). Pipeline dropdowns query only the
active version, so editing an inactive version cannot silently change live pipelines.

## Technology choices

| Concern | Choice | Why |
|---|---|---|
| Backend framework | FastAPI + Pydantic v2 | Typed request/response contracts, OpenAPI for free |
| ORM | SQLAlchemy 2 | Async in ingestion (many concurrent file jobs), sync in retrieval (read-mostly) |
| Migrations | Alembic, one revision per change | Reproducible schema, boot-time idempotence |
| Jobs | RQ + Redis | Small footprint, simple retries, one queue per concern |
| Dense store | Qdrant | Per-collection isolation, dense+sparse query in one call |
| Lexical store | OpenSearch | BM25 over the same product scope |
| Relational chunks | Postgres schema per product | SQL over chunks without leaving the platform DB |
| Cache | RedisVL | Summary and cache records beside session memory |
| Objects | MinIO | S3-compatible, local, one bucket per source |
| Guardrails | NeMo Guardrails + Guardrails AI in one service | Rails at phases, validators for PII/toxicity/ban |
| Structured ingestion/query | pandas + openpyxl + pyarrow; PostgreSQL read-only SQL | Reuse the product relational store; no separate structured index |
| Config libraries | Dulwich bare Git repos per Knowledge Product | Versioned edits, diff, activation and audit for prompts and guard configs |
| Evaluation | RAGAS + DeepEval + deterministic metrics + LiteLLM model catalog | Judge and judge-free metrics, the synthesizer and model-role resolution in one stack |
| Observability | OpenTelemetry → Arize AX / Langfuse / Grafana Cloud | Full traces to Arize AX/Langfuse, a redacted trace copy (including eval query fields), metrics and logs to Grafana Cloud; four dashboards and alerts in `otel/grafana/` |

## Cross-cutting conventions

- Identifiers: UUIDv4 primary keys; `created_at` server defaults; UTC everywhere.
- Errors: HTTP status + JSON `detail`; domain codes inside `detail.code` where a client branches.
- Logging: module logger, INFO for lifecycle, WARNING for fail-open events, exception logs with
  context (run id, row id, model). `rag_shared.logs` also exports lines over OTLP after redacting
  bearer tokens and credential pairs and truncating a message over 8000 characters; prompts and
  answers are not logged.
- Secrets: environment only; `.env`, `.env.local`, `.env.guardrails`, ignored `otel/.env`, and
  `GRAFANA_URL` / `GRAFANA_API_TOKEN` for Grafana provisioning (root `.env.grafana` is ignored).
- Time: durations in milliseconds, stored as `int` in metrics blocks.

## Recreate checklist

- [ ] Two services with separate DBs and a shared object/vector tier.
- [ ] Product-scoped store names everywhere.
- [ ] One LiteLLM client per service; no provider SDK settings in code.
- [ ] Profiles with a fingerprint and purge-on-change.
- [ ] Dataset namespace excluded from ingestion.
- [ ] RQ for every long job; the API only writes and enqueues.
- [ ] Skipped metrics carry reasons; judge failures are counted; coverage, standard error and a 95 % interval are stored.
- [ ] A dataset coverage preview lists what each metric family can score before a run starts.
- [ ] Judge and rerank aliases are resolved from LiteLLM `/v1/model/info`; replacements are stored on the run.
- [ ] Guard decisions read `on_fail`; Both mode is two runs.
- [ ] The collector exports traces, metrics and logs to Arize AX, Langfuse and Grafana Cloud; the four Grafana dashboards and seven alert rules apply from `otel/grafana/`.
- [ ] React 19 + Vite + TypeScript with the documented client and tokens.
