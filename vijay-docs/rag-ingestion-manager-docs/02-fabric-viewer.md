# 02 — Fabric Viewer

## 1. Purpose and Route

The Fabric Viewer is the browse and upload surface for the objects the ingestion service stores.

| Nav / entry | Component | Route |
|---|---|---|
| Fabric Viewer | `frontend/src/pages/BrowsePage.tsx` | `/browse` |
| Folder workspace | `frontend/src/pages/DirectoryPage.tsx` | `/browse/:name` |
| File viewer | `frontend/src/pages/FileViewerPage.tsx` | `/browse/:name/view/:fileId` |

Legacy redirects: `/directories` → `/browse`, `/directories/:name` → `/browse/:name`, `/directories/:name/view/:fileId` → `/browse/:name/view/:fileId` (`frontend/src/App.tsx`).

There is **no standalone `/upload` page**. Uploads now happen from the Knowledge Fabric page (manual-upload source bucket) and from the folder surfaces below. The old chunked-upload client (`uploadFileChunked`) was removed; the backend `/api/uploads/*` routes remain for direct callers.

## 2. UI Layout and Sections

### `/browse` — BrowsePage

- Header **Fabric Viewer** with **Refresh files** and a **Manage sources** link to `/sources`.
- Source selector over `GET /api/sources`, option text `name (bucket) — N connectors`; first source auto-selected.
- Summary strip: bucket, file count, connector count.
- Search filters `file.key` case-insensitively. Sortable columns **File name**, **Size**, **Modified**, **ACTIONS**. The name cell shows the last key segment with the folder prefix beneath it.
- Each row opens a viewer modal with three tabs:
  - **Preview** — images/PDF use the direct content URL; CSV renders a table; JSON is pretty-printed; everything else renders as Markdown.
  - **Raw text** — fetched text in a `<pre>`.
  - **Details** — file name, folder, bucket, byte size, last modified, direct link.
- Footer: **Download** (content URL) and **Close**. Escape closes; the dialog is `role="dialog"`.

### `/browse/:name` — DirectoryPage (folder workspace)

- Header = folder name; actions **Refresh**, **Open viewer** (when a synced file exists), **Manage Knowledge Fabric**.
- Table **Name / Status / Size / Updated**, with row actions **View**, **Original**, **Rename** (inline), **Delete**.
- Status badges: `processing` → Syncing, `synced` → Synced, `failed` → Failed, `duplicate` → Duplicate.
- A duplicate row shows "Same as <original>" and can navigate to the original.
- Polls every 300 s while the route is active.

### `/browse/:name/view/:fileId` — FileViewerPage

- Breadcrumb Overview / Fabric Viewer / folder / filename; status counts `synced`, `processing`, `duplicate`; **Refresh**.
- Sidebar lists folder files; only `synced` rows link.
- Main panel: `processing` shows a "still syncing" alert, `failed` shows the error, `duplicate` shows the original link, `synced` renders an inline `<iframe>` at `GET /api/files/{id}/view`.
- Polls every 300 s while viewing.

### `FileBrowser` component (upload surface)

`components/Sources/FileBrowser.tsx` is mounted on the Knowledge Fabric page (`/sources` drawer and `/sources/:id` Source Files tab), not on `/browse`.

- Flat/Folder toggle, breadcrumb path bar, dropzone upload, paginated table (20 rows).
- Upload is enabled only for manual-upload and legacy local sources; connector buckets are read-only.
- Delete asks for confirmation and calls `deleteSourceFile`.
- It uploads with `uploadSourceFiles(sourceId, files)` → `POST /api/sources/{source_id}/files`.

## 3. API Endpoints Used

| Method | Endpoint | Service | Caller |
|---|---|---|---|
| `GET` | `/api/sources` | 8007 | BrowsePage source selector |
| `GET` | `/api/sources/{source_id}/files?prefix=` | 8007 | BrowsePage, FileBrowser |
| `GET` | `/api/sources/{source_id}/files/content?key=` | 8007 | preview, download, images, PDFs |
| `POST` | `/api/sources/{source_id}/files` | 8007 | FileBrowser upload |
| `DELETE` | `/api/sources/{source_id}/files?key=` | 8007 | FileBrowser delete |
| `GET` | `/api/directories/{name}/files` | 8007 | DirectoryPage, FileViewerPage sidebar |
| `GET` | `/api/files/{file_id}` | 8007 | FileViewerPage |
| `GET` | `/api/files/{file_id}/view` | 8007 | inline viewer iframe |
| `PATCH` | `/api/files/{file_id}` | 8007 | rename (`{"new_name": ...}`) |
| `DELETE` | `/api/files/{file_id}` | 8007 | folder delete |
| `POST` | `/api/uploads/init` | 8007 | legacy chunked upload (no UI caller) |
| `PUT` | `/api/uploads/{upload_id}/chunks/{n}` | 8007 | legacy chunk upload |
| `POST` | `/api/uploads/{upload_id}/complete` | 8007 | legacy stitch/verify/enqueue |

## 4. Backend Behaviour

- **Source files** (`apps/api/routes/sources.py`): `GET /{id}/files` lists the MinIO bucket (or `storage/local_sources/<folder>`); `POST /{id}/files` writes each non-empty object under a sanitized name, recomputes `total_files`/`total_size_bytes`, and triggers the source-to-product/pipeline sync in the background; `DELETE` removes the object and re-triggers; `GET /files/content` streams raw bytes with a guessed media type.
- **Folder files** (`apps/api/routes/directories.py`, `files.py`): directories are metadata rows; file rows carry `status`, hashes and duplicate pointers. `PATCH`/`DELETE` enqueue `file_manager` jobs and return `202`.
- **Chunked upload** (`apps/api/routes/uploads.py`, `file_manager`): init → chunk PUT → complete stitches, checks magic bytes, verifies the client SHA-256, detects duplicates by content hash, and enqueues storage. Unchanged server-side.
- **Parsing/indexing** happens later, not at upload. `src/ingestion_service/core/page_yielder.py` dispatches on suffix then MIME:

  | Input | Extractor | Result |
  |---|---|---|
  | PDF | PyMuPDF | one page per PDF page; optional 150 dpi PNG |
  | DOCX | python-docx | paragraphs joined, one page |
  | CSV | `csv` | rows joined, one page |
  | JSON | `json` | array → one page per item; object → one page; invalid → raw text |
  | Markdown/text/log | UTF-8 | one page |
  | anything else | UTF-8 fallback | one page, warning logged |

  There is no OCR and no image/audio/video parser; unknown binary formats index as best-effort text.
  Structured files (`.sql`, `.csv`, `.xlsx`/`.xls`, `.parquet`, `.json`, `.xml`) are additionally loaded into real tables in the product's Postgres schema when `relational_pgvector` is enabled; the text page path above still runs for the other destinations.

## 5. Data and Configuration Touched

- MinIO: source buckets named `source-<name>-<id8>`; folder files under `storage/uploads/...`; local sources under `storage/local_sources/<folder>`.
- Tables: `directories`, `files`, `sources`, `source_connectors`, `source_scrape_files`.
- Queue: `file_manager:jobs` for rename/delete/complete jobs.
- No destination store is written from these routes; indexing is done by the pipeline runner or the product fanout.

## 6. Limits and Notes

- `GET /api/sources/{id}/files` returns only `key`, `size`, `last_modified`. There is no per-file content type, etag or chunk count.
- BrowsePage filters on `file.key` only; it does not search content.
- The folder viewer iframe at `/api/files/{id}/view` is built without credentials. If `API_KEY` is set, that iframe receives 401; source-content previews append `api_key` and work.
- Rename and delete are asynchronous; the UI reflects the result on the next poll/refresh.
- The chunked-upload API has no frontend caller; a direct caller must send all three requests.
- Uploads into a source immediately schedule sync for linked Knowledge Products and pipelines, so an upload is ingested without a manual sync button.
