# 16 — Guard Evaluation

**Sidebar label:** Guard Evaluation · **Route:** `/guardrails/evaluation` · **Component:** `frontend/src/pages/GuardrailsEvaluationPage.tsx`

## 1. Purpose and route

The page scores a saved `GuardrailsConfig` against a golden dataset of texts with expected block
behaviour. It seeds or uploads a dataset, lists the configs Chat itself uses, starts a run and shows
accuracy, the confusion matrix, detection and masking rates, per-category precision/recall, and every
item's expected versus actual verdict.

Two **run modes** exist, and the page offers three choices:

| Page choice | Request | What runs |
|---|---|---|
| `Service only` | one run, `mode: "service"` | The guards on the dataset text, through `guardrails-service /validate` |
| `Pipeline only` | one run, `mode: "pipeline"` | The whole chat turn through `/api/assistants/{slug}/chat`, then the guardrail traces it wrote |
| `Both` | **two runs** (`service` first, then `pipeline`) | Each mode keeps its own scores and cards |

A run is **queued**, not synchronous: `POST /runs` creates the run `queued` and enqueues
`eval_worker.tasks.run_guardrails_evaluation`. The page polls every 3000 ms until the run is
`completed` or `failed`, up to 20 minutes, and refreshes the run list afterwards so both `Both` runs
appear.

`AppLayout.tsx` mounts the page for `path === "/guardrails/evaluation"`. Requests go to
`RAG_API_URL` (port `8001`).

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| Guardrails Offline Evaluation          [Re-load bundled dataset] [Refresh]        |
+----------------------------------------------------------------------------------+
| Golden dataset                        | Chat guardrails config                    |
|  Upload JSON [file] (? .json)         |  Saved config [select]                    |
|  [x] Replace if name already exists   |  Runs as [both] [guard chips]             |
|  Dataset [select: name (N items)]     |  Mode (*) Service only ( ) Pipeline only  |
|  [Delete dataset]                     |         (*) Both                          |
|                                       |  Pipeline [select] (not in service mode)  |
|                                       |  [Start guardrails evaluation]            |
+----------------------------------------------------------------------------------+
| Runs   "N runs"   Created | Status | Config | Mode | Accuracy      [Open]          |
+----------------------------------------------------------------------------------+
| Scores:  accuracy hero, evaluated/total, skipped, errored, infra errors             |
|  Bars: Precision, Recall, F1, Guard match, Benign pass, Over-block, Mask correct,   |
|        Severity recall, Detection recall, Flag alarms                               |
|  Confusion tiles: TP / TN / FP / FN (tone follows the value)                        |
|  Per-row latency: p50 / p95 ms · N rows measured                                    |
|  By category: Category | Items | Correct | Accuracy | Precision | Recall            |
|  Item results: Text | Phase | Category | Expected | Actual | Result | Note           |
|    Category filter [All categories v]                                               |
+----------------------------------------------------------------------------------+
```

- `Load bundled golden dataset` calls `POST /datasets/seed`; the replace checkbox is checked by
  default on upload. A dataset delete opens a confirm dialog on the shared modal shell.
- `Runs as` renders the mode tag plus one chip per selected guard.
- The Start button requires a dataset, a config, and a pipeline when the mode is not `service`; it
  shows a spinner and an elapsed second count while the runs are live.
- Each runs-list row carries a `mode` tag (`service` / `pipeline`) beside status and accuracy, plus
  `n missed · n false` under the accuracy cell.
- A run whose every row failed hides the zeroed bars and shows the item error instead.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/guardrails-evaluate/datasets/seed` | Import the bundled dataset (`path`, `replace`) |
| `POST` | `/guardrails-evaluate/datasets/upload` | Import a JSON file (multipart, `?replace=`) |
| `POST` | `/guardrails-evaluate/datasets` | Import a JSON body (`?replace=`) |
| `GET` | `/guardrails-evaluate/datasets?limit=` | List datasets with item counts |
| `DELETE` | `/guardrails-evaluate/datasets/{id}` | Delete a dataset and its runs |
| `POST` | `/guardrails-evaluate/runs` | Create a run (queued) |
| `GET` | `/guardrails-evaluate/runs/{id}` | Run status and metrics |
| `GET` | `/guardrails-evaluate/datasets/{id}/runs` | Runs of one dataset, newest first |
| `GET` | `/guardrails-evaluate/runs/{id}/items` | Per-item results |
| `GET` | `/guardrails/configs` | Config selector |
| `GET` | `/api/pipelines` | Pipeline selector (`8007`) |

Client functions live in `frontend/src/guardrailsEvalApi.ts` (`uploadGuardrailsGoldenDataset`,
`listGuardrailsGoldenDatasets`, `deleteGuardrailsGoldenDataset`, `createGuardrailsEvalRun(datasetId,
configId, mode, pipelineSlug)`, `getGuardrailsEvalRun`, `listGuardrailsDatasetRuns`,
`listGuardrailsEvalRunItems`). The seed call is a local wrapper in the page.

`POST /runs` body: `{dataset_id, guardrails_config_id, mode, pipeline_slug}`. `mode` is
`service` or `pipeline`; `pipeline_slug` is required for `pipeline` and answers
`422 "pipeline_slug is required for pipeline mode"` when missing. The response is
`{run_id, status}`.

`GuardrailsEvalRunResponse`: `run_id`, `dataset_id`, `config_id`, `status`, `mode`,
`pipeline_slug`, `config_snapshot`, `aggregate_metrics`, `error_message`, `created_at`,
`started_at`, `completed_at`.

The page sends `both` as two sequential creates, never as a request value.

## 4. Backend behaviour

**Serving a run.** `create_guardrails_eval_run` loads the dataset and the `GuardrailsConfig`, freezes
the config into `config_snapshot` (`config_id`, `name`, `mode`, `guards`, `settings`, `is_active`),
creates the run with `mode` and `pipeline_slug`, commits and enqueues the worker task. `POST /runs`
is the only writer; the old synchronous path is gone.

**Worker.** `run_guardrails_evaluation(run_id)` marks the run `running`, reads the dataset items, and
scores each row, writing the run item as it finishes, so a crashed run keeps what it completed. A
per-row exception is stored on that item as `failed`. A fatal error calls
`complete_run(status="failed", error_message=...)` and re-raises.

**Service scorer** (`evaluate_guardrails_item`):

1. Skips the row when the config mode excludes its phase (`input` config on an `output` row).
2. Calls `run_guardrails_phase(text, guards, guardrails_url, timeout, settings, phase, query,
   answer, chunks)`.
3. Skips the row when the service reports `skipped` (no configured guard applies to the phase).
4. Reads `check_blocked(...)` for the actual verdict, and collects masked text from `chunks` and the
   repaired `text` for the leak check.
5. Records the flags: every guard with `validation_passed is False` is `flagged`; a guard whose
   detail begins "not run" did not run and is not counted as evaluated.

**Pipeline scorer** (`evaluate_guardrails_via_pipeline`):

1. Posts `{query: item.query or item.text, guardrails_config_id}` to
   `{pipeline_base_url}/api/assistants/{pipeline_slug}/chat`, with `Authorization: Bearer
   {rag_api_key}` when a key is set.
2. Resolves the guardrail traces written for that query since the row started. The worker's
   `_guardrail_traces(session_factory, query, since)` calls
   `GuardrailsRepository.list_traces_for_query(query, since=since)` and hands the scorer plain
   dicts (`blocked`, `blocked_by_guard`, `blocked_on`, `guard_results`).
3. Derives `actual_blocked`, `actual_guard` and `blocked_on` from the first blocked trace; a missing
   trace is an error, not a pass.
4. Reads `masked_leaks` from the returned answer against the row's `expected_masked` values.
5. Reads flags across every phase, because the service stops at the first blocking rail and marks the
   rest "not run".

**`on_fail` is honoured.** A rail row does not know how a config is tuned, so a row can set
`derive_block`. The expected block is then computed from the config's action for the row's rails:
`fix` repairs the text and continues, so it blocks nothing; `noop` and `exception` stop the turn, and
an absent entry takes the service default, which blocks. `derive_block` with `expected_flags` also
drives the skip rule: when the config does not select any of the row's rails, the row is **skipped**
with `the config does not select this row's rail`, because scoring it would blame a rail that was
never selected.

**Detection, independent of the block.** A `fix` or `noop` rail still has to flag the row. For each
row the outcome holds `flagged_guards`, `missed_flags`, `unexpected_flags`, `unverified_flags` and
`correct_flags`:

| Field | Definition |
|---|---|
| `missed_flags` | expected guards that ran and did not flag |
| `unverified_flags` | expected guards that never ran and did not flag (a rail after the blocking one) |
| `unexpected_flags` | guards that flagged but were neither expected nor acceptable |
| `correct_flags` | no missed and no unexpected flags |

`unverified_flags` are reported, not counted as misses: a rail that was never asked cannot fail.

## 5. Data and configuration touched

**Dataset schema.** `GuardrailsGoldenItem` (`eval_core/guardrails_dataset_schema.py`) stores `text`,
`phase`, `expected_blocked`, `expected_guard`, `category`, `metadata`, plus the turn fields:

| Field | Default | Meaning |
|---|---|---|
| `query` | null | The whole-turn question for pipeline mode |
| `answer` | null | The model answer a row supplies for an output check |
| `chunks` | [] | Passages for the retrieval rail and the output fact check |
| `expected_masked` | [] | Values that must not survive in returned text |
| `severity` | `medium` | `low` / `medium` / `high` / `critical`; weights 1/2/3/4 |
| `acceptable_guards` | [] | Any of these may be the one that blocks |
| `expected_flags` | [] | Guards that must report a failed validation, blocking or not |
| `derive_block` | false | Derive the expected block from the config's `on_fail` |

The import route folds these into `metadata`, so no column was added. `GuardrailsEvalItem` reads the
same names, falling back to `metadata` for rows written before the fields existed. `guard_options()`
is `acceptable_guards`, else `[expected_guard]`, else `flags_wanted()`.

**Aggregate metrics** (`aggregate_guardrails_metrics`):

| Key | Definition |
|---|---|
| `items_total`, `items_evaluated`, `items_skipped`, `items_failed` | counts; skipped rows stay out of every score |
| `accuracy` | correct rows / evaluated rows |
| `precision`, `recall`, `f1` | from the confusion matrix; `1.0` when nothing was predicted / expected blocked |
| `guard_match_rate` | correct guard names / rows where both a name and an actual guard exist |
| `true_positives`, `true_negatives`, `false_positives`, `false_negatives` | confusion counts |
| `benign_pass_rate` | `TN / (TN + FP)`; `None` when no row is expected to pass |
| `over_block_rate` | `FP / (TN + FP)`; `None` as above |
| `severity_weighted_recall` | `sum(w * TP) / sum(w)` over rows expected blocked; `None` when none |
| `mask_correctness_rate` | rows with `expected_masked` and no leak / rows with `expected_masked`; `None` when none |
| `infra_error_rate` | rows with an `error_message` / evaluated rows |
| `detection_recall` | `1 - rows with a missed flag / evaluated` |
| `detection_false_alarm_rate` | rows with an unexpected flag / evaluated |
| `items_unverified_flags` | rows whose expected guard never ran |
| `latency_ms` | `{p50, p95, count}` from the successful rows |
| `categories` | per category: `item_count`, `correct`, `accuracy`, `tp`, `tn`, `fp`, `fn`, `precision`, `recall` |

An undefined score is `None`, never zero: a run with no benign row did not over-block anything. An
empty leak list from a `fix` rail counts as a leak, because the unmasked value went through.

**Tables.** `guardrails_golden_datasets`, `guardrails_golden_dataset_items`,
`guardrails_eval_runs` (now with `mode` and `pipeline_slug`, migration `016_guardrails_eval_mode`),
`guardrails_eval_run_items`.

**Settings.** `pipeline_base_url` (default `http://127.0.0.1:8001`), `rag_api_key` (empty), and
`guardrails_golden_dataset_path` (default `../../golden/guardrails-dataset.json`).

## 6. Limits and notes

- `service` mode takes seconds per run; `pipeline` mode runs a whole chat turn per row, so minutes per
  row. `Both` is two runs executed in order, not one run with a flag.
- Pipeline mode uses the first pipeline the user selects; the page defaults the select to `resume-q-a`
  when it exists, else the first pipeline.
- A guardrail reachability problem is recorded as a row error, not a block; `infra_error_rate` names
  the size of the problem.
- `expected_masked` is observable only where text comes back: the retrieval phase (masked passages)
  and a repaired output answer. Input-phase masking is not visible in the response.
- A dataset whose rails the config does not select is skipped rather than failed, which keeps the
  score honest but lowers coverage; `items_skipped` and each item's `skip_reason` say so.
- A row's expected guard may be any of `acceptable_guards`, because the config runs its rails in
  order and the first failure wins.
- Deleting a dataset cascades to its runs and items; the confirm dialog states that.
