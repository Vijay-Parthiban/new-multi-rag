# 01 — Overview Dashboard

## 1. Purpose and Route

- **Nav label:** Overview
- **Component:** `frontend/src/pages/HomePage.tsx`
- **Route:** `/` (sidebar entry `{ to: "/", label: "Overview", end: true }` in `components/AppLayout.tsx`)
- **Role:** landing page. Shows four counters, four quick-launch cards, a recent-folder grid and a static fanout-engine banner. Read-only; it issues no mutations.

`AppLayout` keeps `HomePage` mounted and toggles visibility, so returning to `/` does not re-run the initial fetch.

## 2. UI Layout and Sections

```
Ingestion Overview
Ingest documents, manage the Knowledge Fabric, and orchestrate the
4-destination Knowledge Hub fanout sync.

[ Connected Data Sources ] [ Workspace Folders ] [ Ingested Files ] [ Knowledge Products ]

Quick Launch Workspaces:
[ Knowledge Fabric ] [ Fabric Viewer ] [ External Connectors ] [ Knowledge Hub ]

Recent Folder Workspaces                                   [ View All ]
<folder card> x up to 6

Universal Multi-Sink Knowledge Engine (2026 Edition)  [ Configure Sinks ]
[ Dense Vector (Qdrant) ] [ Sparse Vector (OpenSearch) ]
[ Relational Chunk (Postgres) ] [ Cache (Redis VL) ]
```

| Section | Content | Data |
|---|---|---|
| Metric cards | `Connected Data Sources`, `Workspace Folders`, `Ingested Files`, `Knowledge Products` | `sources.length`, `directories.length`, sum of `fileCount`, `products.length` |
| Quick cards | Knowledge Fabric → `/sources`; Fabric Viewer → `/browse`; External Connectors → `/sources`; Knowledge Hub → `/knowledge-store` | static `QUICK_LINKS` |
| Recent folders | up to six folder cards, each showing `N files` and a relative time, linking to `/browse/<name>` | `listDirectories()` |
| Engine banner | four static destination tiles plus **Configure Sinks** → `/knowledge-store` | none |

`Knowledge Fabric` and `External Connectors` are separate cards with the same target, `/sources`.

## 3. API Endpoints Used

All three calls run once on mount through one `Promise.all`, each with its own `.catch(() => [])`. The API is the ingestion service (host `8007`; the client uses `VITE_API_URL`, default `""` through the Vite proxy).

| Method | Endpoint | Client function | Used for |
|---|---|---|---|
| `GET` | `/api/sources` | `listSources()` | Connected Data Sources |
| `GET` | `/api/directories` | `listDirectories()` | Workspace Folders, Recent folders, Ingested Files |
| `GET` | `/api/knowledge-products` | `listKnowledgeProducts()` | Knowledge Products |

Backing routes: `apps/api/routes/sources.py` (`GET ""`), `apps/api/routes/directories.py` (`GET ""`), `apps/api/routes/knowledge_products.py` (`GET ""`).

## 4. Backend Behaviour

- `GET /api/sources` runs orphaned local-source cleanup, loads every source with its pipelines and connectors, and returns `_source_to_dict()` per row, newest first.
- `GET /api/directories` returns `[{name, id, created_at}]` ordered by name. It does **not** return per-directory file counts.
- `GET /api/knowledge-products` loads products with sources, destinations and pipelines, computes per-product counters, and returns the product dictionaries.

No aggregation service is called; every counter is computed in the browser from those lists.

## 5. Data and Configuration Touched

- Tables read: `sources`, `source_connectors`, `directories`, `knowledge_products` and their links/counters.
- No table is written, no queue is used, no destination store is touched.
- Configuration: frontend API base URL (`VITE_API_URL`) and Keycloak OIDC settings
  (`VITE_KEYCLOAK_ENABLED`, `VITE_KEYCLOAK_URL`, `VITE_KEYCLOAK_REALM`, `VITE_KEYCLOAK_CLIENT_ID`).

## 6. Limits and Notes

- `GET /api/directories` never populates `fileCount`/`file_count`, so **Ingested Files always renders 0** and each folder card shows `0 files`. The card code still falls back to `created_at` for the timestamp because `updated_at` is not returned either.
- No polling or focus refetch. A counter changes only after a browser reload.
- A failed endpoint degrades to an empty list, so a backend outage can look like "no data".
- Aggregate file/page counters exist only per pipeline at `GET /api/pipelines/{pipeline_id}/stats`; this page does not use them.
- The engine banner is static copy; its tiles are not driven by the destination catalogue endpoint.
