# 05 — Upload

**Route:** `/upload` · **Component:** `frontend/src/pages/UploadPage.tsx`

## 1. Purpose and route

One upload page with two targets. The **source** target writes objects into an existing MinIO source
bucket. The **folder** target writes files into a folder workspace through the legacy chunked upload.
All writes go to the **ingestion API on port 8007**, not the retrieval API.

There is no sidebar entry. `AppLayout.tsx` mounts the page persistently when `path === "/upload"`
(`isUpload`); it is reached from `/browse`, from `/browse/:name` (`Upload here` passes
`state.directory`), and by URL.

## 2. UI layout and sections

| Area | Content |
|---|---|
| Header | `Upload Documents`, description, breadcrumbs `Overview > Upload` (the folder name is added when a folder is preset) |
| Banners | Error alert and info alert |
| Target selector | Two radio cards, `MinIO Source Bucket` and `Folder Directory` |
| Source field | Select of every source (name, bucket, connector count) |
| Folder field | Preset badge, or a `Target folder` text input |
| Content type | Three radio cards, `Documents`, `Images`, `Markdown` |
| Drop zone | Click or drop area; hint reads `Accepted: {accept}. Max size 100MB per file.` |
| File list | One row per chosen file with size in MB and `Remove` |
| Submit | `Upload n File(s)`, disabled while submitting, when the list is empty, or when the source target has no source |

Content type sets only the file picker's `accept` string:

| Card | accept |
|---|---|
| Documents | `.pdf,.doc,.docx,.txt,.csv,.json,.xml,.html,.htm` |
| Images | `.png,.jpg,.jpeg,.gif,.webp,.bmp,.tiff,.svg` |
| Markdown | `.md,.mdx,.rst,.txt` |

File admission blocks 14 media extensions (`mp4`, `mov`, `avi`, `mkv`, `webm`, `wmv`, `flv`, `mp3`,
`wav`, `ogg`, `aac`, `flac`, `m4a`, `wma`) plus any `video/` or `audio/` MIME type. A drop with
blocked files shows a synthetic `422 FILE_TYPE_BLOCKED` naming each one and adds only the admitted
files. The `100MB` limit is a hint: there is no client-side size check and no server-side limit on
the source path.

## 3. API endpoints used

| Method | Path | Client function | Target |
|---|---|---|---|
| `POST` | `/api/sources/{source_id}/files` | `uploadSourceFile(...)` | source |
| `POST` | `/api/uploads/init` | inside `uploadFileChunked` | folder |
| `PUT` | `/api/uploads/{upload_id}/chunks/{i}` | inside `uploadFileChunked` | folder |
| `POST` | `/api/uploads/{upload_id}/complete` | inside `uploadFileChunked` | folder |
| `GET` | `/api/sources` | `listSources()` | both (select) |

The chunk `PUT` is a raw `fetch` with no `X-API-Key` header. With a key configured it answers 401 and
the upload aborts.

## 4. Backend behaviour

**Source flow.**

1. Submit requires a source; otherwise the page sets `400 SOURCE_REQUIRED`.
2. Files upload one at a time: `FormData` with one `file` part per request.
3. On success the page reports the count and navigates to `/sources/{id}` after 1200 ms; on failure
   it shows the `ApiError` or a synthetic `500 UPLOAD_FAILED`. The loop stops at the first failure,
   so earlier files remain stored.

Server side (`apps/api/routes/sources.py` in `rag-ingestion-manager/backend`): every part named
`file` or `files` is read into memory,
the name passes through `sanitize_file_name`, and the bytes go to `put_object`. A local-filesystem
source writes to `storage/local_sources/<folder>`. An empty body answers `422 FILE_REQUIRED` or
`422 EMPTY_FILE`; a successful call recomputes `total_files` / `total_size_bytes` and triggers a
background fanout sync. The object key is the sanitized name with no folder prefix.

**Folder flow (legacy chunked upload).**

1. The directory name is `effectiveDir.trim().toLowerCase()`; an empty name returns silently.
2. Per file, `uploadFileChunked(dir, file)` runs three steps:
   - `POST /api/uploads/init` with `directory_name`, `file_name`, `total_chunks`, `total_size`,
     `mime_type`, `client_content_hash` (SHA-256 of the file).
   - `PUT /api/uploads/{upload_id}/chunks/{i}` for every 5 MiB slice.
   - `POST /api/uploads/{upload_id}/complete`.
3. The result counts one `duplicate` or one queued file. A per-file `422 CORRUPTION_DETECTED` is
   collected and the loop continues; any other error aborts the loop.
4. The info line joins the non-zero parts (`n queued for sync`, `n duplicates skipped`,
   `n corrupted file(s) failed integrity check`), then the page navigates to `/browse/{dir}` after
   1500 ms.

The `complete` step stitches the chunks, validates the content type from magic bytes, verifies the
SHA-256 and checks for a duplicate in the folder. It creates the folder workspace when the folder
does not exist yet. A duplicate stores a duplicate record and answers `status: "duplicate"` with no
job.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `sources` rows | yes | no (upload only) |
| MinIO bucket objects | — | create objects |
| Folder workspaces and `files` rows | — | create file records, enqueue fanout |
| Upload staging (`/api/uploads`) | — | init, chunks, complete |

Validation limits: upload directory 1–64 chars, file name 1–512, chunk count 1 or more, declared size
1 byte or more, client hash exactly 64 chars, chunk body non-empty. Server codes include
`INVALID_CHUNK_COUNT`, `INVALID_FILE_SIZE`, `MISSING_CONTENT_HASH`, `SIZE_MISMATCH`,
`FILE_TYPE_BLOCKED`, `CORRUPTION_DETECTED`.

## 6. Limits and notes

- No progress bar and no per-file status; one info line covers the batch.
- No cancel. No folder creation outside the legacy path. The source target writes to the bucket
  root only.
- Both setters of the folder state are unused, so `directoryName` and `usePreset` are constants for
  the life of the page; the `|| directoryName` branch of `effectiveDir` never contributes.
- An empty folder name makes the handler return before it sets any message, so the button looks dead.
- The drop zone is a plain `div` with `onClick`: no role, no tab index, no key handler.
- A partial source upload is not reported: the loop aborts after some files are already stored.

## 7. State

| State | Initial value | Purpose |
|---|---|---|
| `targetType` | `"source"` | Which target the submit uses |
| `sources`, `loadingSources`, `selectedSourceId` | `[]`, `true`, `""` | Source list, filled once by `listSources()` |
| `presetDir` | `location.state.directory ?? ""` | Folder passed by the browse page |
| `directoryName`, `usePreset` | `presetDir`, `!!presetDir` | Constants; no setter is called |
| `newFolderName` | `""` | The folder name for the legacy path |
| `contentType` | `"document"` | Chooses only the file picker `accept` |
| `files` | `[]` | Chosen files |
| `submitting`, `error`, `info`, `dragOver` | `false`, `null`, `null`, `false` | Request state and banners |

`effectiveDir` is `presetDir` when `usePreset` is true, else `newFolderName || directoryName`.
The page polls nothing; the source list is read once per session because `AppLayout` keeps the page
mounted.

Result counts for the folder target: `duplicate` increments the duplicate count, anything else the
queued count. The info text joins only the non-zero parts, and navigation happens after 1500 ms
(1200 ms on the source target).

## 8. Server error codes

| Code | HTTP | Cause |
|---|---|---|
| `FILE_REQUIRED` | 422 | No part named `file` or `files` |
| `EMPTY_FILE` | 422 | Parts present but no bytes |
| `EMPTY_CHUNK` | 422 | A chunk body is empty |
| `INVALID_CHUNK_COUNT` | 422 | `total_chunks` mismatch |
| `INVALID_FILE_SIZE` | 422 | Declared or stitched size invalid |
| `MISSING_CONTENT_HASH` | 422 | Hash absent or not 64 characters |
| `SIZE_MISMATCH` | 422 | Stitched bytes differ from the declared size |
| `FILE_TYPE_BLOCKED` | 422 | Magic bytes name a blocked type |
| `CORRUPTION_DETECTED` | 422 | SHA-256 of the stitched bytes differs |
