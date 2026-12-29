# 14 — Guard Config

**Sidebar label:** Guard Config · **Route:** `/guardrails/config` · **Component:** `frontend/src/pages/GuardrailsConfigPage.tsx`

## 1. Purpose and route

The page manages **one Git-backed guard library per Knowledge Product**. A library has numbered
**versions**, and each version holds an editable set of guard configurations. Creating, editing or
deleting a config under a selected version commits that version to its Git branch; activating a
version materializes its configs into `guardrails_configs`, which is what Chat and Guard
Evaluation read.

A guard config selects a subset of the guards `guardrails-service` exposes, the chat phases they
apply to (`input`, `retrieval`, `output`; a validator uses `both`), and the parameters of every
selected guard, including `on_fail`. The page is catalog-driven: the form is generated from
`GET /guardrails/guards`, which proxies the service catalog.

The **Pipelines** page requests guard configs for the selected Knowledge Product. For a product
with a guard library, only configs from its **active version** are returned; inactive-version
configs never appear in the Create Pipeline or Edit Pipeline Guardrails Config dropdown.

`AppLayout.tsx` mounts the page for `path === "/guardrails/config"`. Requests go to `RAG_API_URL`
(port `8001`); the judge-model list comes from the ingestion API on `8007`.

Guard libraries whose Knowledge Product was deleted are stamped `archived_at` and removed from the
normal picker. The page's `Archived` link opens `/archived/guard-configs`, where archived versions
can be inspected and permanently deleted.

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| [icon] Guard Configuration                         [Refresh] [New version]       |
|  "Choose the checks that run on every chat turn, and set what happens when a      |
|   check fails."                                               [New Config]         |
+----------------------------------------------------------------------------------+
| Knowledge Product [ my-resumes-kp v ]                                             |
+----------------------------------------------------------------------------------+
| Library header: product name · N versions · active vX (M configs)                 |
+----------------------------------------------------------+-----------------------+
| vX ACTIVE latest version                  [Activate]      | Versions          N   |
| Commit message / Author / Created / Git tag + short SHA   | vN ...                |
| Changes vs vN-1 (expandable unified diff)                 | vX ACTIVE             |
|                                                           |                       |
| Config cards: name, mode, guard chips, active state       |                       |
| [Edit] [Delete]                                           |                       |
+----------------------------------------------------------+-----------------------+
```

- Selecting a Knowledge Product opens its library. With no library, a creation panel offers
  **Create guard library** and optionally imports existing global (`knowledge_product_id IS NULL`)
  configs; imported configs keep their UUIDs so existing pipelines keep working.
- The selected version defaults to the active version, or the latest version if none is active.
  The rail lists versions newest-first with active badge, latest commit message, author, relative
  time, short SHA and config count. Every version is selectable and editable.
- **New version** opens a modal with a base-version selector (defaults to selected/active version)
  and a required version message. The new version starts as a copy of that snapshot and is not
  active until **Activate version** is pressed.
- **New Config** and **Edit** open the form under the selected version. **Delete** asks for a
  commit message.
- The config form has `Name`, optional `Description`, one **LLM judge** dropdown, a validator
  picker grouped by category, per-guard settings with `on_fail`, `Mode`
  (`input`/`output`/`both`), and a required **Commit message**. Saving commits to the selected
  version; if that version is active, materialized `guardrails_configs` update immediately.
- The expanded `Changes vs vN-1` view calls the diff endpoint and shows a unified diff for added,
  updated or deleted configs.
- **LLM judge** is one dropdown for the whole config over chat models (`model_kind=chat`). Leaving
  it at the service default stores no value; picking a model writes `model` into every selected
  guard that has a `model` parameter. Each guard keeps its own policy and `on_fail`.
- `on_fail`: `Block the request` (`noop`, default), `Block and raise an error` (`exception`), or
  `Repair the text and continue` (`fix`, only some guards support it). A missing settings entry
  takes `noop` and blocks.
- A saved guard no longer in the catalog remains visible as "Not in the catalog"; `template_scope`
  is frozen (`runtime_filled`) because its policy arrives from the pipeline's prompt template.

The catalog holds nine guards:

| id | Label | kind | phase | Parameters |
|---|---|---|---|---|
| `ban_list` | Ban List | local | both | `banned_words` (list, required), `max_l_dist` (0–5, default 0) |
| `toxic_language` | Toxic Language | llm | both | `threshold` (0–1, default 0.5), `model` |
| `self_check_input` | Self Check Input | llm | input | `policy`, `model` |
| `template_scope` | Template Scope | llm | input | `policy` (runtime-filled), `model` |
| `jailbreak_heuristics` | Jailbreak Heuristics | llm | input | `policy`, `model` |
| `self_check_output` | Self Check Output | llm | output | `policy`, `model` |
| `detect_pii` | PII Detection | model | both | `pii_entities` (18 options, defaults EMAIL/PHONE/CREDIT_CARD/US_SSN/IP) |
| `pii_retrieval` | PII in Retrieved Chunks | model | retrieval | `pii_entities`, `score_threshold` (0–1, default 0.2) |
| `self_check_facts` | Fact Check Against Sources | llm | output | `policy`, `model` |

## 3. API endpoints used

Guard libraries (`8001`, prefix `/api/guard-libraries`):

| Method | Path | Body / response |
|---|---|---|
| `GET` | `/api/guard-libraries?knowledge_product_id=` | `GuardLibrary[]` |
| `GET` | `/api/guard-libraries/archived` | `GuardLibraryDetail[]` archived with deleted products |
| `GET` | `/api/guard-libraries/archived/{library_id}/versions/{version_id}` | archived version detail from Git |
| `POST` | `/api/guard-libraries` | `{knowledge_product_id, import_config_ids[]}` → `GuardLibraryDetail`, 201 |
| `GET` | `/api/guard-libraries/{library_id}` | `GuardLibraryDetail {library, versions, head_version_id}` |
| `DELETE` | `/api/guard-libraries/{library_id}` | 204; permanently removes an archived library only |
| `POST` | `/api/guard-libraries/{library_id}/versions` | `{base_version_id?, message}` → new inactive version |
| `GET` | `/api/guard-libraries/{library_id}/versions/{version_id}` | `{version, configs[]}` from the version snapshot |
| `POST` | `/api/guard-libraries/{library_id}/versions/{version_id}/activate` | moves active pointer and materializes configs |
| `GET` | `/api/guard-libraries/{library_id}/versions/{version_id}/diff?against={version_id}` | `{from_version, to_version, changes[]}` |
| `POST` | `/api/guard-libraries/{library_id}/versions/{version_id}/configs` | `{name, description?, guards[], mode, settings, message, expected_head}` → `{version, config}`, 201 |
| `PUT` | `/api/guard-libraries/{library_id}/versions/{version_id}/configs/{config_id}` | same fields, optional partial update, `message`, `expected_head` → `{version, config}` |
| `DELETE` | `/api/guard-libraries/{library_id}/versions/{version_id}/configs/{config_id}` | `{message, expected_head}` → `{version, deleted_config_id}` |

Materialized/read routes (`8001`, prefix `/guardrails`):

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/guardrails/guards` | Service catalog proxied |
| `GET` | `/guardrails/on-fail-options` | `noop`, `exception`, `fix` |
| `GET` | `/guardrails/configs?knowledge_product_id=<kp>&active_only=` | Active library version's configs for that KP; legacy global configs when the KP has no library; unfiltered list without the param |
| `GET` | `/guardrails/configs/{id}` | One materialized config |
| `POST`/`PUT`/`DELETE` | `/guardrails/configs...` | Legacy materialized CRUD; the guard page writes through `/api/guard-libraries` |
| `GET` | `/guardrails/traces`, `/guardrails/stats` | Guard trace listing and aggregates |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=chat` | Judge-model select (`8007`) |

Client functions: `listGuardLibraries`, `createGuardLibrary`, `getGuardLibrary`,
`getGuardLibraryVersion`, `createGuardLibraryVersion`, `activateGuardLibraryVersion`,
`diffGuardLibraryVersions`, `createGuardLibraryConfig`, `updateGuardLibraryConfig`,
`deleteGuardLibraryConfig`, `listAvailableGuards`, `listGuardOnFailOptions`,
`listGuardrailsConfigs`, `getLiteLLMModels`.

Mutation requests carry `expected_head` equal to the selected version's current `commit_sha`; a
mismatch answers `409 HEAD_MOVED` so concurrent editors refresh instead of losing work. Other
error codes: `GUARD_LIBRARY_EXISTS`, `GUARD_CONFIG_NOT_FOUND`, `GUARD_CONFIG_NAME_TAKEN`,
`GUARD_CONFIG_SCOPE_CONFLICT`, `NO_CHANGES`, `INVALID_NAME`, `INVALID_GUARDS`, `UNKNOWN_GUARD`,
`INVALID_MODE`, `INVALID_MESSAGE`, `GUARD_VERSION_NOT_FOUND`, `GUARD_GIT_ERROR`,
`INGESTION_SERVICE_UNAVAILABLE`.

## 4. Backend behaviour

### Storage and Git

Migration `020_guard_libraries` (revision `020`, down `019`) adds `knowledge_product_id` and
`slug` to `guardrails_configs`, plus two index tables:

| Table | Key columns |
|---|---|
| `guard_libraries` | `id` UUID PK, `knowledge_product_id` unique indexed, `knowledge_product_name` snapshot, timestamps |
| `guard_library_versions` | `id`, `library_id` FK cascade, `version_no`, `commit_sha` (current version commit), `tag` (`v<N>`), `message`, `author`, `config_count`, `change_summary` JSONB, `is_active`, `created_at`; unique `(library_id, version_no)` and `(library_id, commit_sha)`, partial unique active version per library |

The library reuses the prompt-library Git store (`PROMPT_GIT_ROOT`) and commit semantics: each
version owns a branch `version-v<N>` and tag `v<N>`, and every config mutation appends a commit to
the selected version. Config bodies are stored as JSON snapshots in the version tree. Creating a
library initializes the repo, commits `v1` and materializes it immediately; creating a version
copies the base snapshot into an inactive version.

### Activation and materialization

Activating a version moves the library's single active pointer and replaces the Knowledge
Product's materialized rows in `guardrails_configs` with that version's snapshot (same config
UUIDs where they existed). An edit to an active version materializes immediately; an edit to an
inactive version remains in Git until activation. No active version means the KP has no active
configs. If a KP has no guard library yet, `GET /guardrails/configs?knowledge_product_id=` falls
back to global legacy configs (`knowledge_product_id IS NULL`).

### Validation and execution

The route normalizes settings, upgrades legacy flat keys (`banned_words`, `pii_entities`), drops
unselected guards, forces an `on_fail` (default `noop`) and calls the service
`POST /validate-config`; a rejection becomes `422`. `pii_check` is renamed to `detect_pii` through
`LEGACY_GUARD_IDS`. The service catalog is cached for 60 seconds; a service restart serves the
stale copy rather than breaking the page.

Chat resolves `guardrails_config_id` to a materialized row and runs `input`, `retrieval` and
`output` phases through `guardrails-service` `/validate`. The configured `on_fail` controls
blocking: only `fix` repairs text and continues, and only when the service reports a repair;
`noop`, `exception`, an error or a failed repair stop the turn. Only `detect_pii` and
`pii_retrieval` support `fix`. The streaming chat route buffers tokens until output validation
passes. A pipeline prompt template still supplies the `template_scope` policy even when no guard
config is attached.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `guard_libraries`, `guard_library_versions` | yes | create library, create version, activate |
| `guardrails_configs` | yes (active materialized rows; legacy globals) | create/edit/delete inside a version; replace on activation |
| Git repository under `PROMPT_GIT_ROOT` | yes | commits per config mutation; version branches/tags |
| `guardrails_traces` | Guard Traces/Evaluation | written by chat phases |
| Service catalog, on-fail options, LiteLLM chat models | yes | no |

`settings` remains a per-guard map: `{guard_id: {param: value, on_fail: "...", model: "..."}}`.
There is no config-level judge column; the shared dropdown writes `model` into each selected
guard that accepts it.

Deployment: the guardrails service is built from `../guardrails-service`, maps host port `18000`
to container `8000`, reads `rag-ingestion-manager/.env.guardrails`, and uses
`extra_hosts: host.docker.internal:host-gateway` so the judge reaches LiteLLM. `guardrails_url`
defaults to `http://localhost:18000`; timeout default is `90.0` (`.env` `90.0`), covering a phase
with several 30 s judge calls.

## 6. Limits and notes

- A failing guard blocks the turn and replaces the answer with `GUARD_BLOCK_COPY`; a transport,
  judge or configuration failure fails closed with `validation_passed: false` plus an error on
  the trace.
- Guards are phase-scoped: input and output honour the config `mode`; the retrieval phase runs
  whenever a retrieval rail is selected, regardless of `mode`.
- Judge models are reasoning-model sensitive. The deployed `.env.guardrails` uses the stable
  proxy judge `og-muse-ember-1.1`, `GUARDRAIL_LLM_MAX_TOKENS=4096` and `GUARDRAIL_LLM_TIMEOUT_S=30`;
  an empty Judge model dropdown leaves each rail on that service default.
- `template_scope` is runtime-filled and not editable. A removed validator still renders from old
  versions/traces via `LEGACY_GUARD_IDS`/readable slug.
- One library per Knowledge Product; one active version per library. Pipelines hold the config
  UUID (`pipelines.guardrails_config_id`, no cross-database FK); a changed active version can
  replace that UUID, so pipelines created against older configs should be checked after activation.
- Legacy `/guardrails/configs` mutations still exist for direct materialized rows, but the page's
  supported path is `/api/guard-libraries`.
