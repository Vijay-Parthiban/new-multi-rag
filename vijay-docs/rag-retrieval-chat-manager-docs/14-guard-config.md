# 14 — Guard Config

**Sidebar label:** Guard Config · **Route:** `/guardrails/config` · **Component:** `frontend/src/pages/GuardrailsConfigPage.tsx`

## 1. Purpose and route

The page creates, edits, enables/disables, duplicates and deletes `GuardrailsConfig` rows (table
`guardrails_configs`). Each row selects a subset of the guards `guardrails-service` exposes, the chat
phases they apply to (`input`, `retrieval`, `output`; a validator uses `both`), and the parameters of
every selected guard.

The same rows are what Chat applies when a request carries `guardrails_config_id` and what the Guard
Evaluation page scores. The page is **catalog-driven**: the form is generated from
`GET /guardrails/guards`, which proxies the service catalog.

`AppLayout.tsx` mounts the page for `path === "/guardrails/config"`. Requests go to `RAG_API_URL`
(port `8001`); the judge-model list comes from the ingestion API on `8007`.

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| [icon] Guard Configuration                                    [+ New Config]       |
|  "Choose the checks that run on every chat turn, and set what happens when a       |
|   check fails."                                                                    |
+----------------------------------------------------------------------------------+
| Form (after New Config or Edit):                                                    |
|  Name [__________]  Description [__________]                                        |
|  +---------------------------+  +-----------------------------------------------+  |
|  | Validators            n   |  | Settings                  n                   |  |
|  | Content Safety        n   |  | <guard>            [phase]      Remove        |  |
|  |  [x] Ban List    [local]  |  | description                                   |  |
|  |  [x] PII ...     [model]  |  | parameters (by catalog schema)                 |  |
|  | Privacy                  |  | On fail [Block the request | ...]               |  |
|  | Grounding                |  |                                               |  |
|  +---------------------------+  +-----------------------------------------------+  |
|  Mode [Input | Output | Both]     Judge model [Service default v]                   |
|  [Cancel] [Save config]                                                             |
+----------------------------------------------------------------------------------+
| Saved configs: cards/rows with name, mode tag, guard chips, active state,            |
|  Edit, Duplicate, Delete                                                            |
+----------------------------------------------------------------------------------+
```

- The picker and the settings are two panes. Only a selected guard gets a settings panel, so the
  form stays one screen high. A saved guard that is no longer in the catalog renders as a bare tag
  with the note "Not in the catalog" rather than disappearing.
- **Mode** is the phase the config applies to. The retrieval phase is not gated by mode: a configured
  retrieval rail always runs.
- **Judge model** is one dropdown for the whole config, over the proxy's chat models
  (`model_kind=chat`). Staying on the empty option stores no value, so every LLM guard follows
  `GUARDRAIL_LLM_MODEL`; picking a model pins every guard that takes a `model` parameter.
- **Duplicate** copies a config under a free name, carrying every setting and pinned model; it opens
  the form prefilled rather than saving silently.
- **Delete** uses a confirm dialog on the app's modal shell, naming the config.
- `on_fail` sits beside the parameters of each selected guard. `Block the request` is the default;
  `Block and raise an error` has the same effect; `Repair the text and continue` rewrites the text
  and continues (only some guards support it).

The catalog holds nine guards. `kind` is `local` (packaged validator), `model` (loads a model:
`detect_pii` and `pii_retrieval` use Presidio with spaCy) or `llm` (a LiteLLM judge).

Content Safety:

| id | Label | kind | phase | Parameters |
|---|---|---|---|---|
| `ban_list` | Ban List | local | both | `banned_words` (string list, required), `max_l_dist` (0–5, default 0) |
| `toxic_language` | Toxic Language | llm | both | `threshold` (0–1, default 0.5), `model` |
| `self_check_input` | Self Check Input | llm | input | `policy`, `model` |
| `template_scope` | Template Scope | llm | input | `policy` (runtime-filled), `model` |
| `jailbreak_heuristics` | Jailbreak Heuristics | llm | input | `policy`, `model` |
| `self_check_output` | Self Check Output | llm | output | `policy`, `model` |

Privacy:

| id | Label | kind | phase | Parameters |
|---|---|---|---|---|
| `detect_pii` | PII Detection | model | both | `pii_entities` (18 options), default EMAIL, PHONE, CREDIT_CARD, US_SSN, IP |
| `pii_retrieval` | PII in Retrieved Chunks | model | retrieval | `pii_entities`, `score_threshold` (0–1, default 0.2) |

Grounding:

| id | Label | kind | phase | Parameters |
|---|---|---|---|---|
| `self_check_facts` | Fact Check Against Sources | llm | output | `policy`, `model` |

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/guardrails/guards` | The service catalog, proxied |
| `GET` | `/guardrails/on-fail-options` | The three failure actions |
| `POST` | `/guardrails/configs` | Create |
| `GET` | `/guardrails/configs?active_only=` | List |
| `GET` | `/guardrails/configs/{id}` | One config |
| `PUT` | `/guardrails/configs/{id}` | Update |
| `DELETE` | `/guardrails/configs/{id}` | Delete |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=chat` | Judge-model select (`8007`) |

Client functions: `listAvailableGuards`, `listGuardOnFailOptions`, `createGuardrailsConfig`,
`listGuardrailsConfigs`, `updateGuardrailsConfig`, `deleteGuardrailsConfig`, `getLiteLLMModels`.

The four catalog calls run in parallel with `Promise.allSettled`, so one failing dependency does not
blank the page; a missing on-fail list falls back to a local three-entry copy.

## 4. Backend behaviour

`GET /guardrails/guards` forwards to `guardrails-service` `GET /catalog`. The catalog is defined once
in `guardrails-service/config.py` (`_VALIDATORS` plus `RAIL_SPECS`); adding an entry makes it appear
on the page with no frontend change. Each entry carries `category`, `phase`, `kind`, the parameter
schema, a `default_policy` for a rail whose policy is empty, `runtime_filled` for `template_scope`,
and an `available` flag with `unavailable_reason` when a package is missing.

`guardrails-service` has exactly four endpoints:

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health-check` | Liveness |
| `GET` | `/catalog` | Guards and failure actions |
| `POST` | `/validate-config` | Checks that a guard list and its parameters can be built; runs nothing |
| `POST` | `/validate` | Runs one phase over the text |

`POST /validate-config` rejects an unknown parameter with `<id> has unknown parameters: ...` and a
rail whose engine is missing with `nemoguardrails is not installed: <reason>`.

How a phase runs:

- A config that names **no rail** takes the older validator path (`config.run_validators`) and never
  builds an engine. An existing config behaves exactly as before.
- A config that names **at least one rail** runs the whole phase through the NeMo engine, one engine
  call per phase. The validators of that phase run as engine actions inside the same call.
- The input phase uses `rails.input.flows`; the retrieval phase uses the input slot with
  `sensitive_data_detection.input`, because the library's `rails.retrieval.flows` do not fire on a
  check-only caller; the output phase uses `rails.output.flows` with the answer handed over as an
  `assistant` message.
- `self_check_input` and `self_check_output` are library flows; the service supplies their prompts.
  `jailbreak_heuristics` and `self_check_facts` are generated flows with judge actions.
  `pii_retrieval` uses the engine's Presidio rail; `on_fail: fix` masks the passages, `noop` blocks.
- `self_check_facts` with no retrieved passages reports `skipped: no retrieval context` and does not
  block.
- Each result keeps `validation_passed`, `error`, `detail` and gains `ms`, the time that rail took.
  The response adds `chunks` (retrieval phase, masked), `skipped` and `engine_ms`.

A pipeline's prompt template governs its turns even with no guardrails config: the template text
becomes the `policy` of the `template_scope` rail. A rail named with an explicit policy keeps it; a
rail named with an empty policy is filled in. The template governs scope only; it does not become the
policy of the two self checks. A turn governed by a template alone writes its trace with a null
`config_id`.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `guardrails_configs` (name, description, mode, guards, settings, `is_active`) | yes | create, update, delete, duplicate-as-create |
| The service catalog and on-fail options | yes | no |
| LiteLLM chat models | yes | no |

`settings` is a per-guard map: `{guard_id: {param: value, on_fail: "...", model: "..."}}`. A guard's
`model` is written only when the config's judge dropdown names one and the guard takes a `model`
parameter.

Deployment: the service is built from `../guardrails-service`, maps port `18000` to container
`8000`, reads `rag-ingestion-manager/.env.guardrails`, and sets
`extra_hosts: host.docker.internal:host-gateway` so the judge reaches LiteLLM on the host.
`settings.guardrails_url` defaults to `http://localhost:18000` and
`settings.guardrails_timeout_s` to `15.0`.

## 6. Limits and notes

- A failing guard **blocks** the turn; the answer is replaced with `GUARD_BLOCK_COPY` rather than
  redacted. A transport or configuration problem does **not** block: the client reports
  `validation_passed: true` plus an `error`, and the trace records it.
- Judge models are reasoning-model sensitive. `Gpt-oss-20b`-class judges with a 512-token budget answer
  in 1–3 s; a 160-token budget returns an empty body, and `Gpt-oss-120b` times out. The deployed
  `.env.guardrails` uses `cc-deepseek-v4-flash`, `GUARDRAIL_LLM_MAX_TOKENS=2048` and
  `GUARDRAIL_LLM_TIMEOUT_S=60`; an empty Judge model dropdown leaves each rail on that service default.
- `template_scope` is frozen in the form (`runtime_filled`): its policy arrives from the pipeline's
  prompt template at run time.
- A saved config may still name a removed validator; the page shows it with "Not in the catalog" so
  a stale row is visible.
- The catalog used to hold 16 validators; 13 were removed because they were never the platform's
  stated checks. `LEGACY_GUARD_IDS` in `rag_shared/guardrails_client.py` still maps `pii_check` to
  `detect_pii` for old rows.
- The `on_fail` options are exactly `noop`, `exception` and `fix`; only `fix` sets `fixes_text`.
