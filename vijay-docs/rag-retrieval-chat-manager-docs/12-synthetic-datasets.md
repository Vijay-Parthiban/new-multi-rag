# 12 — Synthetic Datasets

**Sidebar label:** Synthetic Datasets · **Route:** `/synthetic-datasets` · **Component:** `frontend/src/pages/SyntheticDatasetPage.tsx`
**API:** `backend/apps/rag-api/src/rag_api/routes/synthetic_datasets.py` (prefix `/api/synthetic-datasets`)
**Worker:** `eval_worker.tasks.run_synthesis`

## 1. Purpose and route

The page authors datasets from a Knowledge Product's own text chunks with the DeepEval
**Synthesizer**. A synthetic profile belongs to one Knowledge Product and holds numbered versions;
each version carries two independent configurations, one for the single-turn dataset and one for the
multi-turn dataset, and generates each as a separate `golden_datasets` row.

Each Knowledge Product has at most one **Core profile** per dataset author, which is the shared
benchmark used for cross-strategy comparisons. A Knowledge Product may also have **Strategy-specific
profiles**, each linked to an existing pipeline belonging to that Knowledge Product; generation
prefills and applies a preset derived from that pipeline's RAG strategy.

The page is a generation surface, not an upload surface. Uploaded files belong to the Uploaded
Datasets page; approved trace rows belong to the Dataset Validator.

`AppLayout.tsx` mounts the page for `path === "/synthetic-datasets"` (`isSyntheticDatasets`).
Requests go to `RAG_API_URL` (port `8001`); the Knowledge Product and chat-model lists come from the
ingestion API on `8007`. The header `Archived` link opens `/archived/synthetic-datasets`, showing
synthetic profiles archived when their Knowledge Product was deleted, with version/row inspection
and permanent delete.

## 2. UI layout and sections

```
+-------------------------------------------------------------------------------------+
| Synthetic Datasets                                               [Refresh]            |
| "Pick a Knowledge Product, then keep one active version in each synthetic profile.   |
|  Each version holds a single-turn dataset and a multi-turn dataset, each with its    |
|  own settings."                                                                     |
+-------------------------------------------------------------------------------------+
| Knowledge Product [select]                                                          |
+-------------------------------------------------------------------------------------+
| Synthetic profiles                                       [New profile]               |
|  card: name, profile type/pipeline, description, Fabric profile, version count, Open |
|  new-profile form: Profile type (Core / Strategy-specific), existing pipeline       |
|                    (for strategy), Name, Description, Create                         |
+-------------------------------------------------------------------------------------+
| Workspace: profile name        [New version]                                         |
|  version rail: v<n>, description, status, per-kind phase/rows, Activate, Delete      |
|  two slots: Single-turn dataset | Multi-turn dataset                                 |
|    rows, turns, evolutions, filtration, model                                        |
|    [View rows] [Edit settings] [Regenerate] [Delete]                                 |
|    empty slot: [Create single/multi dataset]                                         |
|  settings editor: the fields below, then [Create and generate] / [Save and regenerate]|
+-------------------------------------------------------------------------------------+
```

Generation status is polled while a version is generating: per-kind phases are
`reading_chunks`, `generating_single`, `generating_multi`, `saving`, plus progress counters for
contexts and rows. A version whose run produced fewer rows than asked carries a
`contexts exhausted` warning, and the page renders that warning on the dataset slot.

## 3. Generation settings

Each dataset kind carries one `KindConfig`:

| Field | Default | Range / values | Meaning |
|---|---|---|---|
| `rows` | 7 | 1–100 | Target row count |
| `turns` | 2 | 2–6 (multi-turn only) | User turns per conversation |
| `chunks_per_context` | 4 | 1–10 | Chunks grouped into one synthesis context |
| `max_goldens_per_context` | 2 | 1–5 | Goldens drawn from one context |
| `evolutions` | the four RAG-safe names | see below | Evolution strategies and their shares |
| `num_evolutions` | 1 | 1–3 | Evolutions applied per input |
| `filtration.enabled` | true | bool | Enable the Synthesizer's quality filtration |
| `filtration.threshold` | 0.5 | 0–1 | Hard post-filter threshold; goldens below it are dropped after DeepEval retries |
| `filtration.max_retries` | 3 | >= 1 | Quality retries |
| `styling` | empty (or strategy preset) | `task`, `scenario`, `input_format`, `expected_output_format` | Single-turn style |
| `conversational_styling` | empty (or strategy preset) | `scenario_context`, `conversational_task`, `participant_roles` | Multi-turn style |

**Strategy presets.** `GET /api/synthetic-datasets/strategy-presets` returns the `core`, `vector`,
`lexical`, `hybrid`, `self_rag`, `corrective`, `adaptive`, `structured`, `image_vision` and `general` presets. A strategy
profile prefills evolutions, styling and conversational styling from its pipeline's strategy. The
API and worker merge the preset into any blank saved fields; explicit user settings win. The
`self_rag` preset adds about 15% unanswerable rows and the `corrective` preset about 30%, keeping
at least one answerable row. `structured` has its own preset and structured profiles require at
least one structured source file (CSV, Excel, Parquet, JSON, XML or SQL) in the Knowledge Product.

Evolution names: `reasoning`, `multicontext`, `concretizing`, `constrained`, `comparative`,
`hypothetical`, `in_breadth`. The default set is the four that leave a question answerable from the
same context — `multicontext`, `concretizing`, `constrained`, `comparative` — because `reasoning`,
`hypothetical` and `in_breadth` drift away from the corpus and yield rows with no source in the
product.

A version also names the **chat model** used for generation; the request is refused with
`422 MODEL_NOT_CONFIGURED` when no model is set, and the worker needs `OPENAI_API_KEY` for the
LiteLLM proxy.

## 4. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/synthetic-datasets/strategy-presets` | Strategy generation presets |
| `GET` | `/api/synthetic-datasets/profiles` | Profiles (`?archived=true` lists profiles archived with a deleted product) |
| `POST` | `/api/synthetic-datasets/profiles` | Create (`name`, `description`, `knowledge_product_id`, `profile_type`, `pipeline_slug` for strategy) |
| `PATCH` | `/api/synthetic-datasets/profiles/{id}` | Rename or re-describe |
| `GET` | `/api/synthetic-datasets/profiles/{id}` | Profile with versions and datasets |
| `DELETE` | `/api/synthetic-datasets/profiles/{id}` | Delete or archive profile (versions, datasets and objects) |
| `DELETE` | `/api/synthetic-datasets/profiles/{id}/permanent` | Permanently delete an archived profile |
| `POST` | `/api/synthetic-datasets/profiles/{id}/versions` | Create version (`kinds`, `single`, `multi`, `model`) |
| `GET` | `/api/synthetic-datasets/versions/{id}` | One version with progress |
| `POST` | `/api/synthetic-datasets/versions/{id}/activate` | Make active |
| `DELETE` | `/api/synthetic-datasets/versions/{id}` | Delete version |
| `POST` | `/api/synthetic-datasets/versions/{id}/datasets` | Add a kind and generate |
| `PATCH` | `/api/synthetic-datasets/versions/{id}/datasets/{kind}` | Save settings and regenerate |
| `POST` | `/api/synthetic-datasets/versions/{id}/datasets/{kind}/regenerate` | Re-run one kind |
| `DELETE` | `/api/synthetic-datasets/versions/{id}/datasets/{kind}` | Delete one kind and its rows |
| `GET` | `/api/synthetic-datasets/versions/{id}/items?kind=&limit=&offset=` | Generated rows |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=chat` | Model list (`8007`) |

After version create, activate or delete, the page reloads the profile so the version rail reflects
the updated versions and active marker.

Client functions in `api.ts`: `listSyntheticProfiles`, `createSyntheticProfile`,
`updateSyntheticProfile`, `getSyntheticProfile`, `deleteSyntheticProfile`, `createSyntheticVersion`,
`getSyntheticVersion`, `activateSyntheticVersion`, `deleteSyntheticVersion`, `addSyntheticDataset`,
`updateSyntheticDataset`, `regenerateSyntheticDataset`, `deleteSyntheticDataset`,
`listSyntheticVersionItems`.

## 5. Backend behaviour

**Validation.** `rows` 1–100, `turns` 2–6 for multi-turn, at least one evolution and no unknown
name, `num_evolutions` 1–3, `chunks_per_context` 1–10, `max_goldens_per_context` 1–5. A version must
name at least one kind and supply that kind's config; the chat model is required.

**Core and strategy profiles.** A second Core profile for the same Knowledge Product and author is
refused with `409 CORE_PROFILE_EXISTS`, backed by the partial unique index
`uq_synthetic_profile_core`. A Core profile cannot carry a pipeline link (`CORE_PROFILE_HAS_PIPELINE`).
A strategy profile requires a pipeline slug (`PIPELINE_REQUIRED`); the ingestion service is queried
by slug, the pipeline must belong to the selected Knowledge Product
(`PIPELINE_KNOWLEDGE_PRODUCT_MISMATCH`), and its name and RAG strategy are snapshotted on the profile.
A `structured` strategy profile is refused with `422 NO_STRUCTURED_FILES` on create/update and
again by the worker when its Knowledge Product has no structured source file (`.csv`, `.xlsx`,
`.xls`, `.parquet`, `.json`, `.xml`, `.sql`); generic text rows cannot exercise SQL scoring.

**Queue.** `_enqueue` pushes one `eval_worker.tasks.run_synthesis` job **per kind** with a 7200 s
timeout, so a slow multi-turn run cannot hold the single-turn one and two workers can run them side
by side.

**Worker.** `run_synthesis(version_id, kinds)`:

1. Marks the version `running` and merges per-kind progress into `version.progress` (two jobs write
   to different keys, so neither overwrites the other).
2. Reads the Knowledge Product's text chunks from its Qdrant collection
   (`chunks_for_product`, filter `type = "text"`, `qdrant_kp_url or qdrant_url`), caches them for the
   run, drops low-information chunks for both kinds, groups contexts of `chunks_per_context`, and
   interleaves files with a seed derived from profile/version/kind. When the available context
   groups would cap output below the requested target, the worker raises the effective
   per-context request to `ceil(needed / group_count)` (for example one context and two configured
   goldens for a four-row target asks for four); the stored config is unchanged.
3. Builds a `Synthesizer` with the selected evolutions (equal shares), `num_evolutions`, filtration
   and styling, using a LiteLLM adapter and `async_mode=True`. Goldens below the configured
   `filtration.threshold` are dropped rather than stored; single-turn goldens asking about
   titles/pages/update dates or answering evasively are also dropped.
4. Resolves the profile type and pipeline strategy, selects the matching preset, and merges blank
   config fields. Single-turn: `synthesize_single`; multi-turn: `synthesize_multi`, which also
   returns the number of conversations skipped for a malformed turn payload. For a strategy profile
   whose preset has a `refusal_ratio`, `synthesize_refusal_rows` adds unanswerable rows with
   `expected_behavior = refuse_or_abstain`, no expected sources, and no gold answer.
5. Writes rows through `add_dataset_item` as they arrive, updates `row_count` and progress, and sets
   a warning when fewer rows were produced than requested; the page renders that warning.
6. Saves the rows to the `dataset-fabric` bucket under
   `datasets/<kp>/<profile>/v<version>/<kind>/<file>` and marks the version `completed` or `failed`
   per kind.

**Row shape.** A single-turn row is `question`, `ground_truth_answer`, `expected_sources`,
`reference_contexts = group.texts`, `turns = null`. `expected_sources` is one entry,
`{name: <basename of the source file>, page: <n>}` when the slice's chunks all come from one page,
otherwise `{name}` alone: recall divides by the source count, so fanning a multi-page slice into one
source per page would change what a full score means. `group.texts` are the passages the question
was generated from, which is what the non-LLM context metrics score against. A multi-turn row stores
user turns only, with the question and ground truth taken from the last user turn, plus
`metadata.expected_turns`, `scenario` and `expected_outcome`. Both carry `metadata.source =
"synthetic"`, `model`, `evolutions`, `context_quality`, `synthetic_input_quality`, `source_contexts`,
`synthetic_profile_id` and `synthetic_version_id`, plus `expected_behavior = answer_from_corpus`,
`profile_type`, `rag_strategy` / `target_strategy` and `capability` when a strategy profile supplied
them. Refusal rows carry `expected_behavior = refuse_or_abstain`, `question_type = unanswerable`,
 empty `expected_sources` and `reference_contexts`, and no ground-truth answer.
The version-items API (`GET /versions/{id}/items?kind=&limit=&offset=`) exposes the canonical
`reference_contexts`; the row drawer falls back to `metadata.source_contexts` only for legacy
rows and shows the source file/page alongside the question and answer.

**Regeneration is copy-on-write.** A `Regenerate` click creates a new dataset named
`<profile> v<version> · <kind> · regen <UTC stamp>`, moves the version's link to it, and releases the
previous dataset (it keeps its rows and every evaluation run that scored them). Without this, the
delete-before-generate step hit `evaluation_run_items_dataset_item_id_fkey` on any dataset that had
been evaluated. `run_synthesis` still clears the target dataset's items first, so a re-delivered job
cannot append a second set; on a regenerate the target is the new, empty dataset. One kind failing
marks only that kind failed; the other keeps its rows.

## 6. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| Synthetic profile rows (+ optional Fabric profile link) | yes | create, update, delete |
| `synthetic_dataset_versions` (config, progress, status, active flag) | yes | create, activate, delete |
| `golden_datasets` / `golden_dataset_items` | yes | create, clear and repopulate, delete |
| Knowledge Product Qdrant text chunks | yes | no |
| MinIO `dataset-fabric` objects | — | write on completion, delete |

## 7. Limits and notes

- Generation time is dominated by the model and by the number of contexts; the job cap is two hours.
- Existing profiles created before migration 019 were migrated to strategy profiles when they had a
  pipeline link. Their `pipeline_strategy` may be empty; the page falls back to the live pipeline
  list and the worker resolves and stores the strategy from the ingestion service when needed.
- A Core profile has no pipeline link. Strategy profiles can share a pipeline; only the Core profile
  has a per-Knowledge-Product uniqueness constraint.
- The Dataset Validator reads a profile's active version through the profile/version scope (the
  optional Fabric link is not required) and uses all Knowledge Product pipelines for a Core profile;
  an active version with no datasets can still be opened in the Validator and populated from a
  trace, creating the chosen kind's dataset. Offline Evaluation shows the selected pipeline's
  Knowledge Product Core profile for the active source plus all same-source strategy profiles
  linked to that pipeline.
 - The Synthesizer reads chunks, not documents, so a Knowledge Product with no ingested text chunks
   fails with `No text chunks in this Knowledge Product's Qdrant collection.`
- Structured profiles need a structured source file in the Knowledge Product: a PDF-only product
  is rejected with `422 NO_STRUCTURED_FILES` on profile create/update and by the worker. The
  `structured` preset still does not generate SQL/result expectation metadata; optional strategy
  checks remain explicit skips unless rows carry it.
- A small corpus can have fewer context groups than requested rows. The worker automatically raises
  the effective per-context golden request so the target row count is reachable; the saved
  `max_goldens_per_context` is not rewritten. A warning is emitted only if the model still produces
  fewer valid rows than requested.
- The four RAG-safe evolutions are the default because the other three produce rows with no source
  in the product; switching them on trades retrieval measurability for variety.
- `filtration.max_retries` is clamped to at least 1: the installed DeepEval reads `score` after a
  retry loop, so a count of 0 raises `UnboundLocalError`.
- The page polls the version while a kind is generating and stops when every kind is terminal.
