# 03 — Knowledge Fabric

## 1. Purpose and Route

Knowledge Fabric is where storage sources are created and managed. Every source owns an isolated MinIO bucket (or a legacy local folder).

| Page | Component | Route |
|---|---|---|
| Source list | `frontend/src/pages/SourcesPage.tsx` | `/sources` |
| Source detail | `frontend/src/pages/SourceDetailPage.tsx` | `/sources/:id` |

Two kinds of source exist:

- **Apache NiFi connector source** (`source_type: "minio"`) — pull from Google Drive, Amazon S3 or Azure Blob Storage through connectors.
- **Manual Upload source** (`source_type: "minio_manual"`) — files are written straight into the source bucket from the browser.
- **Local filesystem source** — legacy `local-*` buckets or a source whose `config.source_type` is `local_filesystem` read from `storage/local_sources/<folder_name>`; it accepts the same manual upload route and can hold structured test files (CSV, Excel, Parquet, JSON, XML, SQL).

## 2. UI Layout and Sections

### `/sources` — SourcesPage

- Header **Knowledge Fabric**, description, **+ New Source**.
- Stat cards: Total Data Sources, Attached Connectors, Syncing Sources, Isolated MinIO Buckets.
- Search plus grid/table toggle. Grid cards and table rows show Name, Storage Location, Status, Connectors, Last Updated, Actions.
- Card actions: Pause All / Resume (only when the source has connectors), Files / Upload Files (opens the file drawer), Manage (→ `/sources/:id`), Delete. Pause/Resume flips `enabled` on every connector sequentially.
- **New Source** dialog: name, two radio tiles (NiFi connector source / Manual upload source), bucket-name preview. Manual sources open the file drawer immediately; connector sources navigate to the detail page.
- Delete uses an in-app `ConfirmDialog` naming the bucket and warning that the bucket and all objects are deleted.
- The list refetches every 30 s while `/sources` is active.

### `/sources/:id` — SourceDetailPage

- Header: source name, bucket pill, status badge, back link.
- Stat cards: Source Status, Attached Connectors, Total Synced Files and size.
- Banner for manual sources ("files are stored directly in the MinIO bucket").
- **Web scrape panel** (all sources except legacy local): switch, max depth 0–5, max pages 1–500, member manifests (`*_scrp.txt`), Save, Rescan now.
- Tabs (hidden for manual/local sources):
  - **Connectors Catalogue** — attached connector cards (mode, status, last sync, Pause/Resume, Configure, Delete) and the three-tile connector catalogue. Header action **Pause All Connectors / Resume All Connectors**.
  - **Source Files** — `FileBrowser`. Manual/local sources get upload and delete; connector buckets are read-only and show no Actions column.
- Connector modal: connector form, monitor mode (immediate live / scheduled), interval value plus unit (seconds minimum 5 / minutes). Delete uses `ConfirmDialog`.
- Detail page refetches every 20 s while open.

## 3. API Endpoints Used

All on the ingestion API (host `8007`), router prefix `/api/sources` (`apps/api/routes/sources.py`).

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/sources/connectors` | static connector catalogue |
| `GET` | `/api/sources` | list sources |
| `POST` | `/api/sources` | create manual or connector source |
| `GET` | `/api/sources/{id}` | one source with connectors and links |
| `PATCH` | `/api/sources/{id}` | rename, monitor mode, intervals, enabled |
| `DELETE` | `/api/sources/{id}` | delete source, bucket/folder, links |
| `POST` | `/api/sources/{id}/connectors` | attach connector |
| `GET` | `/api/sources/{id}/connectors/{cid}` | read connector |
| `PATCH` | `/api/sources/{id}/connectors/{cid}` | update config / pause / resume |
| `DELETE` | `/api/sources/{id}/connectors/{cid}` | detach connector |
| `POST` | `/api/sources/{id}/connectors/{cid}/sync` | sync one connector |
| `POST` | `/api/sources/{id}/pipeline/{pid}` | link source to pipeline |
| `DELETE` | `/api/sources/{id}/pipeline/{pid}` | unlink |
| `GET` | `/api/sources/{id}/files` | list objects |
| `POST` | `/api/sources/{id}/files` | upload one or many files |
| `DELETE` | `/api/sources/{id}/files?key=` | delete object |
| `GET` | `/api/sources/{id}/files/content?key=` | raw content |
| `POST` | `/api/sources/{id}/sync` | manual sync of all connectors |
| `GET` | `/api/sources/{id}/webscrape` | web scrape switch and manifests |
| `POST` | `/api/sources/{id}/webscrape/scan` | rescan manifests |
| `POST` | `/api/sources/{id}/events` | MinIO bucket-notification webhook |

## 4. Backend Behaviour

- **Create** (`create_source`): validates a unique name, derives the bucket `source-<name>-<id8>` for MinIO or `local-<folder>` for legacy local, writes the `Source` row and, for manual sources, marks `config["source_type"] = "minio_manual"`. A source whose bucket starts with `local-` or whose config sets `source_type: "local_filesystem"` reads from `storage/local_sources/<folder_name>`; uploads to that local source stay on disk and the fanout reads them there.
- **Connectors**: only `google_drive`, `s3` and `azure_blob` can be attached; any other id is `422 INVALID_CONNECTOR`. Config validation runs at sync time (`validate_airbyte_connector_config`), and a failure sets the connector `status = "error"`.
- **Polling**: source and product pollers run inside the API process and are re-registered on create/update/pause. Pausing disables every connector; the manual-upload source has nothing to poll.
- **Upload**: `POST /{id}/files` writes objects, recomputes size/count metrics, and calls `_trigger_pipeline_syncs`, which starts `sync_knowledge_product` for every linked product and enqueues pipeline runs. The fanout itself is not run inline.
- **Delete**: removes `knowledge_product_sources`, `pipeline_sources` and scrape rows, deletes the bucket (or local directory), deletes the source, and stops its poller.
- **Web scrape**: a `*_scrp.txt` manifest in the bucket is crawled into generated `.md` pages; status per manifest is exposed through `GET /webscrape`.

## 5. Data and Configuration Touched

- Tables: `sources`, `source_connectors`, `source_scrape_files`, `pipeline_sources`, `knowledge_product_sources`.
- MinIO: one bucket per source, objects browsed by `FileBrowser`.
- Settings: `minio_bucket_prefix` (default `source`), MinIO endpoint and credentials, `scraper_api_url` for scrape jobs.
- Queues: source/pipeline sync queues for connector runs and indexing.

## 6. Limits and Notes

- The connector catalogue is NiFi-only and three entries wide; legacy connector rows can still be edited but return `{"status": "unsupported"}` on sync.
- There is no manual "sync now" button on the page; sync happens through automatic polling, uploads/deletes, the MinIO event webhook, or `POST /{id}/sync` for scripts.
- A deleted source's bucket is deleted too; objects are not recoverable from the UI.
- The frontend `SourceRecord` type declares a `pipelines` field that the API does not return; use `pipeline_ids` / `pipeline_links`.
- Deleting a source removes its product and pipeline links. Destination cleanup is owned by the product fanout and its ledger, not by the source delete route.
