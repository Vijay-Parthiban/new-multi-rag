# 04 — Sources

**Routes:** `/sources`, `/sources/:id`
**Components:** `frontend/src/pages/SourcesPage.tsx`, `frontend/src/pages/SourceDetailPage.tsx`

## 1. Purpose and route

A **source** is one MinIO bucket plus zero or more connectors that feed objects into it. This family
lists, creates, syncs and deletes sources, and shows one source's connectors, catalogue and bucket
files.

| Route | Component | Purpose |
|---|---|---|
| `/sources` | `SourcesPage.tsx` | List, create, sync and delete sources |
| `/sources/:id` | `SourceDetailPage.tsx` | Connectors, catalogue, bucket files |

Neither route has a sidebar entry. `AppLayout.tsx` mounts `SourcesPage` on the exact path
`/sources` (`isSourcesExact`) and `SourceDetailPage` from the `source-detail` branch of
`useRouteParams`; the detail page is keyed by the id, so a change of id remounts it.

Both pages read and write the state through the **ingestion API on port 8007**, not the retrieval
API. The ingestion manager's own pages carry more controls and remain the authority for connector
semantics.

## 2. UI layout and sections

`/sources`:

| Area | Content |
|---|---|
| Header | `Data Sources`, engine pill, description, `New Source` |
| Banners | Info banner for a result message, error banner, both closable |
| Stat cards | `Total Data Sources`, `Attached Connectors`, `Syncing Sources`, `Isolated MinIO Buckets`; the first three also set the status filter |
| Toolbar | Search over name and bucket; filter pills `All`, `Active`, `Syncing`, `Error`; grid and table toggle |
| Content | Card grid or table of the filtered list |
| Create dialog | Modal with one field, `Source Name` |

A card shows the name, a status dot and `StatusBadge`, the connector count, the bucket with a copy
button, up to four connector badges and `+n more`. Actions are `Sync Now`, trash and `Manage`. The
whole card is a keyboard-operable button that opens the detail page. The `Error` pill appears only
when at least one source is in error. The filter treats `enabled === false` as not active, and
`syncing` / `processing` as syncing.

`/sources/:id`:

| Area | Content |
|---|---|
| Header | Breadcrumb, name with status badge, copyable bucket pill, `Back to Sources`, `Sync All Connectors` |
| Stat cards | `Source Status` with time, `Attached Connectors` |
| Tabs | `Connectors Catalogue` (count), `Bucket Storage Files` (count) |
| Tab 1 | `Active Attached Connectors`, then the `Integration Catalogue` |
| Tab 2 | `FileBrowser` for the bucket |
| Modal | Attach or configure form for one connector |

An attached connector card shows the catalogue icon, type, monitor mode (`LIVE` or `{n}m interval`),
status badge, last sync, and `Sync Now`, `Configure`, trash. The catalogue is a hardcoded array of
12 entries in the page; a category filter narrows it to cloud, database, files or workspace.

The files tab renders `components/Sources/FileBrowser.tsx` with `allowUpload={false}` and
`allowDelete={false}`. It offers flat or folder view, breadcrumb navigation, sort by name/size/
modified, 20 rows per page, and is otherwise read-only.

## 3. API endpoints used

| Method | Path | Client function | Used by |
|---|---|---|---|
| `GET` | `/api/sources` | `listSources()` | list, poll |
| `POST` | `/api/sources` | `createSource(body)` | create dialog |
| `DELETE` | `/api/sources/{id}` | `deleteSource(id)` | list |
| `POST` | `/api/sources/{id}/sync` | `triggerSourceSync(id)` | list, detail |
| `GET` | `/api/sources/{id}` | `getSource(id)` | detail, poll |
| `GET` | `/api/sources/connectors` | `listConnectors()` | detail (result discarded) |
| `POST` | `/api/sources/{id}/connectors` | `addSourceConnector(...)` | detail |
| `PATCH` | `/api/sources/{id}/connectors/{cid}` | `updateSourceConnector(...)` | detail |
| `DELETE` | `/api/sources/{id}/connectors/{cid}` | `deleteSourceConnector(...)` | detail |
| `GET` | `/api/sources/{id}/files?prefix=` | `listSourceFiles(id, prefix)` | detail, browser |

Neither page calls `GET /{id}/connectors/{cid}`, the pipeline link routes, `PATCH /{id}` or the
events route. `triggerConnectorSync(sourceId, connId)` ignores its second argument and posts to the
whole-source sync route, so a single-connector sync is not available.

## 4. Backend behaviour

- **Create.** `POST /api/sources` requires `name` (1–128 chars, trimmed, unique). `source_type`
  defaults to `minio`. The bucket is `{prefix}-{safe_name}-{first 8 chars of the id}` with prefix
  `source` by default. The server calls `ensure_bucket` and registers the source poller. The new
  source has no connector.
- **Sync.** `POST /api/sources/{id}/sync` sets the status to `syncing`, clears the error and
  enqueues a Pathway sync job. A disabled source answers `{"status": "error", "message": "Source is
  disabled"}`. The success payload carries no `message`, so the page always shows its fallback.
- **Delete.** `DELETE /api/sources/{id}` removes the Knowledge Product, pipeline and scrape-file
  links, then the local folder or the whole MinIO bucket, then the row, stops the poller and answers
  `{"status": "deleted"}`. It is destructive and not undoable; a bucket delete failure is logged but
  does not stop the row delete.
- **Connectors.** `POST`, `PATCH` and `DELETE` manage one connector of a source. The server accepts
  only `google_drive`, `s3` and `azure_blob`; any other type answers `422 INVALID_CONNECTOR`. A
  local-filesystem source rejects every connector with `422 CONNECTORS_NOT_SUPPORTED`.
- **Files.** `GET /{id}/files` returns the object keys of the bucket with no paging.

Polling: the list reloads every 30000 ms while `pathname === "/sources"`; the detail page reloads
the source and its files every 20000 ms.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `sources` rows (name, bucket, status, enabled) | yes | create, delete |
| Source connectors (type, config, monitor mode, interval) | yes | attach, update, remove |
| MinIO bucket objects | yes (read-only browser) | no upload, no delete |
| Knowledge Product / pipeline / scrape-file links | — | deleted with the source |

Validation limits: source name 1–128; connector type 1–64 and on the three-entry allow list;
monitor mode `live` or `scheduled` (default `live`); sync interval 1 minute or more. The bucket
prefix is an ingestion setting.

## 6. Limits and notes

- The hardcoded catalogue offers 12 types while the server accepts 3, so nine cards always fail on
  save. `listConnectors()` is fetched and discarded.
- No source rename and no monitor-default edit from this frontend (`updateSource` has no caller).
- No pipeline link or unlink (`linkSourceToPipeline` / `unlinkSourceFromPipeline` have no caller).
- `Open & Visualize` in `FileBrowser` is hardcoded to `http://127.0.0.1:8007/api/sources/{id}/files?key=...`,
  but the list route reads `prefix`, so the new tab shows the whole JSON list.
- With `allowDelete` false the Delete button is hidden, but Enter or Space on a focused row still
  calls the delete handler, which confirms and deletes the object.
- A failed `listSourceFiles` or `listConnectors` does not stop the page; a full-page error appears
  only when the source itself fails to load.

## 7. The attach flow in detail

`Clicking a catalogue card` opens the modal prefilled with that connector type's default config
(`defaultConfigFor` in `ConnectorConfigForm`). For example `s3` gets `bucket`, `access_key_id`,
`secret_access_key`, `region` and `prefix`. The modal also holds:

| Control | Values |
|---|---|
| Monitor mode | `live` (webhooks) or `scheduled` |
| Sync interval | Minutes (1 or more); the server also accepts 5–86400 seconds |
| Connector-specific fields | From the catalogue entry |

`Attach Connector` posts to `/api/sources/{id}/connectors`; `Save Changes` in edit mode patches the
connector. `Sync Now` on a card and `Sync All Connectors` both hit the whole-source sync route.
Removing a connector confirms first, then deletes it.

Only the first three catalogue cards can succeed. The server allow list is `google_drive`, `s3` and
`azure_blob`; a card for `postgres`, `mysql`, `mongodb`, `web_scraper`, `confluence`, `sftp`,
`google_sheets`, `onedrive` or `sharepoint` fails with `422 INVALID_CONNECTOR`.

## 8. The files tab

`FileBrowser` is read-only here (`allowUpload` and `allowDelete` false). It derives folders from the
`/` in each key relative to the current prefix, offers breadcrumb navigation and an up button, sorts
by name, size or modified, and pages 20 rows at a time. Its empty state reads: "Files in this MinIO
bucket are automatically ingested and updated via configured connector sync streams."

`Sync All Connectors` does not confirm first; deleting a source and deleting a connector both do.
