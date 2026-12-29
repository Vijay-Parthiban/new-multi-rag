# 10 — Dataset Validator

**Sidebar label:** Dataset Validator · **Route:** `/dataset-validator` · **Component:** `frontend/src/pages/DatasetValidatorPage.tsx`
**API:** `backend/apps/rag-api/src/rag_api/routes/dataset_validator.py` (prefix `/api/dataset-validator`)

## 1. Purpose and route

The page opens a dataset profile's **active version** to inspect/edit its single-turn and multi-turn
datasets. It also lists the Knowledge Product's collected chat turns so the operator can add a
trace as a graded dataset row.

A selected Knowledge Product shows one **Core profile** and any number of **strategy profiles** for
the active `Synthetic profiles` / `Manual profiles` source tab:

- A **Core profile** is the shared benchmark for the whole Knowledge Product. It has no linked RAG
  pipeline. Its editor lists traces from **every pipeline belonging to that Knowledge Product**.
- A **strategy profile** is linked to one existing RAG pipeline in the same Knowledge Product. Its
  editor lists traces only from that **linked pipeline**. Multiple strategy profiles may share one
  pipeline; all of them appear in the picker for that source snapshot.

The source toggle filters both the Core profile and the strategy-profile list. A Core profile is
shown only for its own source (Synthetic Core under Synthetic profiles, Manual Core under Manual
profiles). The page reads the synthetic and manual profile lists.

`AppLayout.tsx` mounts the page for `path === "/dataset-validator"` (`isDatasetValidator`). The
legacy `/dataset-feedback` path redirects to `/dataset-validator` in `App.tsx`. All requests go to
`RAG_API_URL` (port `8001`). The header `Archived` link opens `/archived/dataset-validator`, where
synthetic and manual profiles archived when their Knowledge Product was deleted can be inspected
and permanently deleted; archived profiles never appear in the normal picker.

## 2. UI layout and sections

Profile picker:

| Area | Content |
|---|---|
| Page header | `Dataset Validator`, description, `Refresh` |
| Knowledge Product | Select of every Knowledge Product, defaulting to the first product a profile names |
| Author toggle | `Synthetic profiles` / `Manual profiles` (`dv-source` segmented group); filters both the Core profile and the strategy profile list |
| Core profile section | The selected Knowledge Product's Core profile for the active source tab, with source and version count, `Open` |
| Strategy profile cards | The selected source's strategy profiles linked to that pipeline; name, description, read-only pipeline name/strategy, version count, `Open` |

Profile drawer: versions count, optional Fabric profile name, the active version and its dataset row
counts per kind. A strategy profile also shows its linked pipeline as read-only text; a Core profile
has no RAG pipeline section at all. All profile types use the same `Edit dataset` button, enabled
whenever the profile has an active version (even when that version holds no dataset yet), and
`Cancel`. A version with no datasets shows `No dataset in this version.` in the drawer.

Editor (after `Edit dataset`; both profile types show `Pipeline traces`):

```
+-------------------------------------------------------------------------------------+
| Dataset Validator                                              [Refresh]             |
| <- All profiles                                                                     |
| profile name                                                                         |
| <Knowledge Product> · Core profile · shared across all pipelines · v<n> active       |
| or <Knowledge Product> · <pipeline> · <strategy> · v<n> active     [Profile details] |
+-------------------------------------------------------------------------------------+
| Kind buttons: single-turn [n]  multi-turn [n]                                        |
+------------------------------------+------------------------------------------------+
| Pipeline traces     <total> collected | <kind> dataset        <n> rows · click a row |
| [search a question] [All|Test|Prod]  | # | Question type | Question | Ground truth |  |
| conversation rows:                   |   | Sources | Turns | Behavior | Keypoints |   |
|  n turns · mode · time <pipeline>    |   | Difficulty | Notes | Reference context    |  |
|  <question>                          |                                                |
| [Load n more]                        |                                                |
+------------------------------------+------------------------------------------------+
```

For a Core profile the trace list spans all Knowledge Product pipelines and shows the pipeline
name beside each trace (the row is labelled with its `pipeline_slug`). For a strategy profile the
list is narrowed to the linked pipeline. A strategy profile with no pipeline link shows its empty
"not linked" state.

The kind bar always shows both `single-turn` and `multi-turn`, with row count `0` for a kind the
active version does not hold yet. Selecting a missing kind shows the empty dataset side with
`This version has no <kind> dataset yet. Add a row from a trace to create it.` Adding a trace to a
missing kind creates that kind's dataset in the active version, refreshes the version counts and
loads its preview. An active version with no datasets at all can therefore be populated directly
from traces.

The trace drawer (`role="dialog"`, backdrop click closes) shows the full transcript with markdown
answers and their sources, then the draft row fields:

| Field | Shown when | Notes |
|---|---|---|
| `Graded turn` | multi-turn | Which turn the ground truth describes; the earlier user turns are replayed |
| `Expected behaviour` | always | `Answer from the corpus` or `Refuse or abstain` |
| `Expected answer` | not a refusal | Prefilled with the graded turn's answer |
| `Expected sources` | not a refusal | Comma-separated; prefilled from the turn's reranked sources |
| `Question type` | not a refusal | Fixed select: the seven synthetic evolutions plus `unanswerable` from `questionTypes.ts` |

`Add to dataset` is disabled while saving, when the conversation is already in the dataset, or when
a non-refusal row has an empty answer. Skip reasons render human text: `conversation_not_found`,
`already_added`, `wrong_kind`, `answer_required`, `invalid_row`.

Clicking a dataset row opens `RowEditor`, which edits the stored item through the
`/api/dataset-profiles/{profile_id}/datasets/{dataset_id}` preview/update API and refreshes the
table in place. The page sends the **synthetic/manual profile id** as `profile_id`; the route also
accepts a legacy Fabric profile id. Its `Question type` field is the same fixed select as the trace
drawer, with `Not set` as the empty choice; a legacy row carrying a non-canonical value keeps that
value as an `(existing)` option instead of losing it.

The editor also has a collapsed **Strategy check metadata (optional)** section with the golden
labels for strategy-specific offline checks. Fields shown depend on the row's `target_strategy` /
`rag_strategy` (or all fields for a strategy-neutral Core row):

| Field | Applies to | Offline metric |
|---|---|---|
| `expected_route` | `adaptive`, `self_rag`, `corrective` | `route_accuracy` |
| `expected_subqueries` | `adaptive` | `subquery_recall` (JSON array or newline list) |
| `expected_sql`, `expected_result` | `structured` | `sql_exact_match`, `execution_accuracy` |
| `expected_tables`, `expected_columns` | `structured` | `table_recall`, `column_recall` |

Blank fields are omitted from the saved metadata. Leaving them blank is valid: offline evaluation
records explicit `no_expected_*` skips instead of zero, and the field can be filled in later.
`expected_result` and `expected_subqueries` are parsed as JSON when valid, otherwise kept as text.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/dataset-validator/profiles/{id}/conversations?kind=&mode=&q=&limit=&offset=` | Collected conversations; all KP pipelines for Core, linked pipeline for strategy; each item carries `pipeline_slug` |
| `GET` | `/api/dataset-validator/profiles/{id}/conversations/{session_id}?kind=single_turn\|multi_turn` | One transcript with sources; `kind` is required; Core resolves the session across its KP pipelines and returns the session's actual `pipeline_slug`; `added` checks only the active-version dataset of that kind |
| `POST` | `/api/dataset-validator/profiles/{id}/rows` | Append one or more rows to the active version; Core accepts traces from any KP pipeline |
| `PUT` | `/api/dataset-validator/profiles/{id}/pipeline` | Legacy backend link route; the page shows the profile's link read-only |
| `GET` | `/api/synthetic-datasets/profiles`, `/api/synthetic-datasets/profiles/{id}` | Synthetic profile list and detail |
| `GET` | `/api/uploaded-datasets/profiles`, `/api/uploaded-datasets/profiles/{id}` | Manual profile list and detail |
| `GET` | `/api/knowledge-products` | Product select (ingestion, `8007`) |
| `GET` | `/api/pipelines` | Pipeline select (ingestion, `8007`); also used server-side to resolve a Core profile's KP pipelines |
| `GET` | `/api/dataset-profiles/{profile_id}/datasets/{dataset_id}` | Preview the stored rows; `profile_id` may be the synthetic/manual profile id (resolved via the dataset version) or a legacy Fabric profile id |
| `PATCH` | `/api/dataset-profiles/{profile_id}/datasets/{dataset_id}/items/{item_id}` | Row editor save; same dual scope; rewrites the snapshot under the profile/version key |

Client functions: `listValidatorConversations`, `getValidatorConversation`, `appendValidatorRows`,
`previewProfileDataset`, `updateProfileDatasetItem`, plus the synthetic, uploaded, product and
pipeline list helpers in `api.ts`. `linkValidatorPipeline` remains available in the client for
compatibility but the page no longer renders a pipeline selector.

## 4. Backend behaviour

**Profile types and link.** Core profiles have no pipeline; strategy profiles carry a
`pipeline_slug`, `pipeline_name` and `pipeline_strategy` snapshot. The page treats the link as
read-only. `PUT /profiles/{id}/pipeline` still exists for compatibility and validates that a Core
profile cannot link a pipeline and a strategy profile stays linked to a same-Knowledge-Product
pipeline.

**Which pipelines a profile covers.** `_profile_pipeline_slugs` resolves the allowed set per
request:

- Core: calls the ingestion client's `GET /api/pipelines`, keeps pipelines whose
  `knowledge_product_id` matches the profile's Knowledge Product (including the embedded
  `knowledge_product.id` fallback), and de-duplicates the slugs. An ingestion failure answers
  `503 INGESTION_SERVICE_UNAVAILABLE`; a malformed payload answers `502 INGESTION_SERVICE_ERROR`.
- Strategy: returns its linked slug; a missing link answers `409 PROFILE_NOT_LINKED`.

**Where the turns come from.** `conversation_turns` is a real table, not a view. The OpenTelemetry
collector's `traces/feedback` pipeline posts every chat-turn span to `POST /otlp/v1/traces` as
OTLP/JSON; `rag_api/otlp_turns.py` parses it and `ConversationTurnRepository.insert_turns` stores one
row per span, with `pipeline_slug` read from the span attribute `rag.pipeline.slug`.
`(trace_id, span_id)` is unique, so a collector retry never duplicates a turn. That span is how this
page knows which pipeline a turn belonged to, because no chat table stores it.

**List conversations.** The route resolves the allowed pipeline slugs and requires an active version
(`409 NO_ACTIVE_VERSION`). It reads `ConversationTurnRepository.list_conversations` for those slugs
and kind, filters by trace mode (`all`/`test`/`prod`) and an optional substring on the question,
pages with `limit` (1–100, default 25) and `offset`, and marks each item `added` when its session id
already appears in the target dataset (`EvaluationRepository.source_session_ids`). Core queries
use `pipeline_slug IN (...)`; strategy queries use `pipeline_slug = <linked>`. Each returned item
includes the `pipeline_slug` that produced the session.

**Transcript.** `get_conversation` requires the `kind` query parameter (`single_turn` or
`multi_turn`; omitting it answers 422). It searches the profile's pipeline slug set and returns
every turn with its `trace_id`, `span_id`, question, answer, `trace_mode`, start time, sources read
for the assistant message (`sources_by_message`), and the actual `pipeline_slug`. `added` is true
only when the session id appears in the active version's dataset for that `kind`; a missing target
dataset answers `added: false` without reading another kind. An unknown session answers 404.

**Row building.** `build_item(kind, turns, row, added_at)`:

- single-turn: exactly one turn, the question is that turn's question, `turns` is null; a session
  with more than one turn is rejected `wrong_kind`.
- multi-turn: at least two turns; `graded_turn` picks the graded turn (defaults to the last); the
  stored `turns` list holds only `{role: "user", content}` for turns up to and including the graded
  one; the question is the last user turn.
- A refusal row stores no answer and no sources. A normal row requires a non-empty answer and a
  de-duplicated source list.
- Metadata records `expected_behavior`, `source: "dataset_feedback"`, `source_session_id`,
  `source_trace_id`, `source_span_id`, `trace_mode`, `added_at` and, when non-empty,
  `source_pipeline_slug`; `question_type` is also stored as a one-item `metadata.evolutions`. A
  multi-turn row stores `expected_turns`, one answer per user turn, with the graded turn taking the
  edited ground truth.

Every built row is validated with `GoldenDatasetItemPayload`; a validation error becomes
`invalid_row` with the message as detail.

**Trace enrichment.** After `build_item`, `append_rows` reads the graded turn's stored trace
(`ChatRepository.get_trace_for_message`) and adds two things to the row: `reference_contexts`, the
`content` of up to 20 reranked passages the turn was answered from, and a page on each source whose
basename matches a traced chunk (`metadata.page_index + 1`, first match wins). A trace that is
missing or unreadable leaves the row as built: no contexts, page-less sources. The row then scores
the non-LLM context metrics against the passages it actually used, which is the closest thing to a
gold passage a live turn has.

**Append.** `POST /rows` accepts 1–50 rows. For Core, a session is looked up across every allowed
KP pipeline; for strategy only the linked pipeline is searched. Duplicate sessions
(`already_added`) and missing conversations are skipped; when nothing can be added and no dataset
exists the route answers `422 NOTHING_TO_ADD`. The first successful add for a kind creates that
kind's dataset row (`<profile> v<n> · <kind>`, `profile_id` from the Fabric profile when present,
otherwise null), links it to the version, inserts the items, stores a dataset snapshot in MinIO
and updates the version's `row_count_single` / `row_count_multi`. This applies whether the active
version already has the other kind or has no datasets at all. The route is `async` because of that
storage call.

**Preview/edit scope.** `GET/PATCH /api/dataset-profiles/{profile_id}/datasets/{dataset_id}` first
accepts a legacy Fabric profile id when `golden_datasets.profile_id` matches. Otherwise it reads
`SyntheticDatasetRepository`, finds the synthetic/manual profile by the path id, and requires
`golden_datasets.version_id` to be one of that profile's versions. This lets the Validator preview
and edit datasets even when `fabric_profile_id` is null (for example after the Knowledge Product's
Fabric profiles were removed). Row edits rewrite the canonical JSONL snapshot at the profile/version
key when the scope came from a version.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `synthetic_dataset_profiles` / uploaded profile rows | yes | no (profile creation/editing lives on its own page) |
| `synthetic_dataset_versions` (active flag, version number) | yes | `row_count_single` / `row_count_multi` |
| `conversation_turns` (one row per chat turn span posted by the collector) | yes | no |
| `golden_datasets`, `golden_dataset_items` | yes | create dataset, insert items |
| MinIO dataset snapshot | — | write on append and row edit |
| `dataset-fabric` bucket objects | yes (preview) | row edits through the profile/version scope |
| `dataset_profiles` (legacy Fabric profiles) | optional | no |

## 6. Limits and notes

- A Core profile has traces from **all pipelines in its Knowledge Product**; a strategy profile has
  traces only from its linked pipeline. A strategy profile with no linked pipeline shows no trace
  list (`409 PROFILE_NOT_LINKED` from the API).
- The source toggle filters both Core and strategy profiles. One Core profile exists per Knowledge
  Product per source; multiple strategy profiles can point at one pipeline.
- The page no longer edits profile pipeline links; create or change them on Synthetic Datasets or
  Uploaded Datasets.
- An active version with no datasets can be edited from the drawer; both kind tabs show `0`, and
  the first valid trace add creates the selected kind's dataset. With no active version,
  `Edit dataset` is disabled and names the missing active version.
- Deleting a trace-created or uploaded dataset through
  `DELETE /api/dataset-profiles/{profile_id}/datasets/{dataset_id}` accepts the synthetic/manual
  profile/version scope as well as a legacy Fabric profile id; deleting a version-scoped dataset
  also refreshes the version's `row_count_single` / `row_count_multi` for that kind.
- The page reads conversations from stored traces, not from a live call: a turn that was never
  persisted cannot be validated.
- Only user turns are replayed by the evaluator; assistant turns in the file are stored as
  `expected_turns` metadata and are never replayed.
- Search is debounced 300 ms and filters server-side on the question text; the trace-mode radios
  filter server-side on `trace_mode`.
- The trace UI adds the selected conversation one at a time; the API accepts 1–50 rows. Each
  session can be added once per dataset (`already_added`); Core can add a trace from any KP
  pipeline, strategy only from its linked pipeline.
- `Load more` appends the next page; the list is newest first.
- `GET /api/dataset-profiles` preview/update scope accepts both legacy Fabric ids and
  synthetic/manual profile ids; the Validator always sends its own profile id.
