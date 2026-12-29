# 11 — Uploaded Datasets

**Sidebar label:** Uploaded Datasets · **Route:** `/uploaded-datasets` · **Component:** `frontend/src/pages/UploadedDatasetsPage.tsx`
**API:** `backend/apps/rag-api/src/rag_api/routes/uploaded_datasets.py` (prefix `/api/uploaded-datasets`)

## 1. Purpose and route

The page manages **manual dataset profiles**. A manual profile belongs to one Knowledge Product and
holds numbered **versions**; each version holds at most one single-turn file and one multi-turn file,
uploaded by hand. Exactly one version per profile is active, and the Dataset Validator and Offline
Evaluation both read the active one.

Each Knowledge Product has at most one **Core manual profile**, the shared benchmark across
pipelines, plus any number of **Strategy-specific manual profiles**. A strategy profile is linked to
an existing pipeline belonging to the same Knowledge Product; the link and the pipeline's RAG
strategy are snapshotted on the profile, though uploaded rows are authored by hand.

The page never generates rows: it uploads, parses, stores and previews files. Synthetic authoring is
the separate Synthetic Datasets page.

`AppLayout.tsx` mounts the page for `path === "/uploaded-datasets"` (`isUploadedDatasets`). Requests
go to `RAG_API_URL` (port `8001`); the Knowledge Product list comes from the ingestion API on
`8007`. The header `Archived` link opens `/archived/uploaded-datasets`, showing manual profiles
archived when their Knowledge Product was deleted, with profile/row inspection and permanent delete.

## 2. UI layout and sections

Profile list:

| Area | Content |
|---|---|
| Page header | `Uploaded Datasets`, description, `Refresh` |
| Knowledge Product | Select; the profile list is filtered by `knowledge_product_id` |
| `Manual profiles` | `New profile` action |
| Profile form | `Profile type` (`Core profile` / `Strategy-specific profile`), `Existing pipeline` for strategy, `Name`, `Description`, `Create profile`, `Cancel` |
| Profile cards | Name, profile type and linked pipeline/strategy, description, `Fabric profile · <name>`, version count, `Open` |

Profile workspace:

| Area | Content |
|---|---|
| Back link | `<- All profiles` |
| Header | Profile name, product, Fabric profile, `Refresh` |
| Version rail | One row per version: `v<n>`, description, status (`empty` / `completed` / …), datasets held, `Activate`, `Delete` |
| `New version` | Optional version number and description; `Create version` |
| Dataset panes | `Single-turn dataset` and `Multi-turn dataset`, each with its own file picker, `Upload dataset` / `Replace dataset`, `View`, kind-aware counts |
| Rows viewer | Paginated table of the selected kind's rows (`#`, question, ground truth, type, sources) |

The version rail highlights the active version. `Upload dataset` is primary while the pane is empty;
`Replace dataset` is secondary when a dataset already exists for that kind. The viewer pages through
rows with a fixed page size.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/uploaded-datasets/profiles` | Manual profiles (`?archived=true` lists profiles archived with a deleted product) |
| `POST` | `/api/uploaded-datasets/profiles` | Create (`name`, `description`, `knowledge_product_id`, `profile_type`, `pipeline_slug` for strategy) |
| `GET` | `/api/uploaded-datasets/profiles/{id}` | Profile with versions and datasets |
| `DELETE` | `/api/uploaded-datasets/profiles/{id}` | Delete or archive profile (versions, datasets and objects) |
| `DELETE` | `/api/uploaded-datasets/profiles/{id}/permanent` | Permanently delete an archived profile |
| `POST` | `/api/uploaded-datasets/profiles/{id}/versions` | Create version (`version_no` optional, `description`) |
| `POST` | `/api/uploaded-datasets/versions/{id}/activate` | Make active |
| `DELETE` | `/api/uploaded-datasets/versions/{id}` | Delete a version and its objects |
| `POST` | `/api/uploaded-datasets/versions/{id}/datasets` | Multipart `file` + `kind`; uploads or replaces |
| `DELETE` | `/api/uploaded-datasets/versions/{id}/datasets/{kind}` | Delete one kind |
| `GET` | `/api/uploaded-datasets/versions/{id}/items?kind=&limit=&offset=` | Rows of one kind |
| `GET` | `/api/knowledge-products` | Product select (`8007`) |

Client functions in `api.ts`: `listUploadedProfiles`, `listArchivedUploadedProfiles`,
`createUploadedProfile`, `getUploadedProfile`, `deleteUploadedProfile`,
`deleteArchivedUploadedProfile`, `createUploadedVersion`, `activateUploadedVersion`,
`deleteUploadedVersion`, `uploadVersionDataset`, `deleteVersionDataset`,
`listUploadedVersionItems`.

## 4. Backend behaviour

**Profiles.** `POST /profiles` validates the name (1–128), the profile type, and the optional
pipeline link. A duplicate name answers 409. A second Core manual profile for the same Knowledge
Product answers `409 CORE_PROFILE_EXISTS`; a Core profile with a pipeline answers
`422 CORE_PROFILE_HAS_PIPELINE`. A strategy profile requires a pipeline (`PIPELINE_REQUIRED`), the
pipeline must belong to the same Knowledge Product (`PIPELINE_KNOWLEDGE_PRODUCT_MISMATCH`), and its
name and RAG strategy are snapshotted. The page resolves the Knowledge Product through the
ingestion service, snapshots its id and name and creates the matching Fabric profile. Every route
re-checks that the profile is a manual one (`_manual_profile`) and that the version belongs to it
(`_manual_version`).

**Versions.** `POST /profiles/{id}/versions` opens an empty version. A supplied `version_no` that
already exists answers `409 VERSION_NO_TAKEN`; otherwise the next number is taken. The version starts
`status: "empty"` with empty `config` and `progress`, and `fabric_profile_id` copied from the profile.
`POST /versions/{id}/activate` makes it the profile's single active version.

**Upload.** `POST /versions/{id}/datasets` requires a `kind` in `single_turn` / `multi_turn` and a
filename ending in one of `.csv`, `.json`, `.jsonl`, `.xlsx`, `.parquet`. It refuses an empty body,
then parses with `eval_core.dataset_schema.parse_golden_dataset_file`; a parse failure is
`422 INVALID_DATASET` and a file whose derived kind differs from the submitted kind is
`422 KIND_MISMATCH`.

A second upload of the same kind **replaces** the first: the previous object and its rows are
deleted first, so a version never holds two datasets of one kind. The dataset row carries the
optional Fabric profile id (possibly null), `kind`, `storage_bucket`, `storage_key`,
`original_filename`, `source_format` and `row_count`, and is linked to the version.

**Storage.** `resolve_bucket(settings)` returns `settings.dataset_fabric_bucket` (default
`dataset-fabric`). The key is
`datasets/<knowledge_product_id>/<profile_id>/v<version_no>/<kind>/<filename>`
(`eval_core.dataset_storage.versioned_key`). One bucket holds every dataset, and no ingestion source
lists it, so these files never reach a Knowledge Product's destinations. A storage failure answers
`503 STORAGE_UNAVAILABLE`.

**Read.** `GET /versions/{id}/items` returns the dataset rows of one kind with paging. The Dataset
Validator reads the same rows through the dual-scope preview route
(`GET /api/dataset-profiles/{profile_id}/datasets/{dataset_id}`): the path may carry the
synthetic/manual profile id, in which case the dataset's `version_id` must belong to that profile,
or a legacy Fabric profile id where `dataset.profile_id` matches. Row edits use the same scope and
rewrite the canonical snapshot under the profile/version key. `DELETE` on the same path accepts the
same dual scope, removes the object and refreshes the owning version's `row_count_single` /
`row_count_multi` for that kind. The Offline Evaluation page picks the newest dataset of the chosen
kind in the active version.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| Manual profile rows (+ Fabric profile link) | yes | create, delete |
| `synthetic_dataset_versions` (version number, active flag, status, description) | yes | create, activate, delete |
| `golden_datasets` / `golden_dataset_items` | yes | create/replace on upload, delete |
| MinIO `dataset-fabric` objects | yes (rows) | put/delete |
| Knowledge Product identity (id, name) | yes | no |

Upload limits come from the parser: a non-empty `items` list, one kind per file, and the column
aliases described in `13-offline-evaluation.md`. The version `row_count_single` / `row_count_multi`
columns are updated on upload.

## 6. Limits and notes

- A profile can hold several versions; only the active one is visible to the validator and the
  evaluator.
- Uploads accept five formats. A list-valued field is exact only in JSON or JSONL; a CSV cell is
  text, so `reference_context` (or `context`) splits on blank lines into separate passages.
  JSON/JSONL metadata (and CSV metadata columns) may carry optional strategy check labels
  `expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables` and
  `expected_columns`. Offline evaluation scores them when present and records explicit
  `no_expected_*` skips otherwise; the Dataset Validator row editor can add or edit them later.
- Deleting a profile also deletes its versions, datasets, runs and stored objects. Deleting a version
  deletes its objects after the database commit; a failed object delete is logged, not raised.
- The page does not edit rows. Row edits are made in the Dataset Validator's row editor.
- There is no generation progress on this page because nothing is generated: the status of a version
  reflects whether files are present.

## 7. Profile, version and dataset semantics

| Level | Cardinality | Rule |
|---|---|---|
| Profile | Belongs to one Knowledge Product | One Core profile per author/KP; strategy profiles require a same-KP pipeline; multiple strategy profiles may share a pipeline; name unique per author; duplicate name answers 409 |
| Version | Many per profile | Version number unique per profile; exactly one active |
| Dataset | At most one per kind per version | A second upload of the same kind replaces the first |
| Row | Many per dataset | Parsed from the uploaded file; `kind` derived from the rows |

A profile and a version carry an optional Fabric profile link (`fabric_profile_id`). The link can
be null when no Fabric profile exists; the Dataset Validator and Offline Evaluation identify the
dataset by the synthetic/manual profile and its active version, so a version is a numbered slot
inside the same profile rather than a separate dataset identity.

The upload response is the whole `VersionRead`, so the page can refresh the rail without a second
call. The row count is written to `row_count_single` or `row_count_multi` on the version, which is
what the Offline Evaluation page uses to clamp *Rows to test* for each profile.

## 8. Rejections

| Code | HTTP | Cause |
|---|---|---|
| `INVALID_KIND` | 422 | `kind` not `single_turn` / `multi_turn` |
| `UNSUPPORTED_FORMAT` | 422 | Extension not `.csv`, `.json`, `.jsonl`, `.xlsx`, `.parquet` |
| `EMPTY_FILE` | 422 | Zero bytes |
| `INVALID_DATASET` | 422 | Parser or schema error |
| `KIND_MISMATCH` | 422 | The file's rows derive the other kind |
| `VERSION_NO_TAKEN` | 409 | The requested version number exists |
| `CORE_PROFILE_EXISTS` | 409 | The Knowledge Product already has a Core manual profile |
| `CORE_PROFILE_HAS_PIPELINE` | 422 | A Core profile was created with a pipeline link |
| `PIPELINE_REQUIRED` | 422 | A strategy profile was created without a pipeline |
| `PIPELINE_KNOWLEDGE_PRODUCT_MISMATCH` | 422 | The linked pipeline belongs to another Knowledge Product |
| `STORAGE_UNAVAILABLE` | 503 | MinIO refuses the put or delete |

## 9. Related pages

- `12-synthetic-datasets.md` is the generated counterpart of this page.
- `10-dataset-validator.md` turns collected traces into rows in the active version.
- `13-offline-evaluation.md` consumes the active version's datasets.
- `17-guardrails-dataset.md` is the equivalent versioned upload workflow for guardrails datasets.
