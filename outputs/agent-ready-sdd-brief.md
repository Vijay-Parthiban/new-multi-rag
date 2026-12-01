# An agent-recreatable Software Design Document: standard, structure, and the folder built for `new-multi-rag`

## The question

Which professional standard should an SDD follow if a coding agent — Claude Code, Codex, Cursor,
Gemini CLI — must recreate the system in a new environment, and what does that folder look like?

## What the standards actually provide

| Standard | What it fixes | What it does not fix |
|---|---|---|
| **IEEE 1016-2009**, Software Design Descriptions | The information content of a design description and its viewpoints: context, composition, logical, dependency, interface, data, interaction, state dynamics, resource; plus the rationale that every design element exists for a reason | A file layout, a diagramming notation, or anything about tooling |
| **arc42** | Twelve practical sections: goals and constraints, context and scope, solution strategy, building block view, runtime view, deployment view, crosscutting concepts, decisions, quality requirements, risks, glossary | Detailed interface and data schemas; agent instructions |
| **C4 model** | Hierarchical abstractions and diagrams: system context, containers, components, code; dynamic and deployment views; notation-independent | Content that is not a diagram |
| **ADR (Nygard)** | One decision per record: status, context, decision, consequences | How to collect the records into a document |
| **AGENTS.md** | A predictable, tool-agnostic place for build/test commands, style rules and gotchas; nested files, closest wins; plain Markdown | Architecture content |
| **GitHub Spec Kit** | A spec-driven workflow for agents: a specification carried through plan and tasks, in commands the agent runs | A domain-specific design |

None of them alone is sufficient. IEEE 1016 says what facts to state, arc42 says how to arrange
them, C4 says how to draw them, ADRs preserve the reasoning, AGENTS.md tells the agent how to
operate, and Spec Kit supplies the order of work.

## The adopted structure

`design/` combines them, and each chapter names its source standard:

| File | Standard | Purpose |
|---|---|---|
| `README.md` | Spec Kit entry point | Doc map, intended reading order, non-negotiables |
| `AGENTS.md` | AGENTS.md convention | Commands, ports, code rules, invariants, definition of done |
| `01-context-and-requirements.md` | arc42 §1-3, IEEE 1016 context | Goals, stakeholders, quality goals, constraints, C4 L1 context, requirement IDs, scope, glossary |
| `02-solution-strategy.md` | arc42 §4 | Ten core ideas, rejected alternatives, technology table |
| `03-building-blocks.md` | arc42 §5, IEEE 1016 composition, C4 L2-L3 | Monorepo tree, component responsibilities, dependency rules |
| `04-runtime-scenarios.md` | arc42 §6, IEEE 1016 interaction | Six named flows with the functions and tables each step touches |
| `05-data-model.md` | IEEE 1016 data view | Every table in both databases, enums, migrations, storage naming |
| `06-api-contracts.md` | IEEE 1016 interface view | Every endpoint, its request/response shape, error codes and caller |
| `07-ingestion-spec.md` | Component spec | Parsing, chunking, profiles, fanout, destinations, purge |
| `08-retrieval-chat-spec.md` | Component spec | Retrieval modes, rerank, prompt, generation, memory, assistant endpoints |
| `09-guardrails-spec.md` | Component spec | Catalogue, `on_fail`, traces, evaluation modes and metrics |
| `10-evaluation-spec.md` | Component spec | Dataset contract, metric catalogue, skip rules, synthesis, validator |
| `11-frontend-spec.md` | IEEE 1016 UI view | Pages, routes, API clients, state, styling, accessibility |
| `12-deployment-and-ops.md` | arc42 §7 | Topology, compose, env matrix, run order, failure modes |
| `13-testing-and-acceptance.md` | arc42 §10 | Suites, commands, baseline, per-feature acceptance matrix |
| `14-implementation-plan.md` | IEEE 1016 implementation view | Ordered milestones, acceptance, current status, known gaps |
| `15-decisions.md` | ADR | Fifteen decisions with context, decision, consequences, alternatives |

Precedence for an implementer: requirements (`01`) over strategy (`02`) over specs (`07`-`11`) over
plan (`14`). A conflict is resolved upward.

## Why this is agent-usable

1. **A single entry point with an order.** `README.md` and `AGENTS.md` tell the agent what to read
   first, so it does not start from a 700-line monolith and guess.
2. **Operable commands.** Every command in `AGENTS.md` and `12` is copy-pasteable: `uv sync
   --all-packages`, `rag-db-migrate`, the `SimpleWorker` rule, the port map.
3. **Contracts, not prose.** `06` lists endpoints and error codes; `05` lists tables and columns;
   `10` lists field names and skip reasons. An agent can generate code that compiles against them.
4. **Invariants stated once.** The seven rules in `README.md` are the properties a generated
   implementation must preserve (write ownership, per-product stores, dataset namespace, one
   gateway, absent-not-zero metrics, data-driven guard actions, one eval worker).
5. **Acceptance per milestone.** `14` pairs every milestone with a check, so "done" is observable,
   and `13` supplies the commands.
6. **Decisions carry their alternatives.** `15` tells the agent which designs were rejected, which
   is what prevents it from re-introducing a rejected pattern.

## What is deliberately left out

- Formal UML. The runtime flows are ASCII sequences with exact function names, which an agent reads
  more reliably than an image.
- A quality tree beyond the six quality goals in `01`. The system is a single-operator internal
  tool; a full quality-attribute scenario catalogue would be fiction.
- A line-by-line code listing. The repository is the implementation; the design states the
  contracts, invariants and order.

## Risks of this approach

1. **Drift.** A design set is only valid while it matches the code. The definition of done in
   `AGENTS.md` makes updating the design part of a change, not an afterthought.
2. **Security assumptions are implicit.** The deployment trusts its network; `01` states this as an
   out-of-scope item rather than letting an agent invent authentication.
3. **Third-party EOL.** The model catalogue changed twice during this project; `15` ADR-012 records
   the rule so a new environment does not pick a dead model.

## Sources

- IEEE 1016-2009, Software Design Descriptions:
  https://standards.ieee.org/ieee/1016/4502
- arc42, the twelve sections: https://arc42.org/overview
- C4 model, abstractions and diagrams: https://c4model.com/
- AGENTS.md, the open agent-instruction format: https://agents.md/
- GitHub Spec Kit, spec-driven development for agents: https://github.com/github/spec-kit
- ADR format (Nygard): https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions
