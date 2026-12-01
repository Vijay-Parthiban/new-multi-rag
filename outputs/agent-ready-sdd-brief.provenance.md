# Provenance — agent-ready-sdd-brief.md

Produced 2026-12-01. Every external claim maps to a source below; the structure is a decision, not a
web fact.

## How the evidence was gathered

| Step | Action | Used for |
|---|---|---|
| Web | read `https://arc42.org/overview` | the twelve arc42 sections |
| Web | read `https://agents.md/` | AGENTS.md purpose, conventions, nearest-file rule |
| Web | read `https://c4model.com/` | C4 abstractions and diagram levels |
| Web | search result incl. `https://standards.ieee.org/ieee/1016/4502` and `https://github.com/github/spec-kit` | IEEE 1016's scope; Spec Kit's spec→plan→tasks workflow |
| Code | `README.md`, `scripts/dev.sh`, `pyproject.toml` files, `docker-compose.yaml`, route/model dirs | stack, commands, ports, tables used in the folder plan |
| Docs | `vijay-docs/` (current page docs), the old `design/software-design.md` monolith (removed after its content was carried into the new chapters) | content carried into the new chapters |

## Claim → evidence

| Claim | Evidence | Type |
|---|---|---|
| IEEE 1016 fixes the information content and viewpoints of a design description, not a layout | IEEE 1016 abstract (standards.ieee.org page in search results) | web |
| arc42 has twelve sections from goals to glossary, tailorable | arc42 overview page, section list | web |
| C4 defines system context, container, component and code levels, notation-independent | c4model.com home page | web |
| AGENTS.md is a Markdown, tool-agnostic instruction file; nearest file wins; no required fields | agents.md, FAQ and "How to use" | web |
| Spec Kit drives a specification through plan and tasks with agent commands | github/spec-kit repository summary and quickstart result | web |
| ADR format is status, context, decision, consequences | Nygard's article (well-known format; not re-read for this brief) | standard |
| The repository splits into two projects plus shared libs, guardrails service and otel | top-level `ls`, `scripts/dev.sh` | code |
| Ports 8007/8001/5173/5174/18000/4000 and the container list | `dev.sh` usage, `config.py`, `settings.py` | code |
| Retrieval backend is a uv workspace with eight libs and two apps | root `pyproject.toml` members and pythonpath | code |
| Frontend stack is React 19, react-router 7, Vite 6, TypeScript 5.7 | both `package.json` files | code |
| Table counts and names in `05` come from the model modules | `rg __tablename__` on both model trees | code |
| The design folder built here is the structure in the mapping table | `design/` files created today | code |

## External sources

| Id | URL | Claim |
|---|---|---|
| W1 | https://standards.ieee.org/ieee/1016/4502 | IEEE 1016-2009 scope: information content of a software design description |
| W2 | https://arc42.org/overview | Twelve sections and their purposes |
| W3 | https://c4model.com/ | C4 abstractions and diagram set |
| W4 | https://agents.md/ | AGENTS.md format, conventions, nearest-file precedence |
| W5 | https://github.com/github/spec-kit | Spec-driven workflow for coding agents |
| W6 | https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions | ADR record format |

## Not verified by execution

- No new environment was stood up from `design/` in this session. The folder is built from the
  running system's code and docs; the recreation test is the next real check.
- The IEEE 1016 page was read through a search result snippet, not the paid standard text; the
  viewpoint list in the brief is the commonly published set, not a quotation.
- Spec Kit was read through its repository summary, not by running its commands.

## Design decisions taken (not web claims)

1. One file per arc42 section, with IEEE 1016 viewpoints folded into the matching section.
2. `AGENTS.md` at the design root rather than the repository root, so the design folder is portable;
   a repo-root file can import it or copy its sections.
3. The rail/guard and evaluation specs are separate chapters because their contracts are large
   enough to be their own source of truth.
4. Acceptance checks live with the plan (`14`) and the commands with the tests (`13`), so an agent
   never needs to infer "done".
