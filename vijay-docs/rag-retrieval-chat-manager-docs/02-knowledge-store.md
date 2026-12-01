# 02 — Knowledge Store (read-only mirror)

**Sidebar label:** Knowledge Store · **Routes:** `/knowledge-store`, `/knowledge-store/:id`
**Components:** `frontend/src/pages/KnowledgeStorePage.tsx`, `frontend/src/pages/KnowledgeProductPage.tsx`

## 1. Purpose and route

The retrieval manager exposes the ingestion manager's Knowledge Products as a **read-only mirror**,
so a RAG pipeline can be pointed at an existing product without leaving this app, and the state of
that product can be inspected.

| Route | Component | Purpose |
|---|---|---|
| `/knowledge-store` | `KnowledgeStorePage.tsx` | List every product, `Refresh`, `View` one |
| `/knowledge-store/:id` | `KnowledgeProductPage.tsx` | Read-only configuration view of one product |

Nothing on either page creates, edits, pauses or deletes a product. The ingestion manager is the
only writer. The route params are parsed by `useRouteParams` in `AppLayout.tsx`
(`type: "knowledge-product"`), and the detail page is keyed by the id so a change of id remounts it.

## 2. UI layout and sections

List (`/knowledge-store`):

```
+----------------------------------------------------------------------------------+
| Knowledge Store                                                                   |
| "View only — the Knowledge Products configured in the Ingestion Manager." [Refresh]|
+----------------------------------------------------------------------------------+
| Total Products | Connected MinIO Buckets | Active RAG Sinks | Fanout Architecture  |
+----------------------------------------------------------------------------------+
| Product card                                                                      |
|  name [RUNNING | PAUSED] [status]                                   [View ->]     |
|  description                                                                      |
|  Linked MinIO Source Buckets (n): chips of source name + (minio_bucket)           |
|  Configured Destination Stores: one card per destination option                   |
|    name, [RUNNING | PAUSED], description, per-product store name,                 |
|    [Test Connection] -> Connected / Failed                                        |
|  Linked RAG Pipelines (n): cards with collection, strategy, chunk size, embedding  |
+----------------------------------------------------------------------------------+
```

Detail (`/knowledge-store/:id`):

```
+----------------------------------------------------------------------------------+
| Overview > Knowledge Store > {name}                        [<- Back] [Refresh]      |
| name [RUNNING|PAUSED] [status] ["Scheduled every 10s"]                            |
+----------------------------------------------------------------------------------+
| Source Buckets | Files Indexed | Pages Indexed | Last Sync                        |
+----------------------------------------------------------------------------------+
| Live Fanout                                                                       |
|   MinIO bucket -> Parse & chunk -> cache_redisvl / lexical_opensearch /            |
|                                    relational_pgvector / vector_qdrant             |
|   Added n | Updated n | Deleted n | Unchanged n | Pages n                          |
|   live event log                                                                  |
+----------------------------------------------------------------------------------+
| Destination Stores (n running)                                                    |
|   name, badge, description, store name, last sync, last error, [Inspect Store]     |
+----------------------------------------------------------------------------------+
| Ingested Files: File Key | Source | Status | Pages | Destinations | Updated        |
+----------------------------------------------------------------------------------+
```

`RUNNING` / `PAUSED` is derived, not stored: a product runs when `product.enabled` is true and at
least one destination is enabled. The second badge is the ingestion `status` (`IDLE`, `SYNCING`,
`SYNCED`, `ERROR`), which reports the last run rather than the configuration.

Main actions:

- **Refresh** on the list sends one empty `PATCH` per product through `Promise.allSettled`, then
  re-reads the list.
- **Refresh** on the detail page sends the same empty `PATCH` for that product, then re-reads the
  product and its files.
- **Test Connection** on a destination card probes that destination with the product's config.
- **Inspect Store** opens the destination visualizer (Qdrant vectors with a UMAP/PCA scatter,
  OpenSearch terms, Postgres rows, Redis keys and TTLs).
- Revisiting `/knowledge-store` re-reads the list without syncing, because `AppLayout` keeps the
  page mounted and a mount effect would run only once.

## 3. API endpoints used

Both pages call the ingestion API directly (`API_URL`, port `8007`).

| Method | Path | Client function | Used by |
|---|---|---|---|
| `GET` | `/api/knowledge-products` | `listKnowledgeProducts()` | list |
| `GET` | `/api/knowledge-products/destinations/options` | `getDestinationOptions()` | both |
| `PATCH` | `/api/knowledge-products/{id}` | `refreshKnowledgeProduct(id)` | both — empty body, manual sync |
| `POST` | `/api/knowledge-products/{id}/test-connection` | `testDestinationConnection(...)` | list |
| `GET` | `/api/knowledge-products/{id}` | `getKnowledgeProduct(id)` | detail |
| `GET` | `/api/knowledge-products/{id}/files` | `listProductFiles(id, {limit: 50})` | detail |
| `GET` | `/api/knowledge-products/{id}/events` | `useProductEvents(id)` (SSE) | detail |
| `GET` | `/api/knowledge-products/{id}/inspect/{destination_type}` | `inspectDestinationStore(...)` | detail |

The ingestion API allows every origin, so the cross-origin calls from port `5174` succeed. The
practical consequence is that port `8007` must be reachable from the browser.

The RAG API mounts a same-prefix proxy on `8001` (`routes/knowledge.py`, six routes forwarding over
`httpx` to `settings.ingestion_service_url`). No frontend code calls it; these pages use `apiFetch`.

## 4. Backend behaviour

Manual sync exploits a documented property of `PATCH`, because the ingestion API has no sync route
by design (`POST /{id}/sync` answers 404):

1. `PATCH /api/knowledge-products/{id}` ends with `register_knowledge_poller(product.id)`.
2. `register_knowledge_poller` re-reads the product and always fires one immediate sync.

`KnowledgeProductUpdateRequest` has every field optional, so `PATCH {}` is valid and changes
nothing. `refreshKnowledgeProduct` sends that empty body and the page re-reads immediately.

The SSE endpoint publishes nine event kinds, which is what the timeline renders:
`tick_start`, `tick_done`, `file_start`, `file_synced`, `file_failed`, `file_deleted`,
`destination_start`, `destination_done`, `destination_failed`. `useProductEvents` uses `fetch` and a
`ReadableStream` rather than `EventSource`, because `EventSource` cannot send the `X-API-Key` header.
It keeps the last 300 events and reconnects after 3 s.

`Inspect Store` reads the destination live through the ingestion inspector; the retrieval backend
is not involved.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| Knowledge Product rows, their sources and destinations | yes | indirect: the poller re-run may sync |
| MinIO bucket contents and destination stores | yes (inspect) | no |
| `product.sources[].file_count`, `status`, `error_message`, `last_sync_at` | yes | no |

Settings read on the ingestion side include the bucket prefix and the poll interval; this frontend
reads none of them.

## 6. Limits and notes

- No create, edit, pause, resume, configure or delete. The ingestion manager keeps those controls.
- `Test Connection` is a probe, not a mutation, which is why it stayed.
- No pagination, filtering or search over the product list.
- The list card renders a destination error only on the detail page.
- The detail page polls `GET /{id}` and `GET /{id}/files` every 5 s while it is open, so the
  timeline keeps moving when the SSE stream reconnects.
- The visualizer reads a store once when the modal opens or its tab changes; `Refresh Live Data` is
  the only other read.
- The type carries `modality_mode`, `text_embedding_model`, `image_embedding_model` and image
  fields in the API payload; this mirror surfaces none of them, and extra JSON keys are ignored.
