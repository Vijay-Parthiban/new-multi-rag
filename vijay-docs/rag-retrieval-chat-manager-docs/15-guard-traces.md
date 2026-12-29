# 15 — Guard Traces

**Sidebar label:** Guard Traces · **Route:** `/guardrails/traces` · **Component:** `frontend/src/pages/GuardrailsTracesPage.tsx`

## 1. Purpose and route

The audit ledger of guardrail checks. Every time `_run_guardrails()` validates a chat phase it writes
one `guardrails_traces` row containing the query, the answer (output phase only), the blocked flag,
the guard that blocked, the phase, and the raw per-guard results. The page lists those rows with
filters and paging, renders aggregate counters and two breakdowns, and opens one row in a detail
drawer.

Each row is a **phase run**, not a chat turn: an input+output config on one message writes two rows,
and a row is written for passed checks as well as blocked ones. A phase with no configured guard is
skipped and writes no row.

`AppLayout.tsx` mounts the page for `path === "/guardrails/traces"`. Requests go to `RAG_API_URL`
(port `8001`).

## 2. UI layout and sections

```
+----------------------------------------------------------------------------------+
| Guard Traces & Analytics            [ Table | Charts ] [Refresh]                  |
+----------------------------------------------------------------------------------+
| KPI cards: Total Requests | Blocked | Passed | Block Rate                        |
+----------------------------------------------------------------------------------+
| Blocks by guard                                                                   |
|   Banned keyword   13 blocked · 86.7%  [============================]             |
|   Personal info     2 blocked · 13.3%  [=====                      ]             |
|   Jailbreak attempt 1 blocked ·  6.7%  [==                         ]             |
+----------------------------------------------------------------------------------+
| Failures by validator (over the loaded rows)                                      |
|   Banned keyword  3 of 12 checks failed  [============]                           |
+----------------------------------------------------------------------------------+
| Filters: Status [All | Blocked | Passed]                                          |
|          Validator [All validators v]   [Search the query text...] [Clear]         |
+----------------------------------------------------------------------------------+
| Traces table (sticky header, rows focusable and openable with Enter/Space)         |
| Time | Config | Query | Status | Guard | Phase                                    |
+----------------------------------------------------------------------------------+
| [Prev] Page n of m [Next]                                                         |
+----------------------------------------------------------------------------------+
| Row detail drawer: day/time/config, Blocked/Passed, "by <guard> on the <phase>",   |
|   full query, full response, every guard result with Passed/Failed, detail, error  |
+----------------------------------------------------------------------------------+
```

- The **Charts** view is one labelled proportion bar for blocked versus passed, plus the same ranked
  "Blocks by guard" list.
- KPI cards render `total_requests`, `blocked_requests`, `passed_requests` and `block_rate`
  (multiplied by 100, one decimal).
- **Blocks by guard** is always visible above the filters, driven by `stats.per_guard`; a row is a
  button that selects that guard, sets the status filter to Blocked and resets to page 0.
- **Failures by validator** is computed from the `guard_results` of the loaded rows only; the panel
  subtitle says so.
- Filters: Status (sent as `blocked`), Validator (exact `guard` match on `blocked_by_guard`), and a
  client-side substring search over the loaded query text. `Clear` resets all three and the page.
- Table columns: Time (clock over day), Config (`config_name`, `—` when absent), Query (truncated at
  80 chars, full text in `title`), Status badge with a `! n/m failed` chip, Guard, Phase
  (`blocked_on`, `—` when null).
- The drawer is built from the loaded row; it does not fetch the trace again. Escape or a backdrop
  click closes it.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/guardrails/traces` | List audit traces, newest first |
| `GET` | `/guardrails/stats` | Aggregate counters and blocks per guard |

Client functions: `listGuardrailsTraces({ guard, blocked, limit, offset })` and
`getGuardrailsStats()`.

There is **no** `GET /guardrails/traces/{id}`; the router defines only the list route, so a single
trace cannot be fetched.

`GET /guardrails/traces` parameters:

| Parameter | Type | Default | Behaviour |
|---|---|---|---|
| `guard` | string | none | exact match on `blocked_by_guard` |
| `blocked` | bool | none | `true` only blocked, `false` only passed |
| `config_id` | uuid | none | restrict to one config (the UI never sends it) |
| `limit` | int | 50 | page size (no upper bound) |
| `offset` | int | 0 | rows to skip |

The page fixes the page size at 25 and sends `guard`, `blocked`, `limit` and `offset`.

`TraceResponse` fields: `id`, `config_id`, `config_name`, `chat_message_id`, `query`, `response`,
`blocked`, `blocked_by_guard`, `blocked_on`, `guard_results`, `created_at`.

`config_name` is resolved per row: `"No config"` when `config_id` is null, `"Deleted"` when the config
row no longer exists.

`StatsResponse`: `total_requests`, `blocked_requests`, `passed_requests`, `block_rate`, and
`per_guard` (counts of `blocked_by_guard` over blocked rows; a null guard is bucketed under
`"unknown"`).

## 4. Backend behaviour

`routes/chat.py` records the trace inside the same session as the config lookup: `config_id`,
`query`, `response` (output phase only), `blocked`, `blocked_by_guard`, `blocked_on` (phase when
blocked, else null) and the full `guard_results` map. A phase with nothing to run returns before the
write. Nothing else in the codebase writes `guardrails_traces`.

Per-guard verdicts: keys are the config's guard ids plus any rail the prompt template adds
(`template_scope`). Each value carries `validation_passed`, `error`, `detail` and, on the engine path,
`ms`. The page reads `validation_passed`, `detail` and `error`; `ms` rides along unread.

```json
{
  "id": "c19b48f1-...",
  "config_id": "3695cb61-...",
  "config_name": "Production Safety",
  "chat_message_id": null,
  "query": "Where did Rohan study?",
  "response": "Rohan studied at IIT Madras.",
  "blocked": true,
  "blocked_by_guard": "self_check_facts",
  "blocked_on": "output",
  "guard_results": {
    "self_check_output": { "validation_passed": true, "error": null, "detail": null, "ms": 640 },
    "self_check_facts": { "validation_passed": false, "error": null,
                          "detail": "Answer not supported by the sources", "ms": 812 }
  },
  "created_at": "2026-09-17T10:14:22.000Z"
}
```

`chat_message_id` is accepted by `record_trace` but the chat call path never passes it, so it is null
for chat writes. The Guard Evaluation pipeline mode looks traces up by query and time instead.

A transport or configuration problem fails closed: `guardrails_client.py::_fail` records every
requested guard with `validation_passed: false` and a non-null `error` (`"HTTP <code>"` plus the
first 500 characters of the body, or the exception message), sets `blocked: true` and
`blocked_by` to the first guard, and the turn is recorded as blocked. A guard missing from the
service reply is reported as `"validator missing from the response"` with
`validation_passed: false`. There are no confidence scores, matched-entity spans or offsets.

Guard display names come from `frontend/src/utils/guardLabels.ts` (`guardMeta`, `guardTitle`,
`humanizeGuardId`). An id the map does not know renders as a readable slug. The map keeps entries for
validators the catalog no longer serves, because old traces still name them.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `guardrails_traces` (config id, query, response, blocked, guard, phase, results) | yes | chat route |
| `guardrails_configs` (name resolution) | yes | no |
| `guard_results` JSONB values | yes | chat route |

No filter or aggregate is written; `stats` is computed on read.

## 6. Limits and notes

- A passed row stores `blocked_on: null`, so the Phase column shows `—`.
- The page shows no latency column and no per-entity PII view, although `guard_results` carries `ms`
  on the engine path.
- The `Validator` filter is an exact match on the blocking guard, so it lists only guards that
  blocked; a guard that passed appears only inside a row's drawer.
- A row written before a catalog change still renders: an unknown id is humanized.
- The counters count rows (phases), not chat turns; one message with an input and an output check
  contributes two rows to `total_requests`.
