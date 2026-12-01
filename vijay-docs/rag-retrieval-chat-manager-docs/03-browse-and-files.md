# 03 — Browse and Files

**Routes:** `/browse`, `/browse/:name`, `/browse/:name/view/:fileId`
**Components:** `frontend/src/pages/BrowsePage.tsx`, `DirectoryPage.tsx`, `FileViewerPage.tsx`

## 1. Purpose and route

Two different stores are both called "folder", and this family covers both:

| Route | Component | Purpose | Store |
|---|---|---|---|
| `/browse` | `BrowsePage.tsx` | Select one MinIO source, list its objects, preview one | MinIO buckets |
| `/browse/:name` | `DirectoryPage.tsx` | Show the files of one folder workspace | local filesystem |
| `/browse/:name/view/:fileId` | `FileViewerPage.tsx` | Preview one stored file and its neighbours | local filesystem |

The family has **no sidebar entry**. It is reachable by URL, from the Upload page, and from the
pages' own empty-state buttons. `AppLayout.tsx` parses the path with `useRouteParams`: the viewer
branch is matched first, then `/browse/:name`, then `/directories/:name` (legacy). `BrowsePage`
mounts on the exact paths `/browse` and `/directories`.

Legacy redirects in `App.tsx`: `/directories` → `/browse`, `/directories/:name` →
`/browse/{name}`, `/directories/:name/view/{fileId}` → `/browse/{name}/view/{fileId}`.
`/files/:id/view` has no redirect; it matches the viewer branch and the page rewrites the URL to
`/browse/{dir}/view/{fileId}`.

All three pages call the **ingestion API on port 8007** (`API_URL`), not the retrieval API.

## 2. UI layout and sections

`/browse` — source and object browser:

| Area | Content |
|---|---|
| Header | Title, description, breadcrumbs `Overview > Folders / Sources`, `Refresh Files`, `Upload Files` |
| Source toolbar | Select of every source (name, bucket, connector count); bucket, file count, connector count |
| Search row | Substring filter over `file.key`, `Showing n of m file(s)` |
| File table | `File Key / Name`, `Size`, `Last Modified`, `Actions` |
| Preview modal | Tabs `Rendered Visualizer`, `Raw Code / Text`, `Metadata & Links` |

`Upload Files` links to `/upload`. The modal previews by extension: images as `<img>`, `csv` as a
comma-split table, `json` pretty-printed, `pdf` in an `<iframe>`, anything else rendered as markdown.

`/browse/:name` — folder workspace:

| Area | Content |
|---|---|
| Header | Folder name, breadcrumbs `Overview > Folders > {name}` |
| Actions | `Refresh`, `Open viewer` (first synced file), `Upload here` (passes `state.directory`) |
| Panel | `n files`, table of `Name`, `Status`, `Size`, `Updated`, actions |

Row behaviour: a `synced` file links to the viewer and offers `View`; a `duplicate` file shows
`Same as {duplicate_of_file_name}` plus `Original`; any other status shows rename and delete.

`/browse/:name/view/:fileId` — file preview:

| Area | Content |
|---|---|
| Top bar | Breadcrumbs `Overview > Folders > {folder} > {file}`, a count line, `Refresh` |
| Sidebar | Every file of the folder with status badge and size; synced files are links |
| Main panel | File name, one status message, preview frame |

The preview frame is `<iframe src="{API_URL}/api/files/{id}/view">`, rendered only when the file is
`synced`. Other statuses show a specific message (`processing`, `failed` with the error,
`duplicate`, or "Select a synced file").

## 3. API endpoints used

| Method | Path | Client function | Used by |
|---|---|---|---|
| `GET` | `/api/sources` | `listSources()` | `/browse` |
| `GET` | `/api/sources/{id}/files` | `listSourceFiles(id, prefix)` | `/browse` |
| `GET` | `/api/sources/{id}/files/content?key=` | `getSourceFileContent(id, key)` | `/browse` preview |
| `GET` | `/api/directories/{name}/files` | `listDirectoryFiles(name)` | `/browse/:name`, viewer |
| `GET` | `/api/files/{id}` | `getFile(id)` | viewer |
| `GET` | `/api/files/{id}/view` | built inline from `API_URL` | viewer frame |
| `PATCH` | `/api/files/{id}` | `renameFile(id, name)` | `/browse/:name` |
| `DELETE` | `/api/files/{id}` | `deleteFile(id)` | `/browse/:name` |

`getSourceFileContent` uses a bare `fetch` with no `X-API-Key` header; with a key configured the
preview fails and the modal shows the error text. The same applies to the image and PDF frames.

## 4. Backend behaviour

- **Sources.** `GET /api/sources` lists buckets newest first. `GET /{id}/files` reads the whole
  bucket (`prefix` only), with no pagination; a MinIO failure after 5 s returns an empty list and
  logs a warning.
- **Folder list.** `GET /api/directories/{name}/files` returns the file records ordered
  `created_at DESC`, with soft-deleted rows filtered out.
- **Rename.** `PATCH /api/files/{id}` validates `new_name` (1–512 chars) and answers `202` with
  `{job_id, status: "processing"}`; the rename runs in the background, so the new name appears only
  after the worker finishes.
- **Delete.** `DELETE /api/files/{id}` answers `202` with a job id and deletes in the background.
  There is no confirmation dialog on this page.
- **View.** `GET /api/files/{id}/view` serves the stored bytes inline and answers
  `404 FILE_NOT_AVAILABLE` unless the file is `synced` and has a stored path.
- **Upload.** The source path writes through `POST /api/sources/{id}/files`; the folder path uses
  the chunked upload described in `05-upload.md`.

State and refresh:

| Page | Load | Polling |
|---|---|---|
| `/browse` | sources on mount, objects when the selection changes | none |
| `/browse/:name` | `listDirectoryFiles(name)` | every 300000 ms (5 min) while visible |
| Viewer | `getFile`, then `listDirectoryFiles` | every 300000 ms while the path contains `/view/` |

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| MinIO bucket objects | yes | no (upload links to `/upload`) |
| `files` rows (name, status, size, duplicate links) | yes | rename, delete (async jobs) |
| `directories` / folder workspaces | yes | no creation |
| `storage/local_sources/<name>` | yes | no |

A rename or delete of a `processing` file is disabled in the UI. A duplicate file cannot be renamed.

## 6. Limits and notes

- No pagination or server-side search on `/browse`; the browser filters the loaded array.
- The source list is not refreshed when another page creates a source — the page stays mounted, so
  reload the browser. `Refresh Files` reloads only the object list of the selected source.
- A partial failure that is not an `ApiError` is swallowed by the catch blocks, so the alert bar can
  stay empty.
- `listDirectories` and `DirectorySummary` are exported by `api.ts` with no caller.
- The `download` attribute on the cross-origin content link is ignored by the browser, so the file
  usually opens instead of saving.
- The legacy `/files/:id/view` branch works, but the prop fallbacks for the folder name are dead in
  the current mount.

## 7. Behaviour detail

| Behaviour | `/browse` | `/browse/:name` |
|---|---|---|
| Selected object | One source at a time; the first is selected by default | One folder workspace per route |
| Search | Client-side substring over `file.key` | None |
| Sort | Server order | Server order, `created_at DESC` |
| Paging | None; the whole bucket is returned | None |
| Empty state | `No files in this bucket` | `Upload files` button carrying `state.directory` |

The preview modal resets to the Visualizer tab and clears the previous body on every open. A fetch
error is stored in the body, so the Raw tab shows the message instead of an empty pane. The metadata
tab lists key, bucket, size in bytes, `last_modified` and a link to the raw content endpoint.

The viewer's sidebar is built from the folder list, so a file that appears after the last poll shows
up within five minutes or on `Refresh`. Navigation inside the sidebar swaps only the file id and
keeps the folder.

## 8. Related pages

- `05-upload.md` describes both upload targets and the chunked protocol.
- `04-sources.md` describes the source records the `/browse` selector reads.
- `02-knowledge-store.md` covers the read-only product mirror, which is a different "store" view.
