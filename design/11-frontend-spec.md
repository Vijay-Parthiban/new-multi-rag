# 11 — Frontends: Navigation, Pages, API Clients and Styling

Two React 19 applications are the operator surface: the ingestion manager (port 5173) and the
retrieval chat manager (port 5174). Both are Vite 6 + TypeScript 5.7 with plain CSS, no UI
library, and `react-router-dom` 7. Page behaviour is documented page by page in
`vijay-docs/rag-ingestion-manager-docs/` and `vijay-docs/rag-retrieval-chat-manager-docs/`;
this file specifies the structure an implementer must reproduce.

## 1. Stack and bootstrap

Dependencies: `react`, `react-dom`, `react-router-dom`, `react-markdown`, `remark-gfm`,
`remark-math`, `rehype-katex`, `katex`. Dev: `vite`, `@vitejs/plugin-react`, `typescript`.

`main.tsx` mounts `<App/>` inside `BrowserRouter` and imports `index.css`. Deep links therefore
need a server fallback to `index.html`; the Vite dev server already provides it.

`App.tsx` contains only legacy redirects (`/directories` -> `/browse`,
`/directories/:name`, `/directories/:name/view/:fileId`, and in the retrieval app
`/dataset-feedback` -> `/dataset-validator`) plus a wildcard route rendering `AppLayout`.

`AppLayout` owns navigation and page mounting. It does not use nested `<Route>` elements:
every page is always mounted inside `PersistentPage` and only the active one is visible, so
in-progress uploads, form fields and running pipelines survive navigation.

```tsx
function PersistentPage({ visible, children }) {
  return (
    <div className={`persistent-page${visible ? " persistent-page--active" : ""}`}
         aria-hidden={!visible}>
      {children}
    </div>
  );
}
```

Visibility is a `path === "/..."` comparison; dynamic pages are matched with regexes and
re-mounted with a `key` on the route id.

## 2. Retrieval app navigation

`const NAV` drives the sidebar; `AppLayout` maps each path to a mounted page:

| Path | Label | Page component | Doc |
|---|---|---|---|
| `/` | Overview | `HomePage` | `01-overview-dashboard.md` |
| `/knowledge-store` | Knowledge Store | `KnowledgeStorePage` | `02-knowledge-store.md` |
| `/browse`, `/browse/:name`, `/browse/:name/view/:fileId` | (not in nav) | `BrowsePage`, `DirectoryPage`, `FileViewerPage` | `03-browse-and-files.md` |
| `/sources`, `/sources/:id` | (not in nav) | `SourcesPage`, `SourceDetailPage` | `04-sources.md` |
| `/upload` | (not in nav) | `UploadPage` | `05-upload.md` |
| `/pipelines` | Pipelines | `PipelinesPage` | `06-pipelines.md` |
| `/chat` | Chat | `ChatPage` | `07-chat.md` |
| `/prompts` | Prompts | `PromptsPage` | `08-prompts.md` |
| `/evaluations` | Real Time Monitoring | `EvaluationsPage` | `09-realtime-monitoring.md` |
| `/dataset-validator` | Dataset Validator | `DatasetValidatorPage` | `10-dataset-validator.md` |
| `/uploaded-datasets` | Uploaded Datasets | `UploadedDatasetsPage` | `11-uploaded-datasets.md` |
| `/synthetic-datasets` | Synthetic Datasets | `SyntheticDatasetPage` | `12-synthetic-datasets.md` |
| `/golden-evaluations`, `/golden-evaluations/runs/:runId` | Offline Evaluation | `GoldenEvaluationsPage`, `EvalRunDetailPage` | `13-offline-evaluation.md` |
| `/leaderboard` | Performance Leaderboard | `LeaderboardPage` | `13-offline-evaluation.md` |
| `/guardrails/dataset` | Guardrails Dataset | `GuardrailsDatasetPage` | `17-guardrails-dataset.md` |
| `/guardrails/config` | Guard Config | `GuardrailsConfigPage` | `14-guard-config.md` |
| `/guardrails/traces` | Guard Traces | `GuardrailsTracesPage` | `15-guard-traces.md` |
| `/guardrails/evaluation` | Guard Evaluation | `GuardrailsEvaluationPage` | `16-guard-evaluation.md` |
| `/archived/:section` | (not in nav) | `ArchivedPage` | archived profiles/libs for prompts, guard configs, guard evaluation, dataset validator, synthetic/uploaded datasets, offline evaluation |
| `/knowledge-store/:id` | (detail) | `KnowledgeProductPage` | `02-knowledge-store.md` |

The router must test `/golden-evaluations/runs/<id>` before the exact `/golden-evaluations`
comparison, or both pages switch on. `KnowledgeProductPage` and `SourceDetailPage` receive the
route id and use it as their React `key`.

The sidebar collapses to a 72 px icon rail (`--sidebar-width-collapsed`) through a chevron
button at its head (`aria-expanded`); the state is stored in `localStorage["sidebar-collapsed"]`
and restored on reload. When collapsed, each nav
link keeps an `aria-label` with its full label. The header carries a theme toggle.

## 3a. Performance Leaderboard route

`/leaderboard` (`LeaderboardPage.tsx`) appears in the retrieval sidebar between Offline Evaluation and
Guardrails Dataset. It reads `/evaluate/leaderboard` and `/evaluate/leaderboard/compare`, supports
single-turn and multi-turn rankings per Knowledge Product, and lets the user pick a baseline and
candidate run for paired comparison.

## 3. Ingestion app navigation

| Path | Label | Page component | Doc |
|---|---|---|---|
| `/` | Overview | `HomePage` | `01-overview-dashboard.md` |
| `/browse`, `/browse/:name`, `/browse/:name/view/:fileId` | Fabric Viewer | `BrowsePage`, `DirectoryPage`, `FileViewerPage` | `02-fabric-viewer.md` |
| `/sources`, `/sources/:id` | Knowledge Fabric | `SourcesPage`, `SourceDetailPage` | `03-knowledge-fabric.md` |
| `/ingestion-profiles` | Ingestion Profiles | `IngestionProfilesPage` | `04-ingestion-profiles.md` |
| `/knowledge-store`, `/knowledge-store/:id` | Knowledge Hub | `KnowledgeStorePage`, `KnowledgeProductPage` | `05-knowledge-hub.md` |

This app has no collapsible sidebar. Its `pages/` folder also contains copies of retrieval
pages (`ChatPage`, `GoldenEvaluationsPage`, guard pages, a validator page and others) that
`AppLayout` never mounts; they are not reachable through the navigation and carry no design
weight.

## 4. Shared components

| Component | Contract |
|---|---|
| `AppLayout` | Sidebar, nav, theme, route matching, persistent page mounting |
| `PageHeader` | `title`, `description?`, `breadcrumbs?`, `actions?`; renders `page-header`, `page-title`, `page-description`, `page-actions` |
| `Breadcrumb` | `items: Crumb[]` |
| `Pager` | Previous / page N of M / Next |
| `StatusBadge` | Status → colour class |
| `RowDrawer` | Right-side detail drawer for a selected table row |
| `MarkdownMessage` | Markdown + GFM + KaTeX with math normalization |
| `TriadPanel` | The RAG-triad scores and their reading |
| `Icons` | Inline SVG icon set used by the nav |
| `Sources/`, `knowledge/`, `visualizers/` | Page-specific composites |
| `ConfigFields`, `DestinationConfigFields`, `ConfirmDialog` (ingestion only) | Destination/profile forms and a themed confirm modal |

Every page renders `<PageHeader>` first, inside a page container, and uses `alert alert-error`
/ `alert alert-warn` / `alert alert-success` for messages rather than ad-hoc boxes.

## 5. API clients and base URLs

Both apps keep one untyped-fetch helper plus typed wrappers; neither uses a query library.

| App | Constant | Default | Use |
|---|---|---|---|
| Retrieval | `API_URL` | `http://127.0.0.1:8007` | Ingestion API: fabric, sources, pipelines, products |
| Retrieval | `RAG_API_URL` | `http://127.0.0.1:8001` | Retrieval API: chat, evaluation, guardrails |
| Ingestion | `API_URL` | `""` (same origin; Vite proxies `/api` to `127.0.0.1:8007`) | Ingestion API |
| Ingestion | `SCRAPER_URL` | `http://127.0.0.1:8000` | Scraper service |
| Ingestion | `RAG_API_URL` | `http://127.0.0.1:8001` | Retrieval API reads |

A comment in both files records why `127.0.0.1` and not `localhost`: on Windows `localhost`
resolves to `::1` first and the backend binds IPv4 only, costing about 2 s per call.
Both apps initialize `keycloak-js` before React mounts (`src/auth.ts`, OIDC Authorization Code +
PKCE, public client `rag-web`) and expose `authFetch`/`authHeaders` which refresh the token and send
`Authorization: Bearer <access_token>`. No browser API key is bundled. `VITE_KEYCLOAK_ENABLED`,
`VITE_KEYCLOAK_URL`, `VITE_KEYCLOAK_REALM`, `VITE_KEYCLOAK_CLIENT_ID` configure the client.

`apiFetch` prefixes the base URL, calls `authFetch`, throws a typed `ApiError` parsed from
FastAPI's `{detail}` or the platform's `{error: {code, message}}`, and returns `undefined` for
204. `streamChat` and `useProductEvents` use `authFetch` + `ReadableStream`, not `EventSource`,
because `EventSource` cannot send the `Authorization` header. File previews/downloads use
`authFetch` + `URL.createObjectURL` so `<img>`, `<iframe>` and download links remain authenticated.
`AppLayout` shows the signed-in username and a `Sign out` button.

`getDatasetCoverage(datasetId)` calls `GET /evaluate/datasets/{id}/coverage`; the
`DatasetCoveragePreview` type mirrors the route (`dataset_id`, `items_total`, the four row counts,
`predicted` full/partial/none per family, `warnings`). `DatasetPreviewItem` and `DatasetItemUpdate`
also expose `reference_contexts`. `getValidatorConversation(profileId, sessionId, kind)` sends the
required `kind` query to the Dataset Validator's conversation-detail route. `evalMetrics.ts` owns the metric catalogue, `skipReasonLabel`
(including the `no_expected_*` metadata skips and `not_recorded`), `strategyCheckKeys(strategy)`,
`metricDefFor`, `headlineMetrics`/`allMetrics`; strategy-kind metrics are non-headline quality
diagnostics included by default in run detail, profile comparison and leaderboard comparison.
`PipelineKnowledgeProduct` includes optional `image_embedding_model`; `pipelineStores` selects it
for `image_vision` and falls back to `text_embedding_model`.

`frontend/src/guardrailsEvalApi.ts` is deliberately separate from `api.ts`: it owns the guard
evaluation dataset/run calls and reuses `RAG_API_URL`, `RAG_API_KEY` and `GuardResult`. Its
`GuardrailsEvalRunResponse` type mirrors the route, including `mode`, `pipeline_slug`,
`config_snapshot` and the aggregate keys, and the create call is
`createGuardrailsEvalRun(datasetId, configId, mode, pipelineSlug)`.

Evaluation clients also cover compare and leaderboard: `compareEvaluationRuns(runId, against)`
calls `GET /evaluate/runs/{id}/compare`, `getLeaderboardRuns(params)` calls
`GET /evaluate/leaderboard`, and `compareLeaderboardRuns(runId, against)` calls
`GET /evaluate/leaderboard/compare`. Run creation carries `evaluation_tier`, `deep_judge_metrics`,
`strategy_config`, prompt pinning/override fields and paired dataset fields. Archived list/detail
clients cover the `/archived` prompt/guard library routes and the `?archived=true` / `/permanent`
profile routes; guard evaluation clients cover versioned datasets and `sample_size`.

Prompt and guard library clients live in `api.ts`: `listPromptLibraries`, `createPromptLibrary`,
`getPromptLibrary`, `createPromptLibraryVersion`, `activatePromptLibraryVersion`,
`diffPromptLibraryVersions`, template mutations, plus `listGuardLibraries`, `createGuardLibrary`,
`getGuardLibrary`, `getGuardLibraryVersion`, `createGuardLibraryVersion`,
`activateGuardLibraryVersion`, `diffGuardLibraryVersions`, and guard-config mutations. Library
version/type definitions mirror `/api/prompt-libraries` and `/api/guard-libraries`.

## 6. Page responsibilities

| Page | Owns |
|---|---|
| `HomePage` | Platform counts, links to each section |
| `KnowledgeStorePage` / `KnowledgeProductPage` | Product list; one product's sources, destinations, pause/resume, live fanout events |
| `BrowsePage` / `DirectoryPage` / `FileViewerPage` | Fabric tree, folder listing, file preview and rename/delete |
| `SourcesPage` / `SourceDetailPage` | Source CRUD, bucket config, crawl/scrape jobs, sync triggers |
| `UploadPage` | Chunked upload (5 MiB chunks, SHA-256), progress, retry |
| `PipelinesPage` | Pipeline create/edit, strategy selection (including Adaptive and Structured RAG), active prompt/guard config dropdowns, retrieval settings, run history |
| `ChatPage` | Sessions, streaming turn, sources, guard block display, message metrics |
| `PromptsPage` | Git-backed prompt library per Knowledge Product: versions, template edits/commits, diff, activation |
| `EvaluationsPage` | Recent turns with online metrics, latency and score columns |
| `DatasetValidatorPage` | Filter Core and strategy profiles by Synthetic/Manual source; Core profile covers all pipelines of its Knowledge Product while strategy covers only its linked pipeline; always render both single-turn and multi-turn kind tabs and allow editing an active version with zero datasets or a missing kind; append graded rows from KP traces (Core) or linked-pipeline traces (strategy) with reference contexts, creating a missing kind's dataset on first add; conversation detail sends the required `kind` query; preview/edit active-version datasets through the synthetic/manual profile/version scope; row editor exposes optional strategy check metadata (`expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`, `expected_columns`) scoped to the row strategy |
| `UploadedDatasetsPage` | Manual profiles/versions, one Core per KP per source and pipeline-linked strategy profiles, manual file upload per kind |
| `SyntheticDatasetPage` | Core and pipeline-linked strategy profiles, version generation with strategy presets, progress, shortfall warnings, row preview with reference contexts, copy-on-write Regenerate, typed structured-source errors |
| `GoldenEvaluationsPage` | Select pipeline; show strategy settings and the truthful retrieval path in the pipeline summary (`structured SQL`, strategy-config summary, image embedding model, strategy-relevant stores only); filter Core and strategy profiles by the Synthetic/Manual source tab and the pipeline's Knowledge Product, auto-switching to the source that has profiles for the selected pipeline; list every strategy profile linked to that pipeline; automatically switch to an available dataset kind (single-turn preferred) when the chosen kind has no dataset on either side, keeping coverage and paired counts visible; choose `evaluation_tier` (`fast`/`standard`/`deep`), deep-judge toggle and optional prompt-template override; clamp `Rows to test` to `${effectiveRows}` Core + strategy and send it as paired `sample_size`; render coverage, prompt version/commit and judge self-preference warning, paired single-turn/multi-turn runs, aggregate KPIs (95% CI under each mean; auxiliary and BLEU/ROUGE/chrF hidden from the grid; judge-failure count), a **Strategy checks** panel covering all strategy-appropriate metrics/skips with `not_recorded` for legacy runs, profile comparison including strategy metrics, triad (`not_applicable` text-context skips render `TEXT-CONTEXT SKIPPED` rather than a run error), categories |
| `EvalRunDetailPage` | One run's config (including tier, prompt version/commit, model replacements), triad, full metric scopes (Overall/Core/Strategy × Retrieval/Reranker/Generation with stage/scope filters), strategy metrics visible without enabling diagnostics, partial metrics shown as `Partial · reason` with `n/total` coverage, legacy missing strategy checks shown as `not_recorded`, Question rows with scope badge, conversation turns for multi-turn, per-row scores including `nonllm_context_precision` / `nonllm_context_recall` and strategy extensions, chunk lists, and comparison against a baseline run |
| `LeaderboardPage` | Ranked runs for the selected Knowledge Product/pipeline and dataset kind, paired baseline-vs-candidate comparison including strategy metrics by default, partial metric status, and links into run detail |
| `GuardrailsDatasetPage` | Guardrails dataset profiles, numbered versions, JSON upload/replace, row preview, activation; independent of Knowledge Products |
| `ArchivedPage` | `/archived/:section`: archived prompt versions, guard library versions, and synthetic/manual dataset profiles; detail view plus permanent-delete confirmation; source pages link here only after KP deletion |
| `GuardrailsConfigPage` | Per-Knowledge-Product Git guard library: versions, snapshot config CRUD generated from the catalog, one shared judge dropdown (writes each model-taking guard's `model`), diff and activation |
| `GuardrailsTracesPage` | Trace table, filters, per-guard stats |
| `GuardrailsEvaluationPage` | Versioned guardrails dataset selector, active Guard Config selector for the selected pipeline's KP, mode picker (Both = two sequential runs), random-row `Rows to test` count (default 5), runs, KPI cards, per-category table |

## 7. State, persistence and polling

State is local `useState`/`useCallback`; cross-page state survives because pages stay mounted.
Loading a page fires its list calls on mount and on relevant selection changes; a failed call
sets an error and never clears the previous data silently.

Polling conventions:

| Page | Interval | Stop condition |
|---|---|---|
| Offline evaluation list | 2500 ms | status `completed` / `failed` |
| Offline run detail | 5000 ms | same |
| Guard evaluation | 3000 ms | same, or 20 min elapsed |
| Synthetic dataset | 1500 ms (self-scheduling `setTimeout`) | no dataset is `queued` / `running` |
| Knowledge product | 5000 ms tick | page hidden |
| Sources / directory / file viewer | 30 s / 5 min / 5 min | unmount |
| Chat message metrics | short retry loop | metrics row exists or terminal error |

A poll is a self-scheduling `setTimeout` when the next call must not overlap the current one
(synthetic datasets, chat metrics); `setInterval` is used for fixed-cadence lists. Guard
evaluation runs are queued on the worker, so its page polls per run id and also refreshes the
run list so a "Both" pair appears.

Selection state that can 404 (a dataset replaced by a new seed/upload) is re-read on a 404 and
the stale selection dropped.

## 8. Streaming

`streamChat(payload, {path = "/chat/stream", traceMode})` POSTs to `RAG_API_URL`, sets
`TRACE_MODE_HEADER = "X-RAG-Trace-Mode"` (`test`/`prod`) when given, and yields parsed server
events. The body is read with `res.body.getReader()` and a `TextDecoder`; the buffer splits on
`\n\n`, each block's `data: ` payload is `JSON.parse`d, and the trailing partial chunk stays in
the buffer. `ChatStreamEvent.type` is `status` | `token` | `done` | `error` | `session` |
`blocked`; session events carry the real `session_id`, `message_id`, `route`,
`metrics_status`, and a block carries `blocked_by_guard`, `blocked_on` and `blocked_title`.

`useProductEvents(productId)` streams fanout progress the same way, keeps the last 300 events,
and retries 3 s after a dropped connection until cancelled.

## 9. Markdown and math

`MarkdownMessage` renders assistant text. `normalizeMathMarkdown` protects code fences and
inline code, converts LLM math notations (`\[..\]` -> `$$..$$`, `\(..\)` -> `$..$`, TeX in
square brackets) only when the body looks like math, drops false-positive `$` spans, collapses
blank lines, and restores code. Plugins: `remarkGfm`, `remarkMath`, `rehypeKatex` with
`{strict: "ignore", errorColor: "inherit"}`. Links open in a new tab with
`rel="noopener noreferrer"`; tables are wrapped in `chat-md-table-wrap` for horizontal scroll.

## 10. Theme and CSS

One stylesheet per app, `src/index.css`, with no CSS modules and no Tailwind. Tokens live in
`:root` and are overridden by `[data-theme="light"]`.

| Group | Tokens |
|---|---|
| Backgrounds | `--bg-canvas`, `--bg-default`, `--bg-subtle`, `--bg-inset`, `--bg-sidebar`, `--bg-glass`, `--bg-glass-hover` |
| Borders / text | `--border-default`, `--border-muted`, `--border-glow`, `--text-primary`, `--text-secondary`, `--text-link`, `--text-link-hover` |
| Accent | `--accent`, `--accent-emphasis`, `--accent-subtle`, `--accent-glow`, `--gradient-accent` |
| Semantic | `--danger`, `--danger-subtle`, `--success-subtle`, `--success-text`, `--warn-subtle`, `--warn-text`, `--processing-subtle`, `--processing-text` |
| Geometry / shadow | `--radius-sm|md|lg`, `--shadow-sm|md|lg`, `--shadow-glow` |
| Layout | `--font-sans`, `--font-mono`, `--sidebar-width`, `--sidebar-width-collapsed` |

The theme is stored in `localStorage["app-theme"]` and applied as `document.documentElement
.dataset.theme`. Persisted pages use `.persistent-page` / `.persistent-page--active`;
component styles are namespaced by feature prefix (`gr-` for guardrails, `dfb-` for the
Dataset Fabric, `fabric-` for the viewer, `chat-md` for markdown).

## 11. Accessibility

- The retrieval sidebar is `<aside aria-label="Workspace">` and its nav is
  `<nav aria-label="Main">`; the collapse button carries `aria-expanded` and both it and the
  theme button carry state-dependent `aria-label`s (`Expand sidebar` / `Collapse sidebar`,
  `Switch to light mode` / `Switch to dark mode`).
- A hidden persistent page is `aria-hidden="true"`; the visible one is `aria-hidden={false}`.
- Interactive non-button elements (rows, cards, drawers, segmented controls) are focusable and
  styled with `:focus-visible` outlines built from the accent token.
- `.sr-only` exists for screen-reader-only labels; icon-only controls always carry an
  `aria-label` or visible text.
- Animations are disabled under `@media (prefers-reduced-motion: reduce)`.
- Status is never colour-only: badges and alert blocks carry text, and a score renders its
  number beside its bar.

## Recreate checklist

- [ ] Scaffold both Vite + React 19 + TypeScript apps with `BrowserRouter`, a wildcard
      `AppLayout` route, legacy redirects in `App.tsx`, `PersistentPage` mounting and the exact
      path predicates (run-detail regex before the evaluation exact match).
- [ ] Build both sidebars from the `NAV` tables, with the retrieval collapse and theme toggle.
- [ ] Add `PageHeader`, `Breadcrumb`, `Pager`, `StatusBadge`, `RowDrawer`, `TriadPanel` and
      the icon set.
- [ ] Add `api.ts` with `ApiError`, `apiFetch`, API-key headers, `getDatasetCoverage` and the two base URLs per app; add `guardrailsEvalApi.ts` on top of the retrieval client.
- [ ] Implement `streamChat` and `useProductEvents` over `ReadableStream`, honouring the
      trace-mode header and a 3 s product-event retry.
- [ ] Implement `MarkdownMessage` with GFM, remark-math, rehype-katex and the math normalizer.
- [ ] Port the `:root` / `[data-theme="light"]` token set, the persistent-page classes and the
      feature prefixes.
- [ ] Include the Guardrails Dataset page (`/guardrails/dataset`), the `/archived/:section`
      viewer and permanent-delete controls, and the profile-scoped Dataset Validator and paired
      Offline Evaluation views.
- [ ] Apply the accessibility conventions above to every interactive element.
