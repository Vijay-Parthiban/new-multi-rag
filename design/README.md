# new-multi-rag — Software Design Document (agent-ready)

This folder is the design and implementation specification for the `new-multi-rag` platform. It is
written so a coding agent can recreate both projects, database schemas, services and frontends
from these documents plus the repository.

**Last updated:** 2026-12-28. The design follows arc42 for architecture, IEEE 1016 viewpoints for
the design description, ADRs for decisions, and AGENTS.md conventions for agent instructions
(see `outputs/agent-ready-sdd-brief.md` for why).

## How to use this folder

| Role | Start at |
|---|---|
| Coding agent (Claude Code, Codex, Cursor, Gemini CLI) | `AGENTS.md`, then `01` → `14` in order |
| Human reviewer | `01`, `02`, `03`, `15` |
| Implementer of one feature | the matching spec (`07`-`11`) plus `13` and `14` |
| Operator | `12` |

The intended workflow is spec-driven:

1. Read `AGENTS.md` for commands, constraints and definition of done.
2. Read `01` and `02` to fix the goals and the solution strategy.
3. Build structure from `03`, `04`, `05` (components, runtime flows, data).
4. Implement contracts from `06`-`11` (APIs, pipeline, chat, guardrails, evaluation, frontend).
5. Stand the system up from `12` and prove it with `13`.
6. Track progress against `14` and record new trade-offs in `15`.

Do not skip `05` and `06`: an implementation that guesses the schema or the endpoint shapes will
not interoperate with the frontends documented in `11`.

## Document map

| File | Viewpoint | Content |
|---|---|---|
| `01-context-and-requirements.md` | arc42 §1-3, IEEE 1016 context | Goals, stakeholders, quality goals, constraints, context diagram, scope |
| `02-solution-strategy.md` | arc42 §4 | The core ideas: two services, shared data tier, LiteLLM gateway, per-product stores, dataset fabric, evaluation worker |
| `03-building-blocks.md` | arc42 §5 / C4 L2-L3 | Monorepo tree, components, responsibilities, dependency rules |
| `04-runtime-scenarios.md` | arc42 §6 | Ingestion sync, chat turn, offline evaluation, guard evaluation, dataset authoring, synthetic generation |
| `05-data-model.md` | IEEE 1016 data view | Every table in both databases, enums, migrations, storage naming |
| `06-api-contracts.md` | IEEE 1016 interface view | Every HTTP endpoint grouped by service, error codes, callers |
| `07-ingestion-spec.md` | Component spec | Sources, parsing, chunking, profiles, fanout, destinations, purge |
| `08-retrieval-chat-spec.md` | Component spec | Retrieval modes, rerank, prompt, generation, memory, assistant endpoints |
| `09-guardrails-spec.md` | Component spec | Validator catalog, `on_fail`, traces, guard evaluation modes and metrics |
| `10-evaluation-spec.md` | Component spec | Dataset contract, offline metrics, skip rules, synthesis, validator, online metrics |
| `11-frontend-spec.md` | UI spec | Pages, routes, API clients, state, styling, accessibility |
| `12-deployment-and-ops.md` | arc42 §7 | Topology, compose, env matrix, run order, observability, failure modes |
| `13-testing-and-acceptance.md` | arc42 §10 | Suites, commands, known baseline, feature acceptance matrix |
| `14-implementation-plan.md` | IEEE 1016 implementation view | Ordered milestones, file-level tasks, current status |
| `15-decisions.md` | arc42 §9 | ADR log with context, decision and consequences |
| `AGENTS.md` | Agent instructions | Setup, commands, code style, guardrails, definition of done |

## Non-negotiables

These come from the running system and break the platform if ignored.

1. **One schema, two write paths.** Ingestion writes chunks and vectors; retrieval only reads. No
   retrieval code writes a vector store.
2. **Per-product isolation.** Every Knowledge Product owns `kp_<slug>_<id8>` in Qdrant and
   OpenSearch, and its own Postgres schema for relational chunks.
3. **Datasets are not corpus.** Dataset files live in `dataset-fabric`; no source may list it, or
   the ingestion fanout will chunk a question set into the product's stores.
4. **LiteLLM is the only model gateway.** No SDK talks to a provider directly; model names are the
   proxy's names.
5. **A metric with no input is absent with a reason, never zero.** Guardrails and offline
   evaluation both follow this rule. Judge failures are recorded (`judge_timeout` / `judge_error`)
   and counted (`judge_failures`, `judge_error_rate`); gold passages in `reference_contexts`
   score the judge-free `nonllm_context_*` pair.
6. **Guardrail actions are data.** `fix` repairs and continues; `noop` and `exception` stop the
   turn. Never hard-code a block decision.
7. **One evaluation worker.** Two workers with different code versions produce inconsistent runs.
8. **Evaluation models are resolved against LiteLLM's catalog.** A retired judge or rerank alias
   is replaced from `GET /v1/model/info` and the replaced name is stored on the run.
9. **Synthetic regeneration is copy-on-write.** A regenerate creates a new dataset slot and moves
   the version link; the old dataset and its evaluation runs remain.
10. **Configuration libraries are Git-backed and activate by materialization.** Prompt libraries
    and guard-config libraries each belong to one Knowledge Product, hold editable numbered
    versions, and materialize only the active version into the runtime tables. Pipeline
    dropdowns read the active version only.
11. **Structured files live in the relational schema.** When a product enables
    `relational_pgvector`, structured formats (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`,
    `.json`, `.xml`) load as tables beside `chunks` with metadata in `_structured_tables`.
    Structured RAG generates one read-only query against those tables; `.sql` files are trusted
    ingestion input executed in the product schema.
12. **Cross-service reads are typed and cache-versioned.** Retrieval-to-ingestion HTTP goes
    through `rag_shared.ingestion_client.IngestionClient` and validates shared wire contracts;
    store writes carry `STORE_CONTRACT_VERSION`, and ingestion bumps `knowledge:sync:version:<kp>`
    so retrieval result-cache entries become unreachable after file changes. Generation,
    guardrails and session memory are never cached as retrieval hits.
13. **Profile scope is explicit.** A Core dataset profile covers every pipeline on its Knowledge
    Product; a strategy profile covers only its linked pipeline. Dataset Validator traces, row
    edits and dataset deletion follow that scope (preview/edit/delete use the synthetic/manual
    profile/version when no Fabric profile exists), both kinds remain selectable and can be created
    from a trace, conversation detail `added` is kind-scoped, and Offline Evaluation samples Core
    and the linked strategy profile together for the chosen source tab, clamping `Rows to test` to
    the smaller dataset and auto-selecting an available kind when the chosen kind disappears.
14. **Ground truth must match the answer's claim scope.** `factual_correctness` is strict
    bidirectional claim NLI over `ground_truth_answer`; use complete factual references, not terse
    fact fragments, and read a parsed zero as reference alignment rather than judge failure.

## Relationship to other documentation

- `vijay-docs/` holds the per-page product documentation (what a user sees, which endpoint each
  page calls). The design set here is the build specification; the page docs are the usage
  reference.
- `outputs/` holds research briefs and their provenance.
- `otel/grafana/` holds the Grafana dashboards, alert rules and the API apply script; its README is
  the operator guide.
