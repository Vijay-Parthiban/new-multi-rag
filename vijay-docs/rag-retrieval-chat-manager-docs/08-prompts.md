# 08 — Prompts

**Sidebar label:** Prompts · **Route:** `/prompts` · **Component:** `frontend/src/pages/PromptsPage.tsx`

## 1. Purpose and route

The page manages **one Git-backed prompt library per Knowledge Product**. A library has numbered
**versions**, and each version holds an editable set of prompt templates. Adding, editing, or
deleting templates under a selected version commits to that version's Git branch; activation is a
separate pointer that chooses which version pipelines read.

A template is the system message an assistant pipeline attaches, and the behaviour NeMo Guardrails
checks a governed turn against. The retrieved passages and the question are sent separately, in
their own user message. There are no `{context}` or `{question}` placeholders to fill in.

Generation reads the active template row in
`libs/generation-core/src/generation_core/prompt_builder.py`
(`build_rag_prompt(query, chunks, *, system_prompt=None, history=None)`), falling back to
`RAG_SYSTEM_PROMPT` when no template is attached. All routes are on the retrieval API (`8001`)
behind the shared API key dependency, which is a no-op while `API_KEY` is empty.

The **Pipelines** page requests prompt templates for the selected Knowledge Product. For a product
with a prompt library, only the templates of its **active version** are returned; templates from
inactive versions never appear in the Create Pipeline or Edit Pipeline dropdown.

Prompt libraries whose Knowledge Product was deleted are stamped `archived_at` and leave the
normal picker. The page's `Archived` link opens `/archived/prompts`, where archived versions can be
inspected and permanently deleted.

## 2. UI layout and sections

```
+-----------------------------------------------------------------------------------+
| Prompts                                                                    [Refresh] |
| "Each version holds its own templates and Git history. Edit any version, then     |
|  activate the one pipelines should use."                                         |
+-----------------------------------------------------------------------------------+
| Knowledge Product  [ my-resumes-kp v ]                                            |
+-----------------------------------------------------------------------------------+
| my-resumes-kp                              [ + New version ] [ + New template ]    |
| 2 versions · active v1 (3 templates)                                              |
+----------------------------------------------------------+------------------------+
| v1 ACTIVE latest version                   [ Activate ]   | Versions           2   |
| Commit message / Author / Created / Git tag + short SHA   | v2 ...                 |
| Changes vs previous version (expandable unified diff)     | v1 ACTIVE ...          |
|                                                           |                        |
| Template cards: name, slug, description, content preview  |                        |
| [ Edit ] [ Delete ] on every selectable version           |                        |
+----------------------------------------------------------+------------------------+
```

- The Knowledge Product selector loads from the ingestion service. If the selected product has
  no library yet, a creation panel appears. It can optionally import existing global
  (`knowledge_product_id IS NULL`) templates; imported templates keep their UUIDs so existing
  pipelines keep working.
- The selected version defaults to the active version, or the latest version number if none is
  active. The version rail lists versions newest-first with active badge, latest commit message,
  author, relative time, short SHA and template count.
- **Every version is selectable and editable.** `New template`, `Edit`, and `Delete` act on the
  selected version, so a user can add or edit multiple templates under one version without
  creating extra versions. When the selected version is active, every save immediately refreshes
  the active `prompt_templates` cache used by pipelines and the Pipeline page dropdown. When it is
  inactive, the change stays in that version until it is activated.
- **New version** opens a modal with a base-version selector (defaults to the selected version) and
  a required version message. The new version starts as a copy of that base snapshot and is not
  active until the user activates it.
- Template modal fields: `Name` (max 128), `Description (optional)`, `Content`, and required
  `Commit message` (max 500). Saving commits to the selected version; there is no per-save
  activation checkbox. Activation belongs to the version rail/header button.
- `Delete` confirms with a warning when a pipeline on the selected Knowledge Product references
  the template, then asks for a commit message with `window.prompt`. It commits the removal to the
  selected version (and updates the active cache if that version is active).
- The expanded `Changes vs vN-1` view calls the diff endpoint and shows a unified diff for every
  added, removed or changed template. Diff compares version snapshots, not internal commits within
  one version.
- Errors render as `{code}: {message}` in an alert or inside the modal.

## 3. API endpoints used

Prefix `/api/prompt-libraries` on the retrieval API (`8001`). The legacy `/prompt-templates`
router remains for reading active materialized templates; its old mutation routes return `410
PROMPT_TEMPLATE_USE_LIBRARIES`.

| Method | Path | Body | Response |
|---|---|---|---|
| `GET` | `/api/prompt-libraries` | optional `?knowledge_product_id=` | `PromptLibrary[]` |
| `GET` | `/api/prompt-libraries/archived` | — | `PromptLibraryDetail[]` archived with deleted products |
| `GET` | `/api/prompt-libraries/archived/{library_id}/versions/{version_id}` | — | archived version detail from Git |
| `POST` | `/api/prompt-libraries` | `{knowledge_product_id, import_template_ids[]}` | `PromptLibraryDetail`, 201 |
| `GET` | `/api/prompt-libraries/{library_id}` | — | `PromptLibraryDetail` |
| `DELETE` | `/api/prompt-libraries/{library_id}` | — | 204; archived library only |
| `POST` | `/api/prompt-libraries/{library_id}/versions` | `{base_version_id, message}` | new `PromptLibraryVersion`, 201 |
| `GET` | `/api/prompt-libraries/{library_id}/versions/{version_id}` | — | `{version, templates[]}` from Git |
| `POST` | `/api/prompt-libraries/{library_id}/versions/{version_id}/activate` | — | moves active pointer and materializes active rows |
| `GET` | `/api/prompt-libraries/{library_id}/versions/{version_id}/diff?against={version_id}` | — | `{from_version, to_version, changes[]}` |
| `POST` | `/api/prompt-libraries/{library_id}/versions/{version_id}/templates` | `{name, description, content, message, expected_head}` | `{version, template}`, 201 |
| `PUT` | `/api/prompt-libraries/{library_id}/versions/{version_id}/templates/{template_id}` | same fields, optional name/description/content | `{version, template}` |
| `DELETE` | `/api/prompt-libraries/{library_id}/versions/{version_id}/templates/{template_id}` | `{message, expected_head}` | `{version, deleted_template_id}` |
| `GET` | `/prompt-templates?knowledge_product_id={kp_id}` | — | active-version templates for that Knowledge Product |
| `GET` | `/prompt-templates` (no filter) | — | all active materialized rows (Chat/Evaluation labels) |
| `GET` | `/prompt-templates/{id}` | — | one active `PromptTemplate` |
| `POST`/`PUT`/`DELETE` | `/prompt-templates...` | — | `410 PROMPT_TEMPLATE_USE_LIBRARIES` |

`PromptLibraryDetail` contains `{library, versions, head_version_id}`. A `PromptLibraryVersion`
carries `id`, `library_id`, `version_no`, `commit_sha`, `tag`, `message`, `author`,
`template_count`, `change_summary`, `is_active`, `created_at`. `head_version_id` is the highest
version number in the index. `expected_head` on template mutations is the selected version's
current `commit_sha`; a mismatch answers `409 HEAD_MOVED` so concurrent editors refresh instead of
losing work.

For `/prompt-templates?knowledge_product_id=...`: if the Knowledge Product has a library, only rows
for that product's active version are returned (empty when no version is active). If it has no
library, legacy global templates with `knowledge_product_id IS NULL` remain usable. This is the
source the Pipeline create/edit dropdown calls.

Error codes: `PROMPT_LIBRARY_NOT_FOUND`, `PROMPT_LIBRARY_EXISTS`,
`KNOWLEDGE_PRODUCT_NOT_FOUND`, `INGESTION_SERVICE_UNAVAILABLE`, `PROMPT_TEMPLATE_NOT_FOUND`,
`PROMPT_TEMPLATE_NAME_TAKEN`, `PROMPT_TEMPLATE_ALREADY_SCOPED`, `PROMPT_TEMPLATE_SCOPE_CONFLICT`,
`HEAD_MOVED`, `NO_CHANGES`, `VERSION_EXISTS`, `INVALID_MESSAGE`, `INVALID_CONTENT`,
`PROMPT_TEMPLATE_TOO_LARGE`, `PROMPT_GIT_ERROR`.

## 4. Backend behaviour

### Data model

Migration `018_prompt_libraries` (revision `018`, down `017`) adds:

| Table | Key columns |
|---|---|
| `prompt_libraries` | `id` UUID PK, `knowledge_product_id` string unique indexed, `knowledge_product_name` snapshot, timestamps. One per Knowledge Product; no cross-DB FK. |
| `prompt_library_versions` | `id`, `library_id` FK cascade, `version_no`, `commit_sha` (current version commit), `tag` (`v<N>`), `message` (latest commit message), `author`, `template_count`, `change_summary` JSONB, `is_active`, `created_at`. Unique `(library_id, version_no)` and `(library_id, commit_sha)`; partial unique index `uq_prompt_library_active_version` for one active row per library. |
| `prompt_templates` (altered) | Adds `knowledge_product_id` (nullable for legacy global rows) and `slug`. The old global unique name index is replaced by expression unique index `(COALESCE(knowledge_product_id, ''), name)` and partial unique `(knowledge_product_id, slug)`. `content` remains the active materialized cache. |
| `chat_pipeline_traces` (altered) | Adds nullable `prompt_template_id`, `prompt_version_no`, `prompt_commit_sha` for the template version a turn ran on. |

The migration is idempotent and keeps legacy templates usable with `knowledge_product_id = NULL`.

### Git repository

One bare Dulwich repository per Knowledge Product lives under `PROMPT_GIT_ROOT`
(default `data/prompt-repos`, resolved against the backend directory; gitignored):
`kp-<library_uuid_hex>.git`. Dulwich is used directly, so the API needs no `git` executable and
no native libgit2.

Repository layout at every commit:

- `manifest.json` — schema 1, template list with `id` (stable UUID), `slug`, `name`,
  `description`, and content path.
- `prompts/<slug>.md` — the raw UTF-8 system message. Slugs are server-generated lowercase
  `[a-z0-9-]` and stay stable when a template is renamed.

Each version has its own branch `refs/heads/version-v<N>` and an annotated tag `v<N>`. A commit is
append-only; the tag and branch ref track the version's current snapshot:

1. Creating a library writes `v1` (optionally importing legacy templates with their existing
   UUIDs) and makes it active.
2. Creating a version copies the selected base snapshot into a new branch/tag `v<N>` without
   activating it.
3. Editing templates under a version appends a commit to that version's branch (with parent equal
   to the version's current commit) and moves its tag to the new commit. Other versions are
   untouched.
4. Each write takes `pg_advisory_xact_lock` for the library, reconciles missing/changed DB rows
   from Git tags, checks `expected_head` against the selected version's `commit_sha`, and updates
   the version row (`commit_sha`, `tag`, `message`, `author`, `template_count`, `change_summary`).
   If the version is active, `PromptRepository.replace_for_library(kp_id, snapshot)` immediately
   upserts/removes that Knowledge Product's `prompt_templates` rows while preserving template UUIDs.
5. `Activate` reads the chosen version's snapshot from Git, materializes `prompt_templates`, and
   moves the active flag. Inactive versions keep their edits private; activating one later switches
   pipelines and the Pipeline dropdown to its snapshot.

`PromptGitStore` lives in `libs/shared/src/rag_shared/prompt_git.py`; API route code is in
`apps/rag-api/src/rag_api/routes/prompt_libraries.py`. Git failures surface as coded errors, and
`expected_head`/advisory locking handles concurrent writers.

### Runtime prompt resolution and traces

- `PromptRepository.resolve(template_id)` returns `ResolvedPrompt` with content, template id,
  `knowledge_product_id`, active version id/no and commit SHA.
- `assistants.py` resolves the pipeline's template (or request override) and rejects a scoped
  template belonging to a different Knowledge Product with `422 PROMPT_TEMPLATE_KP_MISMATCH`.
  Legacy global templates (`knowledge_product_id IS NULL`) stay usable from any pipeline.
- `chat.py` uses the same resolution for guardrails `template_scope` policy and for the turn
  trace: `chat_pipeline_traces` stores `prompt_template_id`, `prompt_version_no` and
  `prompt_commit_sha`; span attributes include `rag.prompt.template_id`,
  `rag.prompt.version_no`, `rag.prompt.commit_sha` and filterable Langfuse copies.
- A legacy library import updates rows in place with `knowledge_product_id`/`slug`, keeping the
  UUID pipelines already stored.
- The primary API process is the Git writer. Multiple API replicas require a shared
  `PROMPT_GIT_ROOT` volume and rely on the PostgreSQL advisory lock for write serialization.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `prompt_libraries`, `prompt_library_versions` | list/detail | bootstrap, new versions, template edit commits, active flag |
| `prompt_templates` | active list/detail/chat resolution | activation and active-version edits materialize this cache; legacy import scope/slug |
| Bare Git repo per library | version snapshots, diffs | version branches `version-v<N>`, commits, moving `v<N>` tags |
| `chat_pipeline_traces` | — | prompt version metadata per turn |
| Settings | `PROMPT_GIT_ROOT`, `PROMPT_GIT_AUTHOR_NAME`, `PROMPT_GIT_AUTHOR_EMAIL`, `PROMPT_TEMPLATE_MAX_BYTES` (default 65536) | — |

## 6. Limits and notes

- A version is an editable snapshot: template edits add Git commits on its branch and move its
  `v<N>` tag to the latest commit; the internal commits remain in Git history. There is no
  delete-version endpoint; `DELETE /api/prompt-libraries/{library_id}` permanently removes an
  archived library (one whose Knowledge Product was deleted).
- Editing an inactive version does not affect pipelines or the Pipeline dropdown until that
  version is activated. Editing the active version updates the active cache immediately.
- Deleting a template from the active version removes its `prompt_templates` row; a pipeline still
  pointing at that UUID answers `404 PROMPT_TEMPLATE_NOT_FOUND` until repointed. The page warns
  when the selected product's pipelines reference the template.
- Library creation validates the Knowledge Product through the ingestion API and snapshots its
  name; a product with an existing library answers `409 PROMPT_LIBRARY_EXISTS`.
- Prompt content is capped at `PROMPT_TEMPLATE_MAX_BYTES` UTF-8 bytes; commit messages are trimmed
  and capped at 500 characters. No shell or user-controlled repository paths are used.
- Offline evaluation resolves and pins the pipeline's active prompt template on the run
  (`prompt_template_id`, `name`, `version_no`, `commit_sha`, `system_prompt`), so scores are
  attributable to a prompt version. Guardrails config is still not applied offline; turn traces
  carry prompt version metadata for live chat.
- There is no GitHub remote in this implementation. The local repository is canonical; an
  optional one-way Git mirror/export can be added without changing runtime reads.
- The old packaged catalog under `/prompts` and its unused frontend helpers remain legacy code;
  the Prompts page no longer calls them.

## 7. The seeded default

Migration `003` inserts one row, `Default RAG`, whose content is `RAG_SYSTEM_PROMPT` imported from
the generation library, guarded by `WHERE NOT EXISTS (SELECT 1 FROM prompt_templates)`. It starts
as a legacy global template (`knowledge_product_id IS NULL`) and can be imported into a Knowledge
Product's library with its UUID preserved.

## 8. Worked example

1. Select a Knowledge Product on `/prompts`; create its library, optionally selecting legacy
   global templates to import.
2. Click `New version`, keep the active version as the base, enter a message, and create the new
   version. Select it in the version rail and use `New template` / `Edit` as many times as needed;
   every save stays under that version.
3. While an older version is active, the Pipeline Create/Edit dropdown still lists only that
   version's templates. Click `Activate version` on the new version and the dropdown switches to
   its templates.
4. Attach a template to a pipeline on the Pipelines page or select it as a per-turn override on
   Chat; the assistant rejects a template scoped to a different Knowledge Product.
5. Ask through the assistant; the active template becomes the system message, the guardrails
   service enforces it as `template_scope`, and the turn trace records the template's version and
   commit SHA. To roll back, activate the older version; to copy a snapshot forward, create a new
   version from it. The end-to-end script `backend/scripts/e2e_assistant_pipelines.py` creates and
   edits templates through the version-specific API and cleans them up.

## 9. Related pages

- `06-pipelines.md` attaches a template to a pipeline; its dropdown reads the active version for
  the selected Knowledge Product.
- `14-guard-config.md` explains the `template_scope` rail and how a template governs scope.
- `07-chat.md` describes the per-turn prompt-template override.
