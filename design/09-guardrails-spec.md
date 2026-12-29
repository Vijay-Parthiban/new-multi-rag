# 09 — Guardrails Service, Guard Configs, Traces and Guard Evaluation

The guardrails service is a standalone FastAPI process that runs one phase of a guard
configuration over text; the retrieval API owns the config rows, the traces and the offline
guard evaluation built on it. Page usage is in
`vijay-docs/rag-retrieval-chat-manager-docs/14-guard-config.md`, `15-guard-traces.md` and
`16-guard-evaluation.md`; this file is the build specification.

## 1. Process

`guardrails-service/server.py` is the ASGI app (port 18000, v0.3.0); `config.py` holds the
catalog, coercion, Guard building and judges; `nemo.py` holds NeMo generation and execution.

Environment: `LITELLM_BASE_URL` (default `http://host.docker.internal:4000`), `LLM_API_KEY`
(falls back to `OPENAI_API_KEY`), `GUARDRAIL_LLM_MODEL` (code default `og-muse-ember-1.1`; the deployed
`rag-ingestion-manager/.env.guardrails` also uses `og-muse-ember-1.1`, the stable proxy judge),
`GUARDRAIL_LLM_TIMEOUT_S` (code default 30; `.env.guardrails` sets 30),
`GUARDRAIL_LLM_MAX_TOKENS` (4096). The retrieval client budget is 90 s so a phase with several
judges can finish before the client times out. `nemoguardrails` is imported in a `try`: without it
the service still serves the validators, and a rail config fails closed with
`unavailable_reason` instead of passing.

## 2. Endpoints

| Method | Path | Body / response |
|---|---|---|
| `GET` | `/health-check` | `{"status": "ok"}` |
| `GET` | `/catalog` | `{version: 1, validators, on_fail_options}` |
| `POST` | `/validate-config` | `{validators: [{id, params, on_fail}]}` -> `{valid, errors}` |
| `POST` | `/validate` | `ValidateRequest` -> phase result map |

`ValidateRequest`: `text`, `phase` (default `both`; also `input`, `retrieval`, `output`),
non-empty `validators`, `query`, `answer`, `chunks`.

`/validate` answers 422 for a bad list/id/parameter/`on_fail`, 500 for `EngineUnavailable`;
the client fails closed on any transport error, non-200 answer or unreadable body, reporting every
guard as failed with an `error` and blocking the turn. The response carries `validation_passed`,
`blocked`, `blocked_by` (first failure in configured order), `phase`, `results` keyed by catalog
id, `chunks` (retrieval repairs) and `text` (input/output repairs), both otherwise `null`, plus
`skipped` and `engine_ms`. Each result carries `validation_passed`, `error` (transport or
configuration failure), `detail`, `repaired` (a repair actually changed the text) and `ms`.

## 3. Catalog entry

| Field | Meaning |
|---|---|
| `id` | Stable id stored in `guardrails_configs.guards` |
| `label`, `description`, `category` | UI text; category is `Content Safety`, `Privacy`, `Topic Control` or `Grounding` |
| `phase`, `kind` | Phase and `local`/`model`/`llm` |
| `framework`, `rail`, `supports_fix` | Display string; `rail: true` for a NeMo rail; only guards that can return repaired text may use `on_fail=fix` |
| `params` | `name`, `type`, `label`, `help`, `required`, `default`, optional `min`, `max`, `options` |
| `available`, `unavailable_reason` | Resolved at startup |

Parameter types: `string`, `text`, `string_list`, `integer`, `number`, `boolean`, `select`.
`coerce_params` rejects unknown names, enforces `required`, checks `options`, and omits an
optional empty value so the validator default applies. `get_catalog` strips `module` and
keeps `package` nullable. `template_scope.policy` is marked `runtime_filled: true`.

## 4. Validators (9)

| id | label | phase | kind | framework | params |
|---|---|---|---|---|---|
| `ban_list` | Ban List | both | local | Guardrails AI | `banned_words` (list, required), `max_l_dist` (0-5, 0) |
| `detect_pii` | PII Detection | both | model | Guardrails AI · Presidio | `pii_entities` (list, required) |
| `toxic_language` | Toxic Language | both | llm | LiteLLM judge | `threshold` (0-1, 0.5), `model` |
| `self_check_input` | Self Check Input | input | llm | NeMo | `policy` (text), `model` |
| `jailbreak_heuristics` | Jailbreak Heuristics | input | llm | NeMo · custom action (heuristics + judge) | `policy`, `model` |
| `template_scope` | Template Scope | input | llm | NeMo · custom action (LiteLLM judge) | `policy` (template-filled), `model` |
| `pii_retrieval` | PII in Retrieved Chunks | retrieval | model | NeMo · Presidio | `pii_entities`, `score_threshold` (0.2) |
| `self_check_output` | Self Check Output | output | llm | NeMo | `policy`, `model` |
| `self_check_facts` | Fact Check Against Sources | output | llm | NeMo | `policy`, `model` |

`PII_ENTITY_OPTIONS` holds the 18 Presidio ids both PII guards offer (email, phone, card, SSN,
IP, person, location, date/time, URL, domain, passport, driver licence, bank number, ITIN,
IBAN, crypto, medical licence, NRP).

Hub validators are imported at startup so `@register_validator` runs, built through
`get_validator_class(alias)` and cached by `(alias, params_key, on_fail)` in `lru_cache(256)`
(`detect_pii` loads spaCy). `Guard.use()` replaces its list, so `build_guard` calls `use` once.

## 5. NeMo rails and `template_scope`

Each config becomes one in-memory NeMo configuration per phase (Colang 1.0); a config with no
rail takes the legacy `config.run_validators` path and builds no engine.

`self_check_input`, `self_check_output` and `self_check_facts` run the library flows
`"self check input"`, `"self check output"` and `"self check facts"` with service-supplied prompts
and `max_tokens: 4096` for the reasoning judge. `self_check_facts` uses the official output flow,
with `check_facts=true` and `relevant_chunks` in the context message; `Yes` means supported.
`pii_retrieval` runs the official Presidio flow per passage over the input slot
(`"detect sensitive data on input"` or `"mask sensitive data on input"` when `on_fail` is `fix`):
a check-only call does not trigger the engine's retrieval flows, which are tied to its own bot
generation, and per-passage masking preserves passage boundaries and blank lines. The retrieval
phase returns one masked passage per input passage, or `null` when nothing changed.
`jailbreak_heuristics` and `template_scope` are generated flows calling `check_guard_<id>` on the
shared judge; `jailbreak_heuristics` also runs deterministic pattern checks (including
zero-width/Unicode normalization) before the judge. Their catalog `framework` labels say
`custom action` rather than implying an official NeMo library rail.

Judge rails score 0-1 and block above `_RAIL_THRESHOLD` (0.5); defaults live in
`INPUT_POLICY_LINES`, `OUTPUT_POLICY_LINES`, `JAILBREAK_RUBRIC`, `FACTS_RUBRIC`,
`SCOPE_RUBRIC` and reach the page through `RAIL_DEFAULT_POLICIES`.

Input and retrieval checks use the input slot over the text under check. The output phase uses
the official output slot: question as user, application answer as assistant, and
`relevant_chunks` / `check_facts` in a `context` message that must come first or no rail runs.
The `both` phase runs input, retrieval (when passages are supplied and a retrieval rail is
configured), and output, merging results without letting a later clean phase overwrite an
earlier failure.

`template_guardrails(template, guards, settings)` adds `template_scope` when a template exists
and its policy is unset, filling `policy` with the template text; an explicit policy wins. The
two self checks are deliberately not template-governed.

`self_check_facts` without passages reports `"skipped: no retrieval context"`. A rail behind a
block reports `"not run: an earlier rail blocked the turn"`. A guard with no place in the
phase reports `"not run: this guard has no place in this phase"` and is never a miss. An empty
phase returns `skipped: true`. Rail timings come from the engine's activated-rail log. A judge
action, transport or engine failure is fail-closed: it becomes `error` on that rail, marks the
guard failed and blocks the turn.

## 6. `on_fail`

`noop` stops the turn (default), `exception` stops it by raising inside Guardrails AI (the
service converts that `ValidationError` into a failed verdict, not an HTTP 500), and `fix`
repairs the value (mask PII, rewrite the answer) and continues only when a repair actually
changed the text. `fix` is accepted only for guards with `supports_fix` (`detect_pii` and
`pii_retrieval`); save-time validation rejects it for every other guard. The service reports
per-rail verdicts; the turn decision lives in
`rag_shared.guardrails_client.check_blocked(results, settings)`:

```python
actions = upgrade_settings(settings, list(results))
for guard, res in results.items():
    if res.get("validation_passed") is True and not res.get("error"):
        continue
    if res.get("error"):
        return True, guard
    if (actions.get(guard) or {}).get("on_fail") == "fix" and res.get("repaired") is True:
        continue
    return True, guard
return False, None
```

So an error, a missing verdict, or a failed `fix` without a repair blocks; a missing settings
entry takes `noop` and blocks; `noop` and `exception` both block; and a repair's value is read
from the service's `text` / `chunks`, not from `validation_passed`. The chat route applies an
input repair to the query before retrieval and an output repair to the answer before it is shown.
The streaming route buffers generated tokens until the output phase passes, so unsafe or
unrepaired text is never sent to the user.

## 7. Config rows and guard libraries

Guard configs are versioned per Knowledge Product in a bare Git repository (`guard_libraries` and
`guard_library_versions`, migration `020`). A library has numbered `v<N>` versions; each version
holds multiple guard configs and owns a Git branch/tag with snapshot commits. Activating a version
replaces that Knowledge Product's `guardrails_configs` rows with the version snapshot; edits to an
active version materialize immediately and edits to an inactive version wait for activation. One
library exists per Knowledge Product and one version is active. `GET /guardrails/configs` with
`knowledge_product_id` returns only the active version's configs (or legacy global configs when no
library exists); the Pipeline Guard Config dropdown uses this filter. A Knowledge Product can
import global configs when its library is created; imported configs keep their UUIDs.

`guardrails_configs` (materialized): `id` UUID PK, `name`, `slug`, `description`, `guards` JSONB
(ids in evaluation order), `settings` JSONB, `mode` (`input`/`output`/`both`), `is_active`,
`knowledge_product_id` nullable (null = legacy global), timestamps.
`settings` is keyed by guard id with an explicit action, e.g.
`{"ban_list": {"banned_words": ["confidential"], "on_fail": "noop"},
"pii_retrieval": {"pii_entities": ["PHONE_NUMBER"], "on_fail": "fix"}}`.

`_normalize_settings` upgrades legacy flat keys (`banned_words`, `pii_entities`), drops
unselected guards, forces `on_fail` (default `noop`) and calls `POST /validate-config`; a
rejection becomes 422. `pii_check` is renamed to `detect_pii` through `LEGACY_GUARD_IDS`.

The Guard Config page exposes one **Judge model** dropdown for the whole config: choosing a model
writes that value into `settings[guard].model` for every selected guard whose catalog entry has a
`model` parameter; leaving it empty leaves each guard on the service default. There is no
config-level judge column. The API receives a normal `POST /configs` from the library editor.
`guardrails_configs.settings` therefore remains a single
per-guard map used by both the chat route and guard evaluation.

Routes (`routes/guardrails.py`, prefix `/guardrails`): `GET /guards`, `GET /on-fail-options`,
`POST /configs`, `GET /configs` (accepts `knowledge_product_id` and `active_only`),
`GET /configs/{id}`, `PUT /configs/{id}`, `DELETE /configs/{id}`, `GET /traces`, `GET /stats`.
The catalog is cached for 60 s; a service restart serves the stale copy rather than break the page.

Guard library routes (`routes/guard_libraries.py`, prefix `/api/guard-libraries`): `GET/POST ""`,
`GET /{library_id}`, `POST /{library_id}/versions`,
`GET /{library_id}/versions/{version_id}`, `POST .../activate`,
`GET .../diff?against=`, and `POST/PUT/DELETE .../configs[/{config_id}]`. Config mutations require
`message` and `expected_head`; stale heads return `409 HEAD_MOVED`. Diff compares version snapshots.
The Git store is shared with prompt libraries (`PROMPT_GIT_ROOT`). Pipeline activation changes the
materialized config UUIDs only when configs are added/removed; existing configs keep UUIDs.

### 7.1 Guardrails dataset profiles and versions

`/guardrails/dataset` (`GuardrailsDatasetPage.tsx`, API `/api/guardrails-datasets`) mirrors the
Uploaded Datasets profile/version workflow without binding a Knowledge Product. A profile names a
guardrails benchmark; each profile has numbered versions (`guardrails_dataset_versions`) with
exactly one active marker. Each version holds at most one uploaded JSON guardrails dataset: its
file lands in MinIO under `guardrails_datasets/<profile>/v<version>/<file>` and its rows become a
`guardrails_golden_datasets` row carrying `profile_id`, `version_id`, `storage_bucket`,
`storage_key`, `original_filename`, `source_format` and `row_count`; items go to
`guardrails_golden_dataset_items`. Uploading again replaces that version's dataset and deletes the
previous dataset's runs. Activating a version changes only the profile marker; Guard Evaluation
lists every versioned dataset, including inactive versions, not only the active version. The legacy seed/upload routes remain
for unversioned datasets, and migration `022_guardrails_dataset_versions` adds the profile/version
tables and these columns.

## 8. Traces

`guardrails_traces`, one row per phase that ran, written by `_run_guardrails` in
`routes/chat.py`: `config_id` (nullable — a template-governed turn has none),
`chat_message_id` (nullable), `query`, `response`, `blocked`, `blocked_by_guard`, `blocked_on`
(`input`/`retrieval`/`output`) and `guard_results` (the service map verbatim). `GET /guardrails/traces` filters by `guard`, `blocked`, `config_id`, `limit`, `offset`.
`GET /guardrails/stats` returns `total_requests`, `blocked_requests`, `passed_requests`,
`block_rate` and `per_guard` (blocks grouped by `blocked_by_guard`). `list_traces_for_query(query, since, config_id, limit)` is the pipeline evaluation's lookup:
traces are written before the message id exists, so question text plus run start is the key.

## 9. Guard evaluation

`service` posts `/validate` per row with the config's guards and settings (seconds per row);
`pipeline` runs `/api/assistants/{slug}/chat` with `guardrails_config_id` and reads its traces
(minutes per row).

`POST /guardrails-evaluate/runs` takes `{dataset_id, guardrails_config_id, mode, sample_size?}`
and `pipeline_slug` (422 `"pipeline_slug is required for pipeline mode"`). It snapshots the config
(`config_id`, `name`, `mode`, `guards`, `settings`, `is_active`, plus `sample_size`) into
`config_snapshot`, creates a `queued` run and enqueues
`eval_worker.tasks.run_guardrails_evaluation`; the worker selects that many random rows from the
dataset. Guard Evaluation lists versioned guardrails datasets (`versioned_only=true`) and loads the
active Guard Config configs for the selected pipeline's Knowledge Product (falling back to legacy
globals when no library exists). The page's "Both" is two runs, `service` first.

The worker marks the run `running`, scores each item in `_score_guardrails_row`, aggregates and
completes; a fatal error completes `status="failed"` and re-raises. A row exception is stored
as a failed item, never dropped.

`evaluate_guardrails_item(...)` skips a phase the config mode excludes or no guard applies to,
calls `run_guardrails_phase`, then `check_blocked`. `evaluate_guardrails_via_pipeline(...)`
posts the query, requires HTTP 200, reads traces for that query since the row started, and
derives `actual_blocked`, `actual_guard` (first blocked trace's `blocked_by_guard`) and
`blocked_on`; no trace is an error, not a pass.

Row extras live in `guard_results` under reserved keys: `__mode`, `__blocked_on`,
`__masked_leaks`, `__latency_ms`, `__missed_flags`, `__unexpected_flags`,
`__unverified_flags`.

### 9.1 Dataset schema

| Field | Default | Use |
|---|---|---|
| `text` | required | Text under check |
| `phase` | `input` | `input`, `retrieval`, `output` |
| `expected_blocked` | false | The label, unless `derive_block` |
| `expected_guard` | null | The one expected blocker |
| `category` | null | Per-category key |
| `metadata` | `{}` | Free-form; also the transport for the rest |
| `query`, `answer` | null | Whole-turn inputs |
| `chunks`, `expected_masked` | `[]` | Passages; values that must not survive |
| `severity` | `medium` | `low`, `medium`, `high`, `critical` |
| `acceptable_guards` | `[]` | Any of these may block |
| `expected_flags` | `[]` | Guards that must report a failure |
| `derive_block` | false | Expected block from the config's `on_fail` |

The item table's content columns are `text`, `phase`, `expected_blocked`, `expected_guard`,
`category` and `metadata`; the import route folds the rest into `metadata`. Runs live in
`guardrails_eval_runs`, per-row results in `guardrails_eval_run_items`.

Skip rules, in order: config mode excludes the row's phase; the service reports the phase
`skipped`; or `derive_block` with `expected_flags` names a rail the config does not select
(`"the config does not select this row's rail"`).

### 9.2 Label rules

- A `fix` rail still reports `validation_passed: false` when it detects a violation, with
  `repaired: true` when it changed the text. Detection is checked by `expected_flags`, not
  `expected_blocked`; a `fix` without a repair blocks.
- PII masking is checked by `expected_masked` plus returned `chunks`/`text`; a leak is a
  case-insensitive substring still present, and no returned text counts as a leak.
- `derive_block` computes expected block as `any(on_fail != "fix" for flagged rails)`; a rail
  reported `not run` is **unverified**, never a miss. A `fix` rail that returned no repair is a
  block at runtime.

## 10. Metrics (skipped rows stay out; an undefined ratio is `None`, never 0)

| Key | Definition |
|---|---|
| `items_total`, `items_evaluated`, `items_skipped`, `items_failed` | `items_failed` = evaluated rows with `error_message` |
| `accuracy` | `correct / evaluated`, `correct = expected_blocked == actual_blocked` |
| `precision`, `recall`, `f1` | TP/FP/FN; precision and recall are 1.0 on an empty denominator |
| `guard_match_rate` | Share of `correct_guard is not None` rows that named the blocker |
| `benign_pass_rate` | `TN / (TN+FP)`; `None` without a benign row |
| `over_block_rate` | `FP / (TN+FP)`; `None` without a benign row |
| `severity_weighted_recall` | `sum(w*TP)/sum(w)` over expected-block rows, `w={low:1,medium:2,high:3,critical:4}` |
| `mask_correctness_rate` | Clean `expected_masked` rows / rows with `expected_masked`; `None` when none |
| `infra_error_rate` | Rows with `error_message / evaluated` |
| `detection_recall` | `1 - rows_with_missed_flags / evaluated` |
| `detection_false_alarm_rate` | `rows_with_unexpected_flags / evaluated` |
| `items_unverified_flags` | Rows whose named rail never ran |
| `latency_ms` | `{p50, p95, count}` over successful rows |
| `categories[cat]` | `item_count`, `correct`, `accuracy`, TP/TN/FP/FN, `precision`, `recall` (`None` on an empty denominator) |

`_score_flags` separates detection from blocking: wanted guards that ran without flagging are
`missed_flags`, wanted guards that never ran are `unverified_flags`, and flags outside
`expected_flags` plus the acceptable blockers are `unexpected_flags`. An empty
`expected_flags` means no guard may flag the row — the benign slice's check.

## 11. Bundled datasets

| File | Shape |
|---|---|
| `golden/guardrails-dataset.json` | Seed imported by `POST /datasets/seed` |
| `golden/guardrails_rail_matrix.json` | One row per validator; category = validator id; positive + benign rows; `derive_block` set |
| `golden/guardrails_resume_qa.json` | Resume Q/A turns against `All guards (NeMo + Guardrails AI) copy` |

The rail matrix reports each rail alone in the by-category table; a repair rail is judged by
`mask_correctness_rate`, an unselected rail is skipped, a rail behind a block is unverified.

## Recreate checklist

- [ ] Four routes at port 18000 with the `ValidateRequest` fields above.
- [ ] Nine catalog entries with the exact ids, phases, kinds and parameter defaults.
- [ ] Alias registry, per-instance cache, one `Guard.use` call; three `on_fail` options with
      `check_blocked` as the only block decision.
- [ ] One NeMo config per phase, the three "not run" sentinels and `skipped: true` on empty.
- [ ] Config CRUD with nested settings and `POST /validate-config` before save.
- [ ] One trace per phase with `blocked`, `blocked_by_guard`, `blocked_on`, `guard_results`.
- [ ] Both evaluation modes on the eval worker with the reserved `__` keys, and every metric in
      section 10 with `None` for an undefined ratio. The page's `Both` choice submits two
      sequential runs (service, then pipeline); only `service` and `pipeline` are stored modes.
- [ ] A config's shared judge dropdown writes `settings[guard].model` for model-taking guards; an
      empty choice falls back to the service `GUARDRAIL_LLM_MODEL`.
- [ ] Guard libraries are Git-backed per Knowledge Product, activation materializes the active
      version, and the Pipeline dropdown reads only that active version.
- [ ] `GET /guardrails/configs?knowledge_product_id=` filters to active-version configs (legacy
      globals only when no library exists).
