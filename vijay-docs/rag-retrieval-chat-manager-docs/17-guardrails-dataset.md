# 17 — Guardrails Dataset

**Sidebar label:** Guardrails Dataset · **Route:** `/guardrails/dataset` · **Component:** `frontend/src/pages/GuardrailsDatasetPage.tsx`
**API:** `backend/apps/rag-api/src/rag_api/routes/guardrails_datasets.py` (prefix `/api/guardrails-datasets`)

## 1. Purpose and route

The page manages **guardrails dataset profiles**. It applies the same profile → numbered version →
uploaded file workflow as Uploaded Datasets, without binding a Knowledge Product because guardrails
datasets are evaluated against a `GuardrailsConfig`, not a RAG pipeline.

Each profile has a unique name and holds numbered versions. Each version holds at most one guardrails
JSON dataset file. Uploading to a version replaces the version's previous dataset and its rows.
Exactly one version per profile may be marked active. A version's dataset is written to
`guardrails_golden_datasets`, so the Guard Evaluation page sees it in its dataset selector and can run
`service`, `pipeline` or `Both` evaluations against it.

`AppLayout.tsx` mounts the page for `path === "/guardrails/dataset"` (`isGuardrailsDataset`). Requests
go to `RAG_API_URL` (port `8001`). The page has no Knowledge Product or pipeline selector.

## 2. UI layout and sections

Profile list:

| Area | Content |
|---|---|
| Page header | `Guardrails Dataset`, description, `Refresh` |
| Profiles | `New profile` action |
| Profile form | `Name`, `Description`, `Create profile`, `Cancel` |
| Profile cards | Name, description, version count, `Open` |

Profile workspace:

| Area | Content |
|---|---|
| Back link | `<- All profiles` |
| Header | Profile name, description, `New version`, delete-profile action |
| `New version` | Optional `Version no` and `Description`; `Create version` |
| Versions table | `Version`, `Rows`, `Status`, `Created`, `Active`, `Actions` (`View` / `Close`, `Activate`, delete) |
| Version detail | Selected version header (`v<n>`, description, active badge or `Activate version`) |
| Guardrails dataset slot | File facts (`Rows`, `File`, `Uploaded`), JSON file picker, `Upload dataset` / `Replace dataset`, `View rows`, `Delete` |
| Rows viewer | Paginated table (`#`, `Text`, `Phase`, `Expected`, `Guard`, `Category`); row click opens a row-detail panel with full text, expected verdict and metadata |

Activation is disabled on a version with no uploaded dataset; the button tooltip reads
`Upload a guardrails dataset first`. The rows table uses a fixed page size of 20.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/guardrails-datasets/profiles` | List profiles with `version_count` |
| `POST` | `/api/guardrails-datasets/profiles` | Create a profile (`name`, `description`) |
| `GET` | `/api/guardrails-datasets/profiles/{id}` | Profile with versions and dataset summaries |
| `DELETE` | `/api/guardrails-datasets/profiles/{id}` | Delete a profile when it has no versions |
| `POST` | `/api/guardrails-datasets/profiles/{id}/versions` | Create a version (`version_no` optional, `description`) |
| `POST` | `/api/guardrails-datasets/versions/{id}/activate` | Make this version the profile's active one |
| `DELETE` | `/api/guardrails-datasets/versions/{id}` | Delete a version, its dataset rows and its stored file |
| `POST` | `/api/guardrails-datasets/versions/{id}/dataset` | Multipart `file`; upload or replace the version's dataset |
| `DELETE` | `/api/guardrails-datasets/versions/{id}/dataset` | Delete the version's dataset and stored file |
| `GET` | `/api/guardrails-datasets/versions/{id}/items?offset=&limit=` | Paginated rows of the version's dataset |

Client functions in `api.ts`: `listGuardrailsDatasetProfiles`, `createGuardrailsDatasetProfile`,
`getGuardrailsDatasetProfile`, `deleteGuardrailsDatasetProfile`, `createGuardrailsDatasetVersion`,
`activateGuardrailsDatasetVersion`, `deleteGuardrailsDatasetVersion`,
`uploadGuardrailsVersionDataset`, `deleteGuardrailsVersionDataset`, `listGuardrailsVersionItems`.

Guard Evaluation reads the resulting datasets through
`GET /guardrails-evaluate/datasets?versioned_only=true`; no separate publish step is required.

## 4. Backend behaviour

**Profiles.** Names are trimmed and unique. A duplicate answers `409 PROFILE_NAME_TAKEN`. A profile
with any version answers `409 PROFILE_HAS_VERSIONS` on delete. There is no archive state on this page.

**Versions.** `POST /profiles/{id}/versions` opens an empty version. If `version_no` is absent the next
number is assigned; a duplicate requested number answers `409 VERSION_NO_TAKEN`. A version starts
`status: "empty"` and `row_count: 0`. Activation deactivates the profile's other versions and sets
`is_active=true` on the requested one.

**Upload.** `POST /versions/{id}/dataset` requires a non-empty file with a `.json` suffix. The file is
parsed by `eval_core.guardrails_dataset_schema.parse_guardrails_golden_json`: either a JSON list of
rows or an object with an `items` array. Parse errors answer `422 INVALID_DATASET`; an empty body
answers `422 EMPTY_FILE`; another suffix answers `422 UNSUPPORTED_FORMAT`.

Every row stores `text`, `phase`, `expected_blocked`, `expected_guard`, `category` and `metadata`.
The extra guardrails row fields (`query`, `answer`, `chunks`, `expected_masked`, `severity`,
`acceptable_guards`, `expected_flags`, `derive_block`) are folded into `metadata`, matching
`/guardrails-evaluate/datasets/upload`. A second upload into the same version deletes the previous
dataset and its rows first (and its evaluation runs through the dataset cascade). The new dataset is
named `<profile name> v<version_no>`, linked to the profile and version, and the version changes to
`status: "completed"` with `row_count` equal to the uploaded item count.

**Storage.** Files are stored in `settings.dataset_fabric_bucket` (default `dataset-fabric`) at
`guardrails_datasets/<profile_id>/v<version_no>/<filename>`. No ingestion source lists this bucket, so
the file never reaches a Knowledge Product's destinations. Storage failure answers
`503 STORAGE_UNAVAILABLE`; a failed database write removes the newly stored object.

**Read / delete.** `GET /versions/{id}/items` returns rows from
`guardrails_golden_dataset_items` in creation order with offset/limit paging. Deleting a dataset
resets the version to `status: "empty"` and `row_count: 0`, then removes the stored object. Deleting a
version deletes its dataset and stored object too.

**Guard Evaluation visibility.** Versioned uploads are ordinary `guardrails_golden_datasets` rows with
`profile_id` and `version_id` set. The Guard Evaluation page requests `versioned_only=true`, which
filters on `version_id IS NOT NULL`; it lists every versioned dataset, including non-active versions,
while unversioned legacy seed/upload datasets remain excluded from the page (the legacy list endpoint
still returns them for scripts). The active flag is a profile-level marker, not a filter on Guard
Evaluation.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `guardrails_dataset_profiles` | yes | create, delete |
| `guardrails_dataset_versions` (version number, description, active flag, status, row count) | yes | create, activate, delete, update on upload/delete dataset |
| `guardrails_golden_datasets` (adds `profile_id`, `version_id`, storage fields, filename, format, row count) | yes | create/replace/delete |
| `guardrails_golden_dataset_items` | yes (rows endpoint) | create/delete with dataset |
| `guardrails_eval_runs` / `guardrails_eval_run_items` | — | deleted when their dataset is replaced or deleted |
| MinIO `dataset-fabric` objects under `guardrails_datasets/` | — | put/delete |

Migration `022_guardrails_dataset_versions` creates the profile/version tables and adds the
link/storage columns to `guardrails_golden_datasets`.

## 6. Limits and notes

- Only guardrails JSON is accepted; CSV/Excel/Parquet RAG dataset formats are not supported here.
- Rows are read-only on this page; the page does not edit individual guardrails rows.
- The page enforces activation only for a version that holds a dataset; the backend activation route
  does not reject an empty version.
- Deleting a profile requires deleting or removing all versions first. There is no permanent-delete or
  archive action on this page.
- Replacing a version's dataset deletes the prior dataset and its evaluation runs; there is no
  copy-on-write history within one version. Use a new version to keep both.
- All profiles and versions are global to the retrieval database; they are not scoped to a Knowledge
  Product or guard library.

## 7. Related pages

- [16 — Guard Evaluation](./16-guard-evaluation.md) consumes these datasets and owns GuardrailsConfigs
  and the evaluation runs.
- [11 — Uploaded Datasets](./11-uploaded-datasets.md) is the equivalent versioned upload workflow for
  RAG golden datasets bound to a Knowledge Product.
- [14 — Guard Config](./14-guard-config.md) manages the Git-backed guard libraries and configs that
  Guard Evaluation scores against.
