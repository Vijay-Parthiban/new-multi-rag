# 10 — Dataset Validator

**Sidebar label:** Dataset Validator · **Route:** `/dataset-validator` · **Component:** `frontend/src/pages/DatasetValidatorPage.tsx`
**API:** `backend/apps/rag-api/src/rag_api/routes/dataset_validator.py` (prefix `/api/dataset-validator`)

## 1. Purpose and route

The page validates the **active version** of a dataset profile against the conversations its linked
pipeline actually collected, and writes approved rows into that version's dataset.

A profile is either **synthetic** (authored on the Synthetic Datasets page) or **manual** (authored on
the Uploaded Datasets page). The page reads both lists, filters by Knowledge Product, and opens one
profile. Inside a profile it shows the pipeline's collected Q/A turns on the left and the dataset
rows on the right, and a trace can be turned into a dataset row with an edited ground truth.

`AppLayout.tsx` mounts the page for `path === "/dataset-validator"` (`isDatasetValidator`). The
legacy `/dataset-feedback` path redirects to `/dataset-validator` in `App.tsx`. All requests go to
`RAG_API_URL` (port `8001`).

## 2. UI layout and sections

Profile picker:

| Area | Content |
|---|---|
| Page header | `Dataset Validator`, description, `Refresh` |
| Knowledge Product | Select of every Knowledge Product, defaulting to the first product a profile names |
| Author toggle | `Synthetic` / `Manual` (`dv-source` segmented group) |
| Profile cards | Monogram, name, description, pipeline name or `yet to be linked`, version count, `Open` |

Profile drawer: versions count, Fabric profile name, the active version and its dataset row counts
per kind, a `RAG pipeline` select (`Yet to be linked` or a pipeline with a slug), `Save link`,
`Edit dataset` (disabled until an active version holds a dataset), `Cancel`.

Editor (after `Edit dataset`):

```
+-------------------------------------------------------------------------------------+
| Dataset Validator                                              [Refresh]             |
| <- All profiles                                                                     |
| profile name                                                                         |
| <Knowledge Product> · <pipeline> · v<n> active          [Profile details]            |
+-------------------------------------------------------------------------------------+
| Kind buttons: single-turn [n]  multi-turn [n]                                        |
+------------------------------------+------------------------------------------------+
| Pipeline traces     <total> collected | <kind> dataset        <n> rows · click a row |
| [search a question] [All|Test|Prod]  | # | Question type | Question | Ground truth |  |
| conversation rows:                   |   | Sources | Turns | Behavior | Keypoints |   |
|  n turns · mode · time  <question>   |   | Difficulty | Notes | Reference context    |  |
| [Load n more]                        |                                                |
+------------------------------------+------------------------------------------------+
```

The trace drawer (`role="dialog"`, backdrop click closes) shows the full transcript with markdown
answers and their sources, then the draft row fields:

| Field | Shown when | Notes |
|---|---|---|
| `Graded turn` | multi-turn | Which turn the ground truth describes; the earlier user turns are replayed |
| `Expected behaviour` | always | `Answer from the corpus` or `Refuse or abstain` |
| `Expected answer` | not a refusal | Prefilled with the graded turn's answer |
| `Expected sources` | not a refusal | Comma-separated; prefilled from the turn's reranked sources |
| `Question type` | not a refusal | Free text with suggestions from `questionTypes.ts` |

`Add to dataset` is disabled while saving, when the conversation is already in the dataset, or when
a non-refusal row has an empty answer. Skip reasons render human text: `conversation_not_found`,
`already_added`, `wrong_kind`, `answer_required`, `invalid_row`.

Clicking a dataset row opens `RowEditor`, which edits the stored item through the Dataset Fabric
preview/update API and refreshes the table in place.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/dataset-validator/profiles/{id}/conversations?kind=&mode=&q=&limit=&offset=` | Collected conversations |
| `GET` | `/api/dataset-validator/profiles/{id}/conversations/{session_id}` | One transcript with sources |
| `POST` | `/api/dataset-validator/profiles/{id}/rows` | Append one or more rows to the active version |
| `PUT` | `/api/dataset-validator/profiles/{id}/pipeline` | Link or unlink the pipeline (`pipeline_slug`, `pipeline_name`) |
| `GET` | `/api/synthetic-datasets/profiles`, `/api/synthetic-datasets/profiles/{id}` | Synthetic profile list and detail |
| `GET` | `/api/uploaded-datasets/profiles`, `/api/uploaded-datasets/profiles/{id}` | Manual profile list and detail |
| `GET` | `/api/knowledge-products` | Product select (ingestion, `8007`) |
| `GET` | `/api/pipelines` | Pipeline select (ingestion, `8007`) |
| `GET` | `/api/dataset-profiles/{fabric_id}/datasets/{dataset_id}` | Preview the stored rows |
| `PATCH` | `/api/dataset-profiles/{fabric_id}/datasets/{dataset_id}/items/{item_id}` | Row editor save |

Client functions: `linkValidatorPipeline`, `listValidatorConversations`, `getValidatorConversation`,
`appendValidatorRows`, `previewProfileDataset`, `updateProfileDatasetItem`, plus the synthetic,
uploaded, product and pipeline list helpers in `api.ts`.

## 4. Backend behaviour

**Link.** `PUT /profiles/{id}/pipeline` trims the slug; an empty slug unlinks and clears
`pipeline_name`. The profile row belongs to the synthetic/uploaded profile table, and the link is
one column pair, so both authors share it.

**Where the turns come from.** `conversation_turns` is a real table, not a view. The OpenTelemetry
collector's `traces/feedback` pipeline posts every chat-turn span to `POST /otlp/v1/traces` as
OTLP/JSON; `rag_api/otlp_turns.py` parses it and `ConversationTurnRepository.insert_turns` stores one
row per span, with `pipeline_slug` read from the span attribute `rag.pipeline.slug`.
`(trace_id, span_id)` is unique, so a collector retry never duplicates a turn. That span is how this
page knows which pipeline a turn belonged to, because no chat table stores it.

**List conversations.** The route requires a linked pipeline (`409 PROFILE_NOT_LINKED`) and an
active version (`409 NO_ACTIVE_VERSION`). It reads `ConversationTurnRepository.list_conversations`
for the slug and kind, filters by trace mode (`all`/`test`/`prod`) and an optional substring on the
question, pages with `limit` (1–100, default 25) and `offset`, and marks each item `added` when its
session id already appears in the target dataset (`EvaluationRepository.source_session_ids`).

**Transcript.** `get_conversation` returns every turn with its `trace_id`, `span_id`, question,
answer, `trace_mode`, start time, and the sources read for the assistant message
(`sources_by_message`). An unknown session answers 404.

**Row building.** `build_item(kind, turns, row, added_at)`:

- single-turn: exactly one turn, the question is that turn's question, `turns` is null; a session
  with more than one turn is rejected `wrong_kind`.
- multi-turn: at least two turns; `graded_turn` picks the graded turn (defaults to the last); the
  stored `turns` list holds only `{role: "user", content}` for turns up to and including the graded
  one; the question is the last user turn.
- A refusal row stores no answer and no sources. A normal row requires a non-empty answer and a
  de-duplicated source list.
- Metadata records `expected_behavior`, `source: "dataset_feedback"`, `source_session_id`,
  `source_trace_id`, `source_span_id`, `trace_mode` and `added_at`; `question_type` is also stored
  as a one-item `metadata.evolutions`. A multi-turn row stores `expected_turns`, one answer per user
  turn, with the graded turn taking the edited ground truth.

Every built row is validated with `GoldenDatasetItemPayload`; a validation error becomes
`invalid_row` with the message as detail.

**Trace enrichment.** After `build_item`, `append_rows` reads the graded turn's stored trace
(`ChatRepository.get_trace_for_message`) and adds two things to the row: `reference_contexts`, the
`content` of up to 20 reranked passages the turn was answered from, and a page on each source whose
basename matches a traced chunk (`metadata.page_index + 1`, first match wins). A trace that is
missing or unreadable leaves the row as built: no contexts, page-less sources. The row then scores
the non-LLM context metrics against the passages it actually used, which is the closest thing to a
gold passage a live turn has.

**Append.** `POST /rows` accepts 1–50 rows. Duplicate sessions (`already_added`) and missing
conversations are skipped; when nothing can be added and no dataset exists the route answers
`422 NOTHING_TO_ADD`. The first successful add creates the dataset row for that kind
(`<profile> v<n> · <kind>`, `profile_id` from the Fabric profile), links it to the version, inserts
the items, stores a dataset snapshot in MinIO and updates the version's row count. The route is
`async` because of that storage call.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `synthetic_dataset_profiles` / uploaded profile rows | yes | `pipeline_slug`, `pipeline_name` |
| `synthetic_dataset_versions` (active flag, version number) | yes | `row_count_single` / `row_count_multi` |
| `conversation_turns` (one row per chat turn span posted by the collector) | yes | no |
| `golden_datasets`, `golden_dataset_items` | yes | create dataset, insert items |
| MinIO dataset snapshot | — | write on append |
| `dataset-fabric` bucket objects | yes (preview) | row edits through the Fabric route |

## 6. Limits and notes

- A profile with no linked pipeline shows `No pipeline is linked to this profile, so there are no
  conversations to add.` and the link button.
- A version with no dataset cannot be edited; `Edit dataset` is disabled with a tooltip.
- The page reads conversations from stored traces, not from a live call: a turn that was never
  persisted cannot be validated.
- Only user turns are replayed by the evaluator; assistant turns in the file are stored as
  `expected_turns` metadata and are never replayed.
- Search is debounced 300 ms and filters server-side on the question text; the trace-mode radios
  filter server-side on `trace_mode`.
- `Load more` appends the next page; the list is newest first.
