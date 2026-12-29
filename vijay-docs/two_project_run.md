# Running the complete platform — `two_project_run.md`

**Last updated:** 2026-12-29

This document is the single run guide for the whole `new-multi-rag` workspace: both backends, both
frontends, and every dependency. Follow it top to bottom on a new machine. Sections 2 to 4 are
mandatory. Section 5 gives the fastest path for a machine that already ran the platform.

**Section 5b is the recommended way to run the platform.** It starts each project as one container
stack, with one command per project and nothing installed on the host. Sections 4 and 5 remain for
running the host processes by hand, which is useful when you are changing their code and want a fast
restart. The documented host commands are the nine `scripts/dev.sh` commands plus the optional
ingestion pathway poller.

The two projects are:

| Project | Directory | Role |
|---|---|---|
| RAG Ingestion Manager | `rag-ingestion-manager/` | Brings documents in from MinIO, extracts them, chunks them, and fans the chunks out to four stores. Owns knowledge products and pipelines. |
| RAG Retrieval & Chat Manager | `rag-retrieval-chat-manager/` | Reads those stores, reranks, answers, streams, applies guardrails, and scores quality. |

They share nothing at runtime except data. The ingestion side writes the knowledge product stores; the
retrieval side reads them. The retrieval side also calls the ingestion API on `8007` to resolve a
pipeline by slug.

---

## 1. Port and service map

Know this table before you start. One row surprises people: **one Qdrant serves everything**, on
`6333`, and LiteLLM is **not** in this repository.

| Service | Host port | Inside compose | Source | Needed for |
|---|---|---|---|---|
| Ingestion API | 8007 | 8000 | this repo | Everything on the ingestion side |
| Ingestion web UI | 5173 | 5173 | this repo | Ingestion pages |
| Ingestion worker | — | — | this repo | Sync jobs, connector polling |
| Ingestion pathway worker | — | — | this repo | Pathway and knowledge pollers |
| Retrieval API | 8001 | 8001 | this repo | Chat, assistants, guardrails, evaluation |
| Retrieval web UI | 5174 | 5174 | this repo | Retrieval pages |
| Retrieval evaluation worker | — | — | this repo | Chat, offline and guard evaluation jobs plus synthesis (`eval` queue) |
| PostgreSQL | 5432 | 5432 | `rag-ingestion-manager/docker-compose.yaml` | `rag`, `ingestion` and `crawler` databases |
| Redis | 6379 | 6379 | `rag-ingestion-manager/docker-compose.yaml` | Ingestion queue, RQ evaluation queue |
| Qdrant | 6333 | 6333 | `rag-ingestion-manager/docker-compose.yaml` | **Everything:** the scraper's `scrape_embeddings` and every `kp_*` knowledge product collection the assistants read |
| MinIO | 9000, 9001 | 9000, 9001 | `rag-ingestion-manager/docker-compose.yaml` | Source document buckets |
| OpenSearch | 9200, 9600 | 9200, 9600 | `rag-ingestion-manager/docker-compose.yaml` | `kp_*` lexical indexes, BM25 |
| Web scraper API | 8000 | 8000 (`scraper` profile) | `web-scrapper-workspace`, run by `scripts/dev.sh scraper-api` | `scrape_embeddings`, the ingestion scraper path |
| Web scraper worker | — | — | `web-scrapper-workspace`, run by `scripts/dev.sh scraper-worker` | Crawl, scrape and page-render jobs |
| Guardrails service | 18000 | 8000 | `rag-ingestion-manager/docker-compose.yaml` | The NeMo Guardrails engine: guard checks, guard traces |
| Keycloak | 8081 | 8080 | `rag-ingestion-manager/docker-compose.yaml` | Browser OIDC login and access tokens; local realm `multi-rag` |
| LiteLLM proxy | 4000 | 4000 | **external** container | Every chat, text embedding, image embedding and rerank call. It requires a key: `OPENAI_API_KEY`, `sk-bot` by default |
| LiteLLM database | 5433 | 5432 | **external** container | LiteLLM's own keys and spend |
| OTel collector | 4317, 4318 | 4317, 4318 | `rag-ingestion-manager/docker-compose.yaml` | OTLP traces/metrics/logs fan-out: Arize AX, Langfuse, Grafana Cloud (redacted traces + metrics/logs), rag-api feedback |
| Grafana dashboards/alerts | — | — | external Grafana stack, applied by `otel/grafana/apply.py` | Monitoring dashboards and alert rules |

Confirm what is already up before you start anything:

```bash
docker ps --format "table {{.Names}}\t{{.Ports}}"
```

---

## 2. Prerequisites

Install these first. The versions are the ones the platform runs on today.

| Tool | Version used | Check | Notes |
|---|---|---|---|
| Docker Desktop | any current release | `docker --version` | Runs the eight infrastructure containers |
| Python | 3.12 or 3.13 | `python --version` | Both backends and every backend library. Prefer 3.12 or 3.13, not 3.14: `scikit-network`, a dependency of the RAGAS evaluation library, publishes no wheel for 3.14 and then needs the Microsoft C++ build tools. |
| `uv` | current | `uv --version` | Both backends use `uv` for dependencies and scripts |
| Node.js | 20 or newer | `node --version` | Both frontends |
| `npm` | ships with Node | `npm --version` | Installs frontend dependencies |
| `git` | any current release | `git --version` | Clones the repository |

One more thing that is not a tool: **a reachable LiteLLM proxy with at least one embedding model and one
chat model**. Without it the ingestion fanout cannot embed a chunk and no assistant can answer. Section 3
lists the model names the platform expects.

---

## 3. Infrastructure

Run this section once per machine. It does not change when the application code changes.

### 3.1 The two external containers

Two services the platform calls are **not declared in this repository**. Start them first, from their
own directories, or provide equivalents and update the environment variables in section 4.

| Container | Host port | Why it is external |
|---|---|---|
| `litellm` | 4000 | The model gateway for chat, text embeddings, page-image embeddings and rerank |
| `litellm_db` | 5433 | LiteLLM's PostgreSQL |

**Qdrant is no longer external.** One Qdrant, declared by the ingestion compose and published on
**6333**, holds the scraper's `scrape_embeddings` collection and every `kp_*` knowledge product
collection. Both projects point `QDRANT_URL` and `QDRANT_KP_URL` at it.

If you keep these in a separate services repository, start that stack before the one below. Each one has
its own compose file, so start it from its own directory. This machine keeps them under
`~/CursorProjects/docker-services/`:

```bash
cd ~/CursorProjects/docker-services/litellm && docker compose up -d   # litellm:4000, litellm_db:5433
```

Both carry `restart: unless-stopped`, so they come back after a reboot but **not** after a
`docker compose down`. Check them:

```bash
docker ps --filter name=^litellm --format "{{.Names}}\t{{.State}}\t{{.Ports}}"
```

If you do not have them, run one LiteLLM yourself and set `LITELLM_BASE_URL` accordingly.

### 3.2 The repository stack

The ingestion compose file is the only one in this repository that declares the shared infrastructure:
PostgreSQL, Redis, Qdrant on 6333, MinIO, OpenSearch, the guardrails service, Keycloak and an
OpenTelemetry collector. A Neo4j service is still declared there and **no destination uses it**; you can
ignore it. The web scraper is declared there too, but it runs on the host (section 4.4).

The build contexts are the monorepo root, so run compose from its own directory:

```bash
cd rag-ingestion-manager
docker compose up -d postgres redis qdrant minio opensearch otel-collector keycloak
```

Keycloak is the browser identity provider. The first `start-dev --import-realm` boot can take
about 1-2 minutes while Quarkus augments and imports `../keycloak/realm-multi-rag.json`; later
starts reuse the `keycloak_data` volume and are faster. The local realm `multi-rag` has realm roles
`rag-admin`, `rag-editor`, `rag-viewer` and local-only users whose password equals the username
(`rag-admin`, `rag-editor`, `rag-viewer`). The Keycloak admin console is `http://localhost:8081`
(`admin` / `admin` unless `KEYCLOAK_ADMIN_PASSWORD` overrides it). These credentials and users are
development defaults only; remove or change them for any shared deployment.

The browser frontends run OIDC Authorization Code + PKCE against public client `rag-web` and send
`Authorization: Bearer <access_token>` to ingestion (`8007`), retrieval (`8001`) and scraper
(`8000`). Both frontends show the signed-in user and a `Sign out` control. Workers and internal
calls keep `X-API-Key: rag-dev-service-key` (`API_KEY` in the local env files); never put that key
in a browser env. Frontend env vars are `VITE_KEYCLOAK_ENABLED`, `VITE_KEYCLOAK_URL`,
`VITE_KEYCLOAK_REALM`, `VITE_KEYCLOAK_CLIENT_ID`.

Wait for the health checks, then start the guardrails service. For local development, run it from
source on host port 18000 (no image build):

```bash
cd .. && sh scripts/dev.sh guardrails-service
```

`scripts/dev.sh guardrails-service` installs the Python 3.12 environment, prepares spaCy/NLTK data,
rewrites `host.docker.internal` to localhost, and runs uvicorn with reload. A container
`guardrails-service` remains available for deployments, but local development does not build it.

The service imports its validator modules at start, so give it about 15 seconds before the first
request. The LLM judge validator also needs LiteLLM on port 4000; the host command rewrites
`host.docker.internal` to `localhost`, while the compose entry sets `extra_hosts` for containers.

OpenSearch takes the longest to become healthy. Check all of them:

```bash
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
curl -s http://localhost:9200/_cluster/health
curl -s http://localhost:18000/health-check
curl -s http://localhost:8000/health
```

### 3.3 Databases and roles

The Postgres image creates the `ingestion` database from its own `POSTGRES_DB` setting. The other two
come from `docker/postgres/init-crawler-db.sql`, which Docker runs **once, on the first start of an empty
data volume**:

| Database | Owner | Used by |
|---|---|---|
| `rag` | `crawler` | Retrieval manager: chat, sessions, guardrails, evaluation, prompt templates |
| `ingestion` | `ingestion` | The `kp_*` pgvector schemas a relational destination writes |
| `crawler` | `crawler` | The web scraper |

Two roles exist: `crawler` and `ingestion`, both with password equal to the role name. `ingestion` is a
superuser and `crawler` is not.

Check them:

```bash
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres -c "\l"
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres -c "\du"
```

If the volume already existed before that script was added, the script does not re-run. Create the two
databases by hand, once:

```bash
docker exec -i rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres \
  < rag-ingestion-manager/docker/postgres/init-crawler-db.sql
```

The same statements, if you prefer to type them:

```bash
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres \
  -c "CREATE ROLE crawler LOGIN PASSWORD 'crawler';"
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres \
  -c "CREATE DATABASE crawler OWNER crawler;"
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d postgres \
  -c "CREATE DATABASE rag OWNER crawler;"
```

The `ingestion` role owns the `kp_*` schemas and is a superuser. The fanout writes them as
`ingestion`, not as `crawler`, because `crawler` has no privileges on those schemas. The `crawler` role
needs no superuser rights: it owns `rag`, and the `rag` schema needs no Postgres extension. Only the
`ingestion` database carries the `vector` extension, and the fanout creates it itself.

Confirm the extension is in place:

```bash
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d ingestion \
  -tAc "select extname from pg_extension"
```

The `relational_pgvector` destination needs `vector` in that list. The fanout runs
`CREATE EXTENSION IF NOT EXISTS vector` before its first table, so the list fills in on the first
fanout.

### 3.4 Models the platform calls

List what the proxy actually serves before you set anything:

```bash
curl -s -H 'Authorization: Bearer sk-bot' http://localhost:4000/v1/model/info | head -60
```

The proxy requires the key. It is the same value the backends send as `OPENAI_API_KEY`.

| Purpose | Setting | Value used today (2026-12-27) |
|---|---|---|
| Dense embeddings | `EMBEDDING_MODEL` | `nvidia-embed-nemo3.5-1B-multimodal` — 2048 dimensions, the size the existing collections carry; code default and `.env.example` match (check a local `.env` override). `collab-embeddinggemma-2` is also served (768 dimensions, text and page images) and can be selected per profile |
| Page-image embeddings | `MULTIMODAL_EMBEDDING_MODEL` | `nvidia-embed-nemo3.5-1B-multimodal` — one rendered page image on a `text_images` profile; a profile may select `collab-embeddinggemma-2` (768 dimensions) |
| Rerank | `RERANKER_MODEL` | `nvidia-nemotron-3.5-rerank-8b` — live proxy alias (code default, `.env.example` and `backend/.env`); a retired `nvidia-rerank` fails chat and is replaced by offline run creation from `/v1/model/info`, recording `rerank_model_replaced` |
| Chat | the pipeline's `chat_model` | code default and local `.env`: `og-muse-ember-1.1`; the pipeline may override another served model |
| Vision chat | `VISION_MODEL` (pipeline `chat_model` for `image_vision`) | `og-muse-ember-1.1-vision`; the pipeline record carries the chosen vision model |
| Evaluation judge | `RAGAS_JUDGE_MODEL` | `og-muse-ember-1.1`; resolved via `GET /v1/model/info` when creating a run, replacement stored in `judge_model_replaced`; `RAGAS_CONTEXT_ENTITY_RECALL_ENABLED=false`, `EVAL_ROW_CONCURRENCY=4` |
| Guardrail judge | `GUARDRAIL_LLM_MODEL` | `og-muse-ember-1.1`; `GUARDRAIL_LLM_MAX_TOKENS=4096`, `GUARDRAIL_LLM_TIMEOUT_S=30`; the Guard Config page's shared Judge model dropdown writes each model-taking guard's `model` |

The old names `nvidia-embed-textonly` and `nvidia-embed-multimodal` reached end of life on
2026-11-23 and are no longer served. Do not set `EMBEDDING_MODEL` to `nvidia-embed-passage`
either: the fanout then falls back to a local model whose vector size does not match the
collection. The 8B nemotron model returns 4096 dimensions, so it needs a new collection; the
existing corpus is 2048. LiteLLM's `/v1/model/info` is the authority for every role; a local
`.env` file can override the code defaults.

### 3.5 Current state (2026-12-29)

- Guard evaluation runs are queued on the `eval` queue, not executed in the request: a run stores
  `mode` (`service` or `pipeline`) and `pipeline_slug`, and the page polls it. The page's `Both`
  choice creates two sequential runs (`service`, then `pipeline`); only those two modes are stored.
  Run exactly one `retrieval-worker`; two workers with different code versions produce inconsistent
  numbers.
- Guardrails judge: `.env.guardrails` sets `GUARDRAIL_LLM_MODEL=og-muse-ember-1.1`,
  `GUARDRAIL_LLM_MAX_TOKENS=4096` and `GUARDRAIL_LLM_TIMEOUT_S=30`; the retrieval client budget is
  90 s. The Guard Config page's one Judge model dropdown writes `model` into each selected guard
  that accepts it. Guard Config manages per-KP Git libraries.
- Datasets (uploaded, synthetic, validator output) live in the `dataset-fabric` bucket and never in
  a source bucket; the ingestion fanout never reads them. Every row carries the canonical
  `reference_contexts` column (migration `017`), and the judge-free
  `nonllm_context_recall`/`nonllm_context_precision` pair scores it. `GET
  /evaluate/datasets/{id}/coverage` and the Offline Evaluation coverage card show counts, per-family
  full/partial/none status and warnings before a run. Synthetic `Regenerate` is copy-on-write
  (new dataset slot, old dataset and its runs kept); uploaded re-upload inside a version still
  replaces the previous dataset and its runs.
- Guardrails datasets have their own `/guardrails/dataset` page: named profiles with numbered
  versions, one uploaded JSON file per version, MinIO key
  `guardrails_datasets/<profile>/v<n>/<file>`, and rows in `guardrails_golden_datasets` with
  `profile_id`/`version_id` links. Guard Evaluation lists versioned datasets only
  (`versioned_only=true`); the active version is a profile marker, not a filter. Replacing a
  version's file replaces its dataset and runs.
- Offline runs apply the pipeline's retrieval strategy, stores, models, session memory and active
  prompt template (pinned as template id/name/version/commit and `system_prompt`); they do not
  apply the pipeline's guardrails config (guardrails are measured live and by Guard Evaluation).
  Runs accept `evaluation_tier` `fast`/`standard`/`deep` and deep-judge diagnostics.
  `structured` and `image_vision` are evaluable and accepted by the Offline Evaluation page.
  `image_vision` skips LLM/non-LLM context metrics and `context_relevance`/`response_groundedness`
  with `image_evidence_not_in_text_context` and scores reference/custom plus visual-citation
  metrics; optional strategy extension fields add route, SQL/result, citation and refusal metrics
  without changing the unified core schema, and missing metadata is recorded as explicit
  `no_expected_*` skips. Offline runs pin pipeline `model_settings` and use
  `image_embedding_model` for `image_vision`. The Offline Evaluation **Strategy checks** panel,
  Full metrics details, profile comparison and Leaderboard comparison show strategy metrics by
  default, with `Partial · reason` for partial rows and `not_recorded` for legacy runs. Structured
  result chunks match paged sources by name; synthetic structured profiles require a structured
  source (`NO_STRUCTURED_FILES`) and raise per-context goldens on small corpora.
  Judge/rerank aliases are resolved against LiteLLM `/v1/model/info` at run creation and
  replacements are stored (`judge_model_replaced`, `rerank_model_replaced`); judge failures are
  recorded as `judge_timeout`/`judge_error` and counted (`judge_failures`, `judge_error_rate`);
  means carry `stderr_*` and 95% `ci95_*`. `ragas_context_entity_recall_enabled=false` and
  `eval_row_concurrency=4` by default. Multi-turn rows score the last answer plus conversation
  metrics; `GET /evaluate/runs/{id}/compare` and the `/leaderboard` page provide paired comparison.
- The retrieval database needs migrations through `022_guardrails_dataset_versions`: `016`/`017`
  add guard eval mode and reference contexts, `018` adds prompt libraries, `019` adds Core/strategy
  dataset profiles, `020` adds guard libraries, `021` adds archive timestamps and `022` adds
  guardrails dataset profile/version tables and upload columns. Run `uv run rag-db-migrate` before
  starting the retrieval API. Ingestion head is `021_structured_strategy`.
- Observability: `rag-api` and `eval-worker` export traces, metrics and logs to the OTel collector;
  full traces go to Arize AX and Langfuse (Phoenix Cloud is retired), a redacted trace copy plus
  metrics and logs go to Grafana Cloud, and chat-turn spans go to rag-api for Dataset Validator.
  Run the worker with `python -m eval_worker.main`: it initializes all three telemetry signals and
  selects `SimpleWorker` on Windows (`rq worker` bypasses telemetry setup). Credentials live in
  gitignored `otel/.env`; four dashboards (Overview, GenAI / LLM, Offline Evaluation, Traces) and
  seven alert rules live in `otel/grafana/` and are applied with `python otel/grafana/apply.py`
  (Grafana service-account token + Prometheus/Mimir datasource). Metric panels use per-series
  clamped deltas so the first exported sample counts; alerts keep `noDataState: OK`.
- Retrieval-to-ingestion metadata reads use the pooled validated `IngestionClient` with a 5 s TTL
  cache; non-image retrieval hits use Redis `{cache_prefix}:ragcache:v1:{kp}:{sync_version}:{digest}`,
  invalidated by `knowledge:sync:version:{product_id}` increments on fanout file changes.
- Live browser verification on 2026-12-24 loaded all ingestion/retrieval routes without JS or
  network errors; `Structured RAG Local` answered from `csv_orders.csv`, the Create Pipeline dialog
  exposed only `Structured RAG` for `Structured RAG KP`, and the Offline Evaluation paired coverage
  card showed 7/7 sources, reference contexts and answers.
- Dataset Validator and Offline Evaluation profile scoping verified on 2026-12-28 through the
  browser: Synthetic/Manual tabs show the selected source's Core profile plus all same-pipeline
  strategy profiles; Core Dataset Validator traces span every pipeline on the Knowledge Product,
  strategy traces only the linked pipeline; dataset preview/edit loads through the synthetic/manual
  profile/version.
- Dataset Validator missing-kind and scoped-delete flow verified in browser on 2026-12-29: a
  zero-dataset active version opened `Edit dataset`; both kind tabs showed `0`; adding a
  multi-turn trace created the kind's dataset and preview; detail returned `added=false` for
  single-turn and `true` for multi-turn; version-scoped `DELETE` returned `204` and reset the
  version `row_count_multi` from `1` to `0`.
- Offline Evaluation coverage/kind fallback and Valero verification on 2026-12-29: Valero Manual
  showed `2/2 sources · 0/2 reference contexts · 2/2 answers` with the non-LLM warning; switching
  from multi-turn BoB to single-only Valero auto-selected Single-turn and loaded coverage. Valero
  paired runs with complete factual ground truths completed `4/4`, `0` failed and `0` judge
  failures; latest run `4a9e4e93-18e9-48ce-b77e-4db0f06eec29` had factual correctness `1.0`.
  Targeted backend tests passed `102 passed`; `npx tsc -b` was clean.
- Strategy checks and explicit skip UI verified on 2026-12-29: all non-vision pipeline runs
  completed Standard paired with `8/8` (Structured Sales) or `10/10` (BoB) rows and 0 judge
  failures; browser screenshots showed structured SQL/skip cards, adaptive rounds/route/subquery
  skips, corrective grader keep/reject against `not a self-reflective strategy`, self-reflective
  `Partial · grader fail-open`, and reasoning `strategy diagnostic not applicable`; Offline
  Evaluation summary showed structured SQL/relational store and strategy-specific settings.
- Paired BoB Vector runs verified on 2026-12-28: single-turn run `f91616ed` and synthetic
  multi-turn run `a85015b8` each completed `10/10` (`5` Core + `5` strategy rows), `sample_size=5`
  after clamping. Run detail shows separate `Core profile · 5 rows` / `Strategy profile · 5 rows`,
  all Retrieval/Reranker/Generation metrics complete, and multi-turn rows expand into
  User/Assistant conversation turns with Answer/Expected and stage diagnosis.
- Observability verified on 2026-12-29: worker startup logs show tracing and metrics exporters;
  fresh chat and eval traffic populated all four Grafana dashboards (`rag-traces` from Tempo);
  Langfuse and Arize AX held full traces while fresh Tempo spans contain no prompt/answer,
  `eval.effective_query` or `eval.raw_ragas` content; seven alert rules evaluate with no active
  RAG alerts.
- Drain the eval worker's stdout to a file/supervisor (a stalled pipe can block a run) and restart
  it after a change to `eval_core`.
- The web scraper is optional for this documentation set: it feeds the legacy scrape collection,
  not a Knowledge Product.

---

## 4. Run the apps on the host, their dependencies in Docker

**This is the mode to use while you change code.** The processes run from source with hot reload, so an
edit takes effect on save and nothing is rebuilt. Postgres, Redis, Qdrant, MinIO and OpenSearch stay in
containers, because those are not files you edit. The guardrails service and scraper run here too, so
their code changes the same way.

Use one terminal per process. Each command below runs in the foreground, so its log stays readable and
Ctrl-C stops only that one.

```bash
sh scripts/dev.sh deps              # start every dependency container
sh scripts/dev.sh guardrails-service # :18000, from source, no image build
sh scripts/dev.sh ingestion-api     # :8007, with --reload
sh scripts/dev.sh ingestion-worker
sh scripts/dev.sh ingestion-web     # :5173
sh scripts/dev.sh scraper-api       # :8000, with --reload, runs crawler-db-migrate first
sh scripts/dev.sh scraper-worker
sh scripts/dev.sh retrieval-api     # :8001, with --reload
sh scripts/dev.sh retrieval-worker
sh scripts/dev.sh retrieval-web     # :5174

sh scripts/dev.sh status            # containers, ports, and which apps are up
sh scripts/dev.sh deps-stop         # stop the dependencies
```

**On Windows use `sh scripts/dev.sh`, not `bash scripts/dev.sh`.** `bash` on the PATH resolves to the
WSL launcher, which has no Docker and no `uv`. `sh` runs the file in the same shell you are already in.
`scripts/dev.sh` has no `pathway-worker` subcommand; the ingestion pathway poller is optional for
local work and runs separately with
`cd rag-ingestion-manager/backend && uv run python -m apps.pathway_worker.main`, or as the compose
`pathway-worker` service.

The `--reload` flag is on the APIs, so a change to a Python file in a backend applies without a restart.
The queue workers have no such flag: they are long-lived consumers, so a change there needs Ctrl-C and
the subcommand again. No frontend needs a flag; Vite hot-reloads on save.

### How the host processes get their settings

Neither backend needs an exported variable. Each reads its own `.env`, then an optional **`.env.local`**
on top, and the later file wins:

| File | Holds | Tracked? |
|---|---|---|
| `rag-ingestion-manager/backend/.env` | The host values: `localhost` on every port | yes |
| `rag-ingestion-manager/backend/.env.local` | Optional host override | no |
| `rag-retrieval-chat-manager/backend/.env` | The **container** names: `postgres`, `redis`, `qdrant`, `host.docker.internal` | no (gitignored) |
| `rag-retrieval-chat-manager/backend/.env.local` | The host values: `localhost` on every port | no |
| `web-scrapper-workspace/.env` | The **container** names, used by the workspace's own compose | yes |
| `web-scrapper-workspace/.env.local` | The host values for the scraper, read after `.env` | no |

`.env.local` is gitignored at the repository root, so it never travels. An unset key falls through to
`.env`, and a real environment variable still beats both.

Two keys are worth checking in that file on a host run: `OTEL_TRACING_ENABLED` must be `true`, and
`OTEL_EXPORTER_OTLP_ENDPOINT` must point at `http://localhost:4318`. The `.env` value, `http://otel:4318`,
names the compose service and does not resolve from the host. With tracing off, no span reaches Langfuse
or Arize AX and no error is logged: a `test` turn and a `prod` turn look the same from the outside.

The retrieval `.env` is written for the containers, so **it is the file that needs a `.env.local`**.
Delete that file and the same backend runs against the containers again with no edit.

Both `Settings` classes resolve the pair **against the backend directory, not the working directory.**
That matters: `rag-db-migrate` runs alembic with `cwd=libs/database`, where a relative `.env` does not
exist, so the migration would fall back to the container hostname `postgres` and fail to resolve it.

### 4.1 Ingestion Manager backend

```bash
cd rag-ingestion-manager/backend
uv sync --all-packages
```

`uv sync --all-packages` is required. A plain `uv sync` installs only the root project and not the
workspace members.

The backend reads `backend/.env`:

```ini
DATABASE_URL=postgresql://ingestion:ingestion@localhost:5432/ingestion
STORAGE_PATH=storage
REDIS_URL=redis://localhost:6379/0
QDRANT_URL=http://localhost:6333
QDRANT_KP_URL=http://localhost:6333
MINIO_ENDPOINT=localhost:9000
OPENSEARCH_URL=http://localhost:9200
```

**PostgreSQL is the only database.** This file used to set
`DATABASE_URL=sqlite+aiosqlite:///storage/ingestion.db`, and `init_db` in
`src/shared/db/session.py` used to catch a failed Postgres connection and switch the whole process
to that SQLite file. The service then served whatever stale rows the file held, for as long as it
stayed up, after printing one line to stdout.

That is not theoretical. It broke chat on 2026-09-28: a host run had written SQLite while every
container read Postgres, so `GET /api/pipelines` returned a pipeline linked to a deleted knowledge
product. The chat page read that pipeline and asked Qdrant for a collection built with a 384-dimension
embedding model while the query embedded at 2048, and the answer was
`Wrong input: Vector dimension error: expected dim: 384, got 2048` — an error that names Qdrant and
hides the database behind it.

The fallback is gone. An unreachable database now stops the service:

```
ERROR:    Application startup failed. Exiting.
```

A stale `ingestion.db` may still sit in the `rag-ingestion-manager_file_storage` volume. Nothing
reads it now. Rename or delete it when you are sure no old run needs it.

The two Qdrant variables name the same server. One Qdrant on 6333 holds everything. Set both anyway:

- `QDRANT_URL` is the legacy scrape store (`scrape_embeddings`) used by the scraper pipeline.
- `QDRANT_KP_URL` is where the ingestion fanout writes knowledge-product collections, and where the
  retrieval service reads them through `KpRetriever`. Set it explicitly: an empty value falls back
  silently, and a fallback that always succeeds would hide a typo rather than fail.

Run the migration, then the API:

```bash
cd rag-ingestion-manager/backend
uv run ingestion-db-migrate
uv run uvicorn apps.api.main:app --host 0.0.0.0 --port 8007
```

Check: `curl -s http://localhost:8007/api/pipelines` returns a JSON array.

### 4.2 Ingestion Manager workers

Two background processes. Start both. Without them, a source sync never runs and a knowledge product
never fans out.

```bash
cd rag-ingestion-manager/backend
uv run python -m apps.worker.main
```

```bash
cd rag-ingestion-manager/backend
uv run python -m apps.pathway_worker.main
```

They read the same `backend/.env` and use Redis on 6379.

### 4.3 Ingestion Manager frontend

```bash
cd rag-ingestion-manager/frontend
npm install
node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5173
```

Open <http://127.0.0.1:5173>. Use `127.0.0.1`, not `localhost`, for the reason in section 8.

On Windows `npx vite` can fail to spawn. Calling the entry script through `node`, as above, avoids that.
`npm run dev` also works on Linux and macOS.

### 4.4 Retrieval & Chat Manager backend

```bash
cd rag-retrieval-chat-manager/backend
uv sync --all-packages --python 3.12
```

Again, `--all-packages` is required. The project is a workspace of eight packages: `rag-api`,
`rag-core`, `vector-core`, `retrieval-core`, `generation-core`, `reranker-core`, `eval-core`, and the
`shared`, `database` and `shared-contracts` libraries.

`--python 3.12` is required too. Without it `uv` picks the newest interpreter on the machine, and on
3.14 the sync fails: `scikit-network`, which `ragas` needs, publishes wheels only up to 3.13 and then
falls back to a source build that needs the Microsoft C++ build tools. The lockfile pins `ragas` 0.4.3,
and that version needs `ragas.metrics.collections`, which does not exist in the 0.3 line.

Its `backend/.env` holds **Docker service hostnames** such as `postgres`, `redis` and `qdrant`. Those do
not resolve from the host, so the host run needs the `backend/.env.local` described at the top of this
section. That file already lists every override, so **no variable is exported and no prefix is typed**:

```bash
cd rag-retrieval-chat-manager/backend
uv run rag-db-migrate
uv run uvicorn rag_api.main:app --host 0.0.0.0 --port 8001 --reload
```

If you prefer process environment anyway, it still wins over both files. `scripts/dev.sh retrieval-api`
does the same thing in one word.

The keys that must differ between the two modes:

| Variable | Containers | Host |
|---|---|---|
| `DATABASE_URL` | `...@postgres:5432/rag` | `...@localhost:5432/rag` |
| `REDIS_URL` | `redis://redis:6379/0` | `redis://localhost:6379/0` |
| `QDRANT_URL` / `QDRANT_KP_URL` | `http://qdrant:6333` | `http://localhost:6333` |
| `OPENSEARCH_URL` | `http://host.docker.internal:9200` | `http://localhost:9200` |
| `INGESTION_SERVICE_URL` | `http://host.docker.internal:8007` | `http://localhost:8007` |
| `GUARDRAILS_URL` | `http://host.docker.internal:18000` | `http://localhost:18000` |
| `LITELLM_BASE_URL` | `http://host.docker.internal:4000` | `http://localhost:4000` |
| `OTEL_TRACING_ENABLED` | `true` | `true` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://otel:4318` | `http://localhost:4318` |

`OTEL_TRACING_ENABLED` and its target have to agree with where the API runs. On the host the target is
`http://localhost:4318`; the `http://otel:4318` in `.env` is the compose service name and does not
resolve from the host. **Keep tracing on for a real run.** A `false` here switches trace export off for
the whole app, so neither Arize AX, Langfuse nor the redacted Grafana trace copy sees a span, and the
trace mode makes no difference: a `test` turn and a `prod` turn are equally silent. Nothing logs an
error either, because the tracer never starts. Metrics and logs have their own switches
(`OTEL_METRICS_ENABLED`, `OTEL_LOGS_ENABLED`, both true by default) and also fail silently when off.

The variables, and why each one matters:

| Variable | What it points at | Consequence if wrong |
|---|---|---|
| `DATABASE_URL` | The `rag` database, through `psycopg` | Chat sessions, guardrails and prompt templates fail |
| `REDIS_URL` | Redis on 6379 | Metrics jobs never queue |
| `QDRANT_URL` | The shared Qdrant on 6333 | Both the `scrape_embeddings` path and the `kp_*` reader fail |
| `QDRANT_KP_URL` | The same Qdrant on 6333 | **Every assistant returns no chunks** |
| `OPENSEARCH_URL` | OpenSearch on 9200 | The `lexical` strategy and `hybrid` fail |
| `INGESTION_SERVICE_URL` | The ingestion API on 8007 | Assistant resolution returns 503 |
| `INGESTION_CACHE_TTL_S` | Metadata cache TTL in seconds (default `5`; `0` disables) | Higher TTL reduces ingestion reads but delays schema/pipeline updates; cache is cleared on KP writes and expires |
| `INGESTION_HTTP_TIMEOUT_S` | Pooled ingestion HTTP timeout (default `15`; by-slug resolution uses 10 s) | Too low returns 503/ingestion errors; assistant resolution and dataset profile lookups fail |
| `GUARDRAILS_URL` | The guardrails service on 18000 | Guardrails fail closed and block every governed turn |
| `LITELLM_BASE_URL` | The LiteLLM proxy on 4000 | No answer, no embedding |
| `EMBEDDING_MODEL` | A model the proxy serves | Vector search returns nothing, or the fanout fails |
| `OTEL_TRACING_ENABLED` | `true` on a host run, with `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318` | `false` turns tracing off silently: no span reaches Arize AX, Langfuse or the redacted Grafana copy, for a `test` turn and a `prod` turn alike, and nothing is logged |
| `RERANKER_MODEL` | `nvidia-nemotron-3.5-rerank-8b` | A retired alias such as `nvidia-rerank` fails chat rerank; offline evaluation replaces it from `/v1/model/info` and stores `rerank_model_replaced` |
| `RAGAS_JUDGE_MODEL` | `og-muse-ember-1.1` | Judge calls fail or skip (`judge_timeout`/`judge_error`, counted in `eval.judge.failures` and the run aggregate) |
| `RAGAS_CONTEXT_ENTITY_RECALL_ENABLED` | `false` | `true` adds the slow LLM `context_entity_recall`, which can exhaust a reasoning judge's budget; the judge-free `nonllm_context_*` pair does not need a judge |
| `EVAL_ROW_CONCURRENCY` | `4` | Each row uses its own judge client; lower it to 1–2 when concurrent judge calls overload the proxy |
| `OTEL_METRICS_ENABLED`, `OTEL_LOGS_ENABLED` | `true`, `true` | Each `false` silently stops its OTLP signal; `traces` still export but Grafana's metrics/logs panels go empty |

`QDRANT_KP_URL` must name the same server as `QDRANT_URL`. One Qdrant holds the `kp_*` collections
**and** `scrape_embeddings`. Set it explicitly anyway: the reader resolves
`settings.qdrant_kp_url or settings.qdrant_url`, so an empty value silently falls back and hides a
typo instead of failing.

Run the migration first, then the API:

```bash
cd rag-retrieval-chat-manager/backend
DATABASE_URL="postgresql+psycopg://crawler:crawler@localhost:5432/rag" uv run rag-db-migrate
```

Check with the same environment: `curl -s http://localhost:8001/prompt-templates`.

### 4.5 Retrieval evaluation worker

One RQ worker. It computes RAGAS metrics for a chat turn, which is why a chat response reports
`metrics_status: "pending"` first.

```bash
cd rag-retrieval-chat-manager/backend
uv run python -m eval_worker.main
```

`python -m eval_worker.main` initializes tracing, metrics and logs, then selects
`SimpleWorker` on Windows. The default worker calls `os.fork()`, which Windows does not
have, and the process dies with `AttributeError: module 'os' has no attribute 'fork'` the
moment a job arrives. On Linux and macOS either worker class works.

The worker handles four job families — per-turn chat metrics, offline evaluation runs, guard
evaluation runs and synthetic generation. Keep exactly one `eval` worker, drain its stdout to a
file/supervisor (`> worker.log 2>&1` or a supervised launcher), set `EVAL_ROW_CONCURRENCY=1`
unless the proxy is verified for concurrent judge prompts, and restart it after any change to
`eval_core` (RQ workers import modules once at startup). A stalled stdout pipe has been observed
blocking a run after the last row log line.

### 4.6 Retrieval & Chat Manager frontend

```bash
cd rag-retrieval-chat-manager/frontend
npm install
node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5174
```

Open <http://127.0.0.1:5174>. Use `127.0.0.1`, not `localhost`, for the reason in section 8.

The Vite config sets no dev proxy, so the browser calls `8001` and `8007` directly. `src/api.ts` supplies
those defaults, and no frontend `.env` is needed. To point the UI at other hosts, set `VITE_API_URL`
and `VITE_RAG_API_URL`. `VITE_SCRAPER_URL` belongs to the ingestion frontend, not this one.

### 4.7 The web scraper

The scraper is a separate application, `web-scrapper-workspace`, with its own FastAPI service and its
own RQ worker. Both run on the host now, so its code hot-reloads like the rest. It shares the ingestion
project's Postgres (database `crawler`), Redis and Qdrant, and it needs no container of its own.

One-time setup:

```bash
cd web-scrapper-workspace
uv sync --all-packages
uv run playwright install chromium      # 112 MB, once per machine
```

Then one terminal each:

```bash
sh scripts/dev.sh scraper-api           # :8000, with --reload
sh scripts/dev.sh scraper-worker
```

`scraper-api` runs `crawler-db-migrate` first, so the `crawler` tables are always at the head. Stop the
container form before you start the host one, or port 8000 is taken:

```bash
cd rag-ingestion-manager
docker compose stop scraper-api scraper-worker
```

Three details are worth knowing:

- **Both processes must share one working directory.** `SCRAPE_DATA_DIR` and `CRAWL_DATA_DIR` are
  relative, the worker writes the page files and the API reads them back for the ingestion job. The
  commands above both run from `web-scrapper-workspace`, which keeps them together. The files land in
  `web-scrapper-workspace/data/`.
- **The scraper worker uses `rq.worker.SimpleWorker`.** The default RQ worker calls `os.fork()`, which
  Windows does not have, so the process would die the moment a job arrives. `dev.sh` passes the flag
  for the scraper worker; the retrieval eval worker is started through `python -m eval_worker.main`,
  which selects `SimpleWorker` itself and initializes its telemetry.
- **A crawl cache from the container runs is stale.** `crawl_jobs` stores absolute paths into the
  container volume, so a host scrape that reuses one of those crawls fails with a `404` on the links
  file. The rows are a cache, not data. Clear them once after the switch:

```bash
docker exec rag-ingestion-manager-postgres-1 psql -U crawler -d crawler \
  -c "truncate crawl_jobs, crawl_results, scrape_jobs"
```

The container form stays available for a deployment without a host checkout. See section 5b.

---

## 5. Start order, and the short version

Start in this order. Each step depends on the one before it.

1. LiteLLM on 4000 and the LiteLLM database on 5433.
2. The repository infrastructure: PostgreSQL, Redis, **Qdrant on 6333**, MinIO, OpenSearch, the OTel
   collector.
3. The guardrails service from source (`sh scripts/dev.sh guardrails-service`), and the web scraper on the host.
4. The databases and roles, then the migrations for both backends.
5. The ingestion API, then its two workers, then its frontend.
6. The retrieval API, then its evaluation worker, then its frontend.

The whole sequence, for a machine that already has the images and the dependencies installed:

```bash
# 1. External containers, from their own directories.
cd <external-services-dir> && docker compose up -d    # litellm:4000, postgres:5433

# 2. Repository infrastructure.
cd rag-ingestion-manager && docker compose up -d postgres redis qdrant minio opensearch otel-collector
cd .. && sh scripts/dev.sh guardrails-service

# 3. The web scraper, on the host.
cd web-scrapper-workspace && uv sync --all-packages && uv run playwright install chromium   # once
cd web-scrapper-workspace && uv run crawler-db-migrate
cd web-scrapper-workspace && uv run uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
cd web-scrapper-workspace && uv run rq worker crawl scrape scrape-page --url redis://localhost:6379/0 --worker-class rq.worker.SimpleWorker

# 4. Ingestion backend.
cd rag-ingestion-manager/backend && uv run ingestion-db-migrate
cd rag-ingestion-manager/backend && uv run uvicorn apps.api.main:app --host 0.0.0.0 --port 8007
cd rag-ingestion-manager/backend && uv run python -m apps.worker.main
cd rag-ingestion-manager/backend && uv run python -m apps.pathway_worker.main
cd rag-ingestion-manager/frontend && node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5173

# 5. Retrieval backend. Prefix each command with the environment block from section 4.4.
export DATABASE_URL="postgresql+psycopg://crawler:crawler@localhost:5432/rag"
export REDIS_URL="redis://localhost:6379/0"
export QDRANT_URL="http://localhost:6333"
export QDRANT_KP_URL="http://localhost:6333"
export OPENSEARCH_URL="http://localhost:9200"
export INGESTION_SERVICE_URL="http://localhost:8007"
export GUARDRAILS_URL="http://localhost:18000"
export LITELLM_BASE_URL="http://localhost:4000"
export EMBEDDING_MODEL="nvidia-embed-nemo3.5-1B-multimodal"
export OTEL_TRACING_ENABLED=true
export OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
export OTEL_METRICS_ENABLED=true
export OTEL_LOGS_ENABLED=true
export RERANKER_MODEL="nvidia-nemotron-3.5-rerank-8b"
export RAGAS_JUDGE_MODEL="og-muse-ember-1.1"
export RAGAS_CONTEXT_ENTITY_RECALL_ENABLED=false
export EVAL_ROW_CONCURRENCY=4

cd rag-retrieval-chat-manager/backend && uv sync --all-packages --python 3.12
cd rag-retrieval-chat-manager/backend && uv run rag-db-migrate
cd rag-retrieval-chat-manager/backend && uv run uvicorn rag_api.main:app --host 0.0.0.0 --port 8001
cd rag-retrieval-chat-manager/backend && uv run python -m eval_worker.main
cd rag-retrieval-chat-manager/frontend && node node_modules/vite/bin/vite.js --host 0.0.0.0 --port 5174
```

---

## 5b. Run each project as one container stack

Sections 4 and 5 start the host processes by hand (nine `scripts/dev.sh` commands plus the optional
ingestion pathway poller). The container path is shorter and is the one to prefer
for a machine with no checkout: **one command per project**, with no shell profile, no `uv`, no Node and
no Chromium on the host.

The scraper is the one exception. It sits behind the `scraper` profile, because its normal home is the
host-run pair in section 4.7. A container-only deployment starts it with:

```bash
cd rag-ingestion-manager && docker compose --profile scraper up -d scraper-api scraper-worker
```

### The two commands

This is the whole thing on a machine that ran the platform before. Run the ingestion project first,
then the retrieval project. Both read their own `.env` file, so there is nothing to export.

```bash
cd rag-ingestion-manager && docker compose up -d
```

```bash
cd rag-retrieval-chat-manager/backend && docker compose up -d
```

Then open <http://127.0.0.1:5173> for ingestion and <http://127.0.0.1:5174> for retrieval.

Each project builds what is missing, runs its own migration first and waits for that migration to
finish before it starts the API. `depends_on` uses `service_completed_successfully` for `migrate` in
both files, so the API never races the schema.

Order matters, and only in one direction: the retrieval project reads the ingestion project's Postgres,
Redis and Qdrant, and it resolves a pipeline by slug through the ingestion API. Started alone it answers
503 on every assistant route.

### What "running" looks like

```bash
cd rag-ingestion-manager && docker compose ps -a
cd rag-retrieval-chat-manager/backend && docker compose ps -a
```

Every service reads `Up` except the one-shot jobs: `migrate` on the ingestion side, plus `scraper-migrate`
when the `scraper` profile is on, and `migrate` on the retrieval side. **`Exited (0)` is success.** Any
other exit code on a `migrate` service stops that stack, because the API waits for it.

A service that reads `Exited (255)` was stopped from outside, not by its own command. Start it again with
`docker compose up -d <service>`.

### Rebuild only what changed

Compose reuses the built image when the source has not changed, so a plain `up -d` is correct after an
edit to an `.env` file. After an edit to **backend source**, rebuild that one service:

```bash
cd rag-retrieval-chat-manager/backend
docker compose up -d --build rag-api
```

The frontends bake their source into the image, so a change to either `frontend/src` needs
`--build web` for that project. A running container does not see a host edit.

### A new migration needs a rebuild, not just a restart

The migration files live **inside the backend image**. They are not mounted from the host. So a
migration written after the last build is invisible to the container, and the stack fails like this:

```
Database migrations failed after 30 attempts:
Can't locate revision identified by '014_missing_model_columns'
```

That message means one thing: the database records a revision the image does not contain. It happens
when you run a migration **from the host** (`uv run ingestion-db-migrate`) and then start the container
stack, because the host run advanced the version and the stale image cannot find it.

**Compose builds one image per service, not one per Dockerfile.** `api`, `migrate`, `worker` and
`pathway-worker` all build from `rag-ingestion-manager/backend/Dockerfile`, and they become four
separate images: `rag-ingestion-manager-api`, `rag-ingestion-manager-migrate` and so on. Building
`api` alone therefore leaves `migrate` stale, and the failure above persists. Build every service that
shares the file:

```bash
cd rag-ingestion-manager && docker compose build migrate api worker pathway-worker && docker compose up -d
cd rag-retrieval-chat-manager/backend && docker compose build migrate rag-api eval-worker && docker compose up -d
```

A plain `docker compose build` with no service name also works and is the safer habit.

**The retrieval project has hit this twice, and the second time it did not crash.** On 2026-09-29 the
offline evaluation scored only one of the three triad metrics. The `rag-api` image had been built after
the triad landed and the `eval-worker` image the day before, so the API displayed a `triad` block while
the worker computed the old metrics. Nothing failed. The report simply carried two nulls and, until the
guard below was added, called the run **healthy**.

**Stale code is worse than broken code, because a partial result looks like a real one.** After any
change to a backend library, build **every** service that shares the Dockerfile, and check the image age
before trusting a run:

```bash
docker image inspect backend-eval-worker:latest --format '{{.Created}}'
docker image inspect backend-rag-api:latest   --format '{{.Created}}'
git log -1 --format=%ad --date=iso            # the images must be newer than the code
```

If a report shows `null` for one triad score, the triad is incomplete. The API now labels that row
`Not scored` and names the metric that did not score, rather than reporting `Sound`.

Keep the two run paths apart. Either do the migration from the host **or** let the container do it —
not both. The container path needs no host command at all: `docker compose up -d` runs `migrate`
itself and waits for it.

### One-time setup, per machine

Do this once. Nothing here repeats on a normal start.

```bash
# 1. The network both projects join. It is declared `external: true` in both compose
#    files, so compose will not create it. Two compose projects cannot share a network
#    they own: compose rejects a network that carries another project's label.
docker network create rag-shared

# 2. The three external containers, from their own directories (section 3.1).
#    qdrant:6333, litellm:4000, litellm_db:5433.
```

### Run the ingestion project

```bash
cd rag-ingestion-manager
docker compose up -d
```

That starts 12 services: `migrate`, `api`, `worker`, `pathway-worker`, `web`, the shared data tier
(`postgres`, `redis`, `qdrant`, `minio`, `opensearch`, `otel-collector`) and the guardrails container.
`migrate` runs to completion and exits `0`; that is success, not a failure.

The web scraper is not among them. It runs on the host (section 4.7). Add `--profile scraper` for a
deployment with no host checkout:

```bash
cd rag-ingestion-manager
docker compose --profile scraper up -d scraper-api scraper-worker
```

| Service | Port |
|---|---|
| `api` | 8007 |
| `web` | 5173 |
| `postgres` · `redis` · `qdrant` · `minio` · `opensearch` | 5432 · 6379 · 6333 · 9000 · 9200 |
| `scraper-api`, with `--profile scraper` | 8000 |

Check it:

```bash
docker compose ps
docker compose logs migrate          # expect "Exited (0)"
```

### Run the retrieval project

Start it **after** the ingestion project. It reads that project's Postgres, Redis, Qdrant and
OpenSearch, and it resolves a pipeline by slug through that project's API.

```bash
cd rag-retrieval-chat-manager/backend
docker compose up -d
```

That starts four services: `migrate`, `rag-api`, `eval-worker`, `web`.

| Service | Port |
|---|---|
| `rag-api` | 8001 |
| `web` | 5174 |

`rag-api` can take a minute to answer its first request, because it imports the evaluation and
generation stacks on boot. A `connection closed` error in the first 60 seconds is that, not a fault.

Check it:

```bash
docker compose ps
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8001/chat/stats?limit=1
```

### Why the two compose files are not the same size

The ingestion compose declares **18 services**: 12 start by default, 3 sit behind the `extras` profile
(`neo4j`, `nifi`, `opensearch-dashboards`) and 3 behind the `scraper` profile (`scraper-api`,
`scraper-worker`, `scraper-migrate`). The retrieval compose declares **4**. That is not an oversight and
not a half-finished migration. The two files answer different questions.

The ingestion project is **the producer and the owner of the data tier**. Its compose bundles four
separate responsibilities into one file:

| What | Services | Why it is here |
|---|---|---|
| The ingestion application | `api`, `worker`, `pathway-worker`, `web`, `migrate` | It is the project's own code |
| The shared data tier | `postgres`, `redis`, `qdrant`, `minio`, `opensearch`, `otel-collector` | The data is **born** here: MinIO holds the bytes, Qdrant the dense vectors, OpenSearch the BM25 index, Postgres the metadata, Redis the job queues and session memory |
| The web scraper, a separate application | `scraper-api`, `scraper-worker`, `scraper-migrate` (profile `scraper`) | It fetches pages **into** the ingestion pipeline, so it sits on the producer side. Its own image, its own `crawler-db-migrate`. It normally runs on the host instead, from `web-scrapper-workspace`, so its code hot-reloads like the four other apps |
| The guardrails service, a second separate application | `guardrails-service` | Built from `../guardrails-service`, a different folder. It runs the NeMo Guardrails engine and the Guardrails AI validators as rails. Both projects call it over HTTP on 18000 |

The retrieval project is **a pure consumer**. Its compose declares only its own four services and owns
no infrastructure at all. Its header says so: *"This project has no data tier of its own. It reads the
stores the ingestion project writes."* It resolves `postgres`, `redis` and `qdrant` by name over the
`rag-shared` network, and reaches everything else through `host.docker.internal`.

**One owner for the data tier is required, not preferred.** There is one Postgres, one Redis and one
Qdrant on 6333. If both composes declared them, two servers would race for port 5432 and the data would
split into two copies that silently disagree. Exactly one project must own them, and the ingestion
project is the one that writes to them.

The port counts show the same asymmetry:

| | Ingestion | Retrieval |
|---|---|---|
| Published host ports | **13** — 8007, 5173, 5432, 6379, 6333, 9000, 9001, 9200, 9600, 4317, 4318, 8000, 18000 | **2** — 8001, 5174 |
| Docker images built | 4 Dockerfiles (`backend`, `frontend`, `../guardrails-service`, `../web-scrapper-workspace`) plus 1 pulled as a build base (`tharun0511/web-scrapper-wokspace`). The scraper image is only built with `--profile scraper` | 2 Dockerfiles (`backend`, `frontend`), nothing pulled |
| Exit-on-complete jobs | `migrate`, `scraper-migrate` | `migrate` |

One line each: the ingestion project is the kitchen and the building's utility room. The retrieval
project is a dining room that plugs into the utilities.

The whole topology, as declared:

```mermaid
graph TB
  subgraph SHARED["rag-shared network"]
    subgraph ING["project: rag-ingestion-manager"]
      IAPI["api :8007"]
      IWK["worker"]
      IPW["pathway-worker"]
      IWEB["web :5173"]
      IMIG["migrate (exits 0)"]
      SAPI["scraper-api :8000 (profile scraper; normally a host process)"]
      SWK["scraper-worker (same)"]
      SMIG["scraper-migrate (exits 0)"]
      GRD["guardrails-service :18000"]
      subgraph TIER["data tier — owned here"]
        PG["postgres :5432"]
        RD["redis :6379"]
        QD["qdrant :6333"]
        MN["minio :9000"]
        OS["opensearch :9200"]
        OT["otel-collector :4318"]
      end
    end
    subgraph RET["project: backend"]
      RMIG["migrate (exits 0)"]
      RAPI["rag-api :8001"]
      EWK["eval-worker"]
      RWEB["web :5174"]
    end
  end
  subgraph OUT["outside both projects, on the host"]
    LL["litellm :4000"]
    LDB["litellm_db :5433"]
  end
  RAPI -->|"reads by name"| PG
  RAPI -->|"reads by name"| RD
  RAPI -->|"reads by name"| QD
  RAPI -->|"HTTP, pipeline by slug"| IAPI
  RAPI -->|"host.docker.internal"| LL
  RAPI -->|"host.docker.internal"| GRD
  IAPI --> PG
  IWK --> PG
  IWK --> QD
  IWK --> OS
  IWK --> MN
  IWK --> RD
```

**One Qdrant serves both projects.** `QD['qdrant :6333']` in the data tier holds the scraper's
`scrape_embeddings` collection and every `kp_*` knowledge product collection. Both projects reach it by
the container name `qdrant` over `rag-shared`:

| Variable | Value | Holds | Who sets it |
|---|---|---|---|
| `QDRANT_URL` | `http://qdrant:6333` | The scraper's store: `scrape_embeddings` | Scraper, and the legacy ingestion pipeline path |
| `QDRANT_KP_URL` | `http://qdrant:6333` | **Every `kp_*` collection** the assistants read | Ingestion fanout **and** retrieval |

**Both projects set `QDRANT_KP_URL`, and both name the same server.** The ingestion fanout writes
`kp_*` through it and the retrieval reads through it.

`settings.qdrant_kp_url or settings.qdrant_url` is the resolution on both sides, so **an empty
`QDRANT_KP_URL` silently falls back to `QDRANT_URL`**. On one server that fallback is harmless, which is
exactly why the variable is still set explicitly in both `.env` files: a fallback that always succeeds
would hide a typo rather than fail.

The ingestion writes through this variable in four places: `_write_qdrant` and `_purge_qdrant` in
`universal_fanout.py`, and the destination connection test and store inspector in
`apps/api/routes/knowledge_products.py`. The legacy `indexer.py`, `sync_runner.py` and `vector/search.py`
keep `qdrant_url`, because they write the scraper's `scrape_embeddings` collection.

### Verify the cross-project contract

The retrieval service proxies the ingestion service's knowledge-product API, and FastAPI filters that
response through `shared_contracts.knowledge.KnowledgeProductRead`. **Any field the model does not
declare is dropped before the frontend sees it, with no warning.** This has already happened once: the
model declared 19 of the 29 fields the ingestion serializer writes, so the Knowledge Store page showed
`Linked RAG Pipelines (0)` for every product.

```bash
cd rag-retrieval-chat-manager/backend
uv run python scripts/e2e_kp_contract.py
```

It compares the direct ingestion payload with the proxied one **recursively**, at every nesting level,
and names every lost field. It asserts nothing by hand, so a field added to either side later is caught
here instead of in the browser. Run it after any change to the knowledge-product serializer.

### Verify both projects

```bash
# Ingestion API, serving the knowledge products and pipelines
curl -s http://localhost:8007/api/knowledge-products | head -c 300
curl -s http://localhost:8007/api/pipelines | head -c 300

# Ingestion and retrieval frontends
curl -s -o /dev/null -w 'ingestion web %{http_code}\n' http://localhost:5173/
curl -s -o /dev/null -w 'retrieval web %{http_code}\n' http://localhost:5174/

# Retrieval API resolving a pipeline through the ingestion API.
# This single call proves the cross-project path: the slug, the `rag` database,
# and the memory gate all have to work for it to answer.
curl -s http://localhost:8001/api/assistants/<slug>
```

### Grafana dashboards and alerts (optional)

The collector exports OTLP to Arize AX, Langfuse and Grafana Cloud from its own `.env`; the apps
only target the local collector. Phoenix Cloud is retired. Provision the versioned Grafana assets
separately:

```bash
export GRAFANA_URL=https://<stack>.grafana.net
export GRAFANA_API_TOKEN=<service-account token>   # dashboards/folders/alert.rules write + datasources read
python otel/grafana/apply.py --dry-run
python otel/grafana/apply.py --only dashboards
python otel/grafana/apply.py --only alerts
```

`apply.py` creates folder `RAG Platform` with four dashboards: `rag-platform-overview`,
`rag-genai-llm`, `rag-offline-evaluation` and `rag-traces`, plus rule group `rag-platform` with
seven alert rules. Metric panels use per-series clamped delta queries so the first exported sample
counts (per-second panels use a 1-minute delta / 60); alert rules use fixed-window deltas and keep
`noDataState: OK`. Datasource UIDs are discovered from `/api/datasources` (Prometheus/Mimir and
Tempo required for Traces; Loki optional; override with `GRAFANA_PROM_DS_UID`,
`GRAFANA_LOKI_DS_UID`, `GRAFANA_TEMPO_DS_UID`). A `glc_…` grafana.com
Cloud API key is rejected by the stack API; use a Grafana service-account token. A missing or wrong
`GRAFANA_OTLP_ENDPOINT`/`GRAFANA_AUTH_HEADER` in `otel/.env` stops exports to Grafana but does not
affect app requests. The offline-evaluation dashboard shows runtime metrics only; per-dataset
coverage lives on the Offline Evaluation page. See `otel/grafana/README.md` for optional alert
webhook routing and datasource details.

### Stop them

```bash
cd rag-retrieval-chat-manager/backend && docker compose down
cd rag-ingestion-manager && docker compose down
```

`down` removes the containers and keeps the named volumes, so your data survives. Add `-v` only when
you intend to erase it.

### The optional services

Three services in the ingestion compose sit behind the **`extras`** profile, because nothing needs them
today: `neo4j` (no destination uses it), `opensearch-dashboards` (a UI; the product reads the index
directly) and `nifi` (the connector sync reaches Google Drive itself). Start them with:

```bash
cd rag-ingestion-manager
docker compose --profile extras up -d
```

### How the two projects share a data tier

They join one Docker network named **`rag-shared`**, which is why the retrieval compose can name
`postgres`, `redis` and `qdrant` directly. The network is `external: true` in both compose files, so it
must exist first (see the one-time setup) and neither project claims ownership of it.

The retrieval project has one hard dependency on the ingestion project at runtime: it resolves a
pipeline by slug through the ingestion API. With that API down, the assistant routes return an error.

Anything outside both projects is reached through `host.docker.internal`: the LiteLLM proxy on 4000,
the guardrails service, and the ingestion API. Both composes
set `extra_hosts: host.docker.internal:host-gateway` for that.

### Frontend variables, and why they are not interchangeable

Both frontends read `VITE_*` from the **process environment** when the Vite dev server starts, so the
compose `environment:` block is the right place for them, not a build argument. The retrieval frontend
reads two variables and they point at different projects:

| Variable | Points at | Used for |
|---|---|---|
| `VITE_API_URL` | the **ingestion** API, `http://localhost:8007` | Sources, knowledge products, pipelines |
| `VITE_RAG_API_URL` | the **retrieval** API, `http://localhost:8001` | Chat, assistants, guardrails, evaluation |

Setting `VITE_API_URL` to 8001 looks plausible and is wrong: every ingestion-backed call then 404s, and
the whole frontend fills with console errors while still rendering. `src/api.ts` already falls back to
the correct values, so the safest thing is to set both explicitly.
The compose `environment:` block sets the values to `localhost`, which is correct inside a container;
`src/api.ts` defaults to `127.0.0.1`. Both reach the same APIs. Use `127.0.0.1` in a host browser to
avoid the IPv6 delay in section 8.

### The two Dockerfiles must mirror the repository layout

This is the least obvious requirement, and breaking it fails the build with a confusing message.

`libs/*/pyproject.toml` in the retrieval backend declare their path dependencies as
`../../../../shared-libs` and `../../../../shared-contracts` — four levels up from `libs/shared`. Four
levels only land somewhere real if the application sits at the same depth inside the image that it does
in the repo. So the retrieval image keeps `/app/rag-retrieval-chat-manager/backend/...` and puts the
shared packages at `/app/shared-libs` and `/app/shared-contracts`.

Flattening it to `/app` makes uv refuse:

```
cannot normalize a relative path beyond the base directory:
/app/libs/shared/../../../../shared-libs/platform-common
```

The compose `command:` entries are therefore **relative** (`sh scripts/run-migrate.sh`), because the
workdir is the application directory in both layouts.

The ingestion Dockerfile uses pip rather than uv, and pip does not read `[tool.uv.sources]` at all —
that is a uv-only extension. So it installs `platform-common` and `shared-contracts` from source
**before** the editable install, which then finds both requirements already satisfied.

### The repository root needs a `.dockerignore`

Both backend builds use the repository root as their context (`context: ..` and `context: ../..`).
Docker sends the **whole context to the daemon before it runs a single `COPY`**, and this repository is
**1.6 GB** — three `node_modules` trees, several virtualenvs, the whole `.git` history and 168 MB of
`otel` data. Without an ignore file every build transfers all of it, the build appears to hang, and the
image never appears.

```
1.6G   .                        <- the context, before .dockerignore
 712M  rag-retrieval-chat-manager
 616M  rag-ingestion-manager
 168M  otel
```

The root `.dockerignore` cuts that to the source the two Dockerfiles actually copy. If a build seems to
hang with no output, check that the file is still present. It excludes `node_modules`, `.venv`, `.git`,
`__pycache__`, `dist`, caches and `vijay-docs` — and nothing else. It deliberately does **not** exclude
either backend or anything named `build` or `env`, because one context serves both images and a source
directory with either name would silently vanish from the build.

### Check the runtime dependencies from inside the container

Settings can look right in the compose file and still be wrong inside the container, because
`host.docker.internal` resolves differently from the host and a service name is only valid on the shared
network. This probe reads every URL from the **resolved settings** and connects for real:

```bash
cd rag-retrieval-chat-manager/backend
docker cp scripts/check_deps.py backend-rag-api-1:/tmp/check_deps.py
docker exec backend-rag-api-1 python /tmp/check_deps.py
```

Expect 8 checks and 0 failures: the ingestion API, the LiteLLM proxy, the guardrails service, OpenSearch
over HTTP, and a TCP connect to Postgres, Redis, the shared Qdrant and the OTel
collector. A `401` from LiteLLM is a pass — it proves the proxy is reachable and only wants a key.

### Which env file is authoritative

More than one file exists and they disagree. Know which one your compose reads.

| File | Used by | Values |
|---|---|---|
| `rag-ingestion-manager/.env` | The ingestion compose's app services | **Postgres**, container hostnames |
| `rag-ingestion-manager/backend/.env` | The host run in section 4.1 | **Postgres on localhost**, same database |
| `rag-retrieval-chat-manager/backend/.env` | The retrieval compose | The `rag` database, container hostnames, `host.docker.internal` for the rest |

Two things to know:

- **`rag-ingestion-manager/.env.rag` is dead.** The retrieval services that used it moved to the
  retrieval project's own compose, which reads `rag-retrieval-chat-manager/backend/.env`. Delete
  `.env.rag` when convenient.
- **The retrieval app's tables live in the `rag` database, not `ingestion`.** `DATABASE_URL` must be
  `postgresql+psycopg://crawler:crawler@postgres:5432/rag`. Pointing it at `ingestion` makes
  `rag-db-migrate` create a second copy of the schema inside the ingestion database, silently split
  from the host run's data.
- **The host run and the containers read the same database.** Both `.env` files used to differ here,
  and the host one named SQLite. They agree now, so a host run and a container run cannot disagree
  about which pipelines exist.

### The database question: Postgres only

**There is one database.** The host run and the containers both read
`postgresql://ingestion:ingestion@postgres:5432/ingestion`, so there is nothing to copy any more.
This section used to describe a one-time SQLite-to-Postgres metadata migration, because the host run
defaulted to `backend/storage/ingestion.db` while the containers used Postgres and the two held
different rows.

That split is what caused the chat failure on 2026-09-28. Postgres held the current pipeline linked to
`tcs-my-kp`; the SQLite file held an older pipeline linked to a deleted product, and the API served
the SQLite copy. Commit for that fix: the SQLite fallback in `init_db` is removed and
`backend/.env` names Postgres.

No document bytes ever lived in either database. They are in MinIO and the four stores, and every
derived store name (`kp_<slug>_<id8>`) depends only on the Knowledge Product id, so moving metadata
never forces a re-ingest.

### The model columns are now migrated

Six columns existed in the models and in **no migration**, and this was a real fault in the container
path. `Base.metadata.create_all` never adds a column to a table that already exists, and
`_ensure_sqlite_columns` in `src/shared/db/session.py` runs **only for SQLite**. So a PostgreSQL
database built from the migration chain alone lacked them, and the API failed on the first query that
selected one:

```
ProgrammingError: column sources.connector_sync_interval_seconds does not exist
```

The six are `knowledge_products.ingestion_profile_id`, `knowledge_products.pipeline_fingerprint`,
`sources.total_files`, `sources.total_size_bytes`, `sources.connector_sync_interval_seconds` and
`source_connectors.sync_interval_seconds`.

**Migration `014_missing_model_columns` closes this.** It uses `ADD COLUMN IF NOT EXISTS`, so it is
safe on a database that already has the columns. A database that `create_all` built already has all
six, and takes `014` with no change.

Verify it on any database:

```bash
docker exec rag-ingestion-manager-postgres-1 psql -U ingestion -d ingestion -tAc \
  "select column_name from information_schema.columns
   where table_name='sources' and column_name like 'total_%'"
```

Expect `total_files` and `total_size_bytes`. An empty result means the migrations did not reach `014`.

One claim that used to sit here was wrong: this gap was **not** why the platform ran on SQLite. The
SQLite fallback was a separate defect, and it is gone (section 4.1). The live database is PostgreSQL
and its version is `014_missing_model_columns`.

The other known gap stands:

- **`nifi`, `neo4j` and `opensearch-dashboards` are declared but unused.** They sit behind `extras`.

---

## 6. First run: get from nothing to a working assistant

This section is the shortest path to a chat answer. Follow it once. After that, section 7 verifies the
whole platform.

1. **Open the ingestion UI** at <http://localhost:5173>.
2. **Create a source.** Go to `Knowledge Fabric`, add a source with a MinIO bucket, and let it sync. The
   `Fabric Viewer` and `Knowledge Fabric` pages show the files as they arrive.
3. **Create a Knowledge Product.** Go to `Knowledge Hub` and press `Create Knowledge Product`. Give it a
   name. Enable the destinations you want to read later: `Dense Vector Store (Qdrant)` for vector search
   and `Sparse Vector Store (OpenSearch)` for keyword search. Enable both together if you want the
   `Hybrid` strategy. The `Self-reflective` and `Corrective` strategies read whichever one you enable,
   and use `Hybrid` when you enable both.
4. **Attach sources and wait for the fanout.** Add the source to the product. The fanout writes one row
   per chunk to every enabled destination. The Knowledge Hub page shows a live timeline and, per
   destination, the store inspector. Confirm the record count is larger than zero in each store you
   enabled.
5. **Optional: an ingestion profile.** `Ingestion Profiles` sets the chunking and the modality once, then
   a product applies it. Apply a profile, then let the product re-sync. A change to the chunk strategy
   requires `Apply Profile`; chunking is part of the pipeline fingerprint.
6. **Open the retrieval UI** at <http://localhost:5174>.
7. **Create a prompt template.** Go to `Prompts`, press `Create prompt template`, and write the system
   message, for example:
   `You are an assistant for insurance questions. Answer only from the passages and cite the passage number.`
8. **Optional: a guardrails config.** Go to `Guard Config`, create a config, and pick `Ban List` with at
   least one keyword, or `PII Detection` with at least one entity. A guard list with no item is rejected.
9. **Create the assistant.** Go to `Pipelines`, choose the Knowledge Product, choose a `RAG Strategy`
   from the ones its destinations allow, choose the prompt template, choose the guardrails config, and
   choose a `Chat Model`.
10. **Copy the endpoint.** The `Assistant ready` panel shows the OpenAI base URL and the native chat URL.
    Press the copy button.
11. **Test it.** Paste this into a terminal, replacing the slug:

```bash
curl -s -X POST http://localhost:8001/api/assistants/<slug>/chat \
  -H 'Content-Type: application/json' \
  -d '{"query": "What award did Rohan receive at Amazon?"}' | python -m json.tool
```

Or use the OpenAI shape:

```bash
curl -s -X POST http://localhost:8001/v1/assistants/<slug>/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model": "assistant", "messages": [{"role": "user", "content": "What award did Rohan receive at Amazon?"}]}' \
  | python -m json.tool
```

12. **Or test it in the Chat page.** Open `Chat`, select the pipeline, and ask the same question. The
    answer streams, and the source list below it is not empty.

If step 11 returns an answer but the source list is empty, the reader is looking at the wrong Qdrant.
Read section 8.

---

## 7. Verification

Run these after the platform is up. Each one proves a layer.

| Layer | Command | Expected |
|---|---|---|
| Infrastructure | `docker ps --format "table {{.Names}}\t{{.Status}}"` | All containers `Up` |
| Qdrant | `curl -s -H 'api-key: qdrant' http://localhost:6333/collections` | Every `kp_*` collection, plus `scrape_embeddings` once the scraper has run. Without the header the answer is `401` |
| OpenSearch | `curl -s "http://localhost:9200/_cat/indices?h=index"` | The `kp_*` indexes |
| Guardrails | `curl -s http://localhost:18000/health-check` | `{"status":"ok"}`. `curl -s http://localhost:18000/catalog` lists the 9 guards in its catalog: 3 Guardrails AI-family validators (`ban_list`, `detect_pii`, `toxic_language`) plus 6 NeMo rails (`self_check_input`, `jailbreak_heuristics`, `template_scope`, `pii_retrieval`, `self_check_output`, `self_check_facts`) |
| LiteLLM | `curl -s -H 'Authorization: Bearer sk-bot' http://localhost:4000/v1/model/info` | The served models with the `model_info.mode` each one reports; use this to confirm the judge/rerank aliases. The key is `OPENAI_API_KEY`, `sk-bot` by default |
| Ingestion API | `curl -s http://localhost:8007/api/pipelines` | A JSON array |
| Retrieval API | `curl -s http://localhost:8001/prompt-templates` | `{"count": N, "items": [...]}` |
| Guardrails datasets | `curl -s http://localhost:8001/api/guardrails-datasets/profiles` | A JSON array of guardrails dataset profiles (empty in a fresh database) |

Then run the two check suites.

**Ingestion suites** (from `rag-ingestion-manager/backend`):

```bash
cd rag-ingestion-manager/backend
PYTHONPATH=. uv run --extra dev python -m pytest -q tests   # 89 tests: all passed
uv run python scripts/e2e_knowledge_fanout.py       # 21 checks
uv run python scripts/e2e_knowledge_pause.py        # 14 checks
uv run python scripts/e2e_ingestion_profiles.py     # 50 checks
uv run python scripts/e2e_ingestion_modality.py     # 29 checks
uv run python scripts/e2e_chunk_strategies.py       # 19 checks
```

**Retrieval assistant suite** (from `rag-retrieval-chat-manager/backend`, with the environment block from
section 4.4 exported). It creates its own prompt template, guardrails config and pipeline, then deletes
every fixture. It sends one chat per strategy across the five strategies:

```bash
cd rag-retrieval-chat-manager/backend
uv run python scripts/e2e_assistant_pipelines.py    # one chat per strategy, five strategies
```

**Guardrails suite** (same directory). It creates a guardrails config, seeds
`golden/guardrails-dataset.json`, runs the evaluation over it, and deletes its config:

```bash
uv run pytest tests/unit/test_guardrails_runner.py -q  # guardrails runner unit tests
uv run python scripts/e2e_guardrails.py                # 34 checks
```

The guardrails service must be rebuilt and running first. It
needs about 20 seconds per run, because three of the fourteen rows call the LLM judge.

The service itself ships two plain checks, run inside the `guardrails` container:
`docker cp guardrails-service/tests/check_nemo_rails.py guardrails:/app/check_nemo_rails.py` then
`docker exec guardrails python /app/check_nemo_rails.py` for the rail engine, and the same with
`check_validate_api.py` for the `/validate` contract (`GUARDRAILS_BASE=http://127.0.0.1:18000` runs it
from the host instead).

It needs one Knowledge Product with the Qdrant, OpenSearch and PostgreSQL destinations all enabled. It
picks the product with the most enabled retrieval destinations and stops with a clear message if none has
all three.

**Frontend checks** (from either frontend directory):

```bash
npx tsc --noEmit
npx vite build
```

**Schema heads.** Ingestion: `021_structured_strategy`. Retrieval: `022_guardrails_dataset_versions`. Confirm with
`uv run alembic current` from the matching `backend` directory, or read the `alembic_version` table.

**Observability assets.** `python otel/grafana/apply.py --dry-run` validates the four dashboards and
seven alert rules offline. Applying them needs `GRAFANA_URL`, a Grafana service-account token, and
Prometheus/Mimir (+ Tempo for `rag-traces`) datasources; the collector itself uses gitignored
`otel/.env` for Arize AX, Langfuse, Grafana Cloud and rag-api feedback.

---

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| An assistant answers, but the source list is empty | The knowledge product has no `kp_*` collection, or its fanout never ran | Check the product on the ingestion `Knowledge Hub` page, then re-sync. Confirm the collection exists on 6333 |
| Chat answers `Error occurred: [Errno 101] Network is unreachable` | **The Qdrant container is not running.** Nothing listens on 6333, so the reader cannot open the collection | Start it: `cd rag-ingestion-manager && docker compose up -d qdrant`. Confirm with `docker ps --filter name=qdrant` |
| Chat answers `Error occurred: ...` on any address in `.env` | One of the four `host.docker.internal` services is down. `Errno 101` names the reach, not the service | Run the probe: `cd rag-retrieval-chat-manager/backend && docker cp scripts/check_deps.py backend-rag-api-1:/tmp/check_deps.py && docker exec backend-rag-api-1 python /tmp/check_deps.py`. It prints one line per dependency and names the one that failed |
| Every assistant request returns 503 | The retrieval API cannot reach the ingestion API | Check `INGESTION_SERVICE_URL` and that `8007` answers |
| `POST /api/assistants/{slug}/chat` returns 422 `NOT_AN_ASSISTANT` | The pipeline's strategy is a legacy one such as `naive` | Create the pipeline from the `Pipelines` page, or set `rag_strategy` to `vector`, `lexical`, `hybrid`, `self_rag` or `corrective` |
| 422 `RAG_STRATEGY_UNAVAILABLE` | The product does not have the destination the strategy needs enabled | Enable the destination in the ingestion `Knowledge Hub` page, then re-create or patch the pipeline |
| 422 `CHAT_MODEL_REQUIRED` | No `chat_model` on the pipeline | Set it in the `Pipelines` page or through `PATCH /api/pipelines/{id}` |
| The `Hybrid` option is missing from the strategy list | Only one of the Qdrant and OpenSearch destinations is enabled | Enable both on the product |
| Guardrails never block | `GUARDRAILS_URL` is wrong, or the config selects no validator that can block | Check `GUARDRAILS_URL` on 18000 and `curl -s http://localhost:18000/health-check` |
| An LLM-backed guard reports `timed out` or `Judge returned no JSON` | Those guards call LiteLLM on the host; a reasoning model can spend the whole budget before it answers | Check `LITELLM_BASE_URL`, `LLM_API_KEY`, `GUARDRAIL_LLM_MODEL=og-muse-ember-1.1`, `GUARDRAIL_LLM_MAX_TOKENS=4096` and `GUARDRAIL_LLM_TIMEOUT_S=30` in `.env.guardrails` |
| A guard is reported as `is not installed` | The service image is older than `guardrails-service/pyproject.toml` | Rebuild it with `docker compose build guardrails-service`, then `up -d` |
| `metrics_status` stays `pending` | The RQ worker is not running, or it died on `os.fork()` | Start it with `python -m eval_worker.main` (initializes telemetry and selects `SimpleWorker` on Windows); the CLI flag is only needed for the scraper worker |
| Offline run stalls after the last row log line | Worker stdout pipe is blocked / not drained | Run the worker under a supervisor with output to a file (`> worker.log 2>&1`); keep `EVAL_ROW_CONCURRENCY=1`; restart after `eval_core` changes |
| Offline run shows judge failures or missing judge metrics | Judge timed out, proxy quota exhausted, or `RAGAS_JUDGE_MODEL` is not served | Check `judge_timeout`/`judge_error` in run items, `judge_failures`/`judge_error_rate` in the aggregate and `judge_model_replaced` in config; use a served model and check LiteLLM quota; the judge-free `nonllm_*` pair still scores rows with `reference_contexts` |
| All rerank calls fail with a proxy 4xx | A pipeline or `.env` pins retired `nvidia-rerank`; chat does not auto-replace it | Use `nvidia-nemotron-3.5-rerank-8b` or disable rerank; offline run creation resolves aliases via `/v1/model/info` and stores `rerank_model_replaced` |
| Coverage card warns "no reference contexts" / non-LLM metrics skipped | Rows lack `reference_contexts` (legacy `metadata.reference_context` mirror only) | Re-import or regenerate rows; `GET /evaluate/datasets/{id}/coverage` shows counts; migration 017 backfills/splits the legacy mirror on upgrade |
| `factual_correctness` is `0` or partial while `judge_failures` is `0` | RAGAS `FactualCorrectness` checks answer claims against `ground_truth_answer` in both directions; terse references lack extra contextual claims or expanded references include details the answer omitted | Make `ground_truth_answer` a complete factual answer supported by the source, not a short fact fragment; rerun and read per-item claims rather than treating it as a judge error |
| Strategy checks show `no expected SQL/route/... on row` or legacy `not recorded in this run` | Rows lack optional strategy metadata (`expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`, `expected_columns`), or the run predates explicit skip recording | Add the golden labels in the Dataset Validator row editor's **Strategy check metadata (optional)** section (or upload metadata), then rerun; legacy runs show `not_recorded` because stored metrics cannot be backfilled |
| Structured RAG retrieval/rerank shows zero despite a SQL result | Expected sources carry page 1 but SQL result chunks have no document page | Fixed in `source_match.py`: `chunk_type="structured"` matches a paged source by name; rerun to recompute |
| Grafana has no dashboards, or `apply.py` answers 401 | Wrong token (a `glc_…` Cloud API key instead of a service-account token), or no Prometheus/Mimir datasource | Export `GRAFANA_URL` and a Grafana service-account token (`dashboards:write`, `folders:write`, `alert.rules:write`, `datasources:read`); run `--dry-run` then `--only dashboards` / `--only alerts` |
| Logs/metrics missing in Grafana though traces exist | `OTEL_METRICS_ENABLED`/`OTEL_LOGS_ENABLED` false, `GRAFANA_OTLP_ENDPOINT`/`GRAFANA_AUTH_HEADER` missing in `otel/.env`, or the eval worker was started with plain `rq worker` (bypassing `init_metrics`/`init_logs`) | Set both flags true, fix `otel/.env`, start the worker with `python -m eval_worker.main`, and check the collector logs; export failures are silent in the app |
| Every metrics job fails, and the reason mentions `ragas.metrics.collections` or `llm_factory(client=…)` | The venv was built on a Python newer than 3.13, so `uv` fell back to `ragas` 0.3.x. The evaluation code needs the 0.4 API | Rebuild with `uv sync --all-packages --python 3.12`. Section 4.4 explains it |
| A metrics job fails with `unknown async library, or not in async context` | Same cause as the row above: `ragas` 0.3.x drives its own event loop and rejects the driver in `compute_chat_pipeline_metrics` | See the row above |
| Every retrieval page logs a CORS error, and `/guardrails/traces` answers 500 | A trace row has no `config_id` (the chat turn ran without a guardrails config), and the response model declared that field as required | Fixed: `TraceResponse.config_id` is optional and the name reads `No config`. A 500 escapes the CORS middleware, which is why the browser reports CORS rather than the real error |
| Every embedding fails with `Invalid model name` | `EMBEDDING_MODEL` or the profile's `image_embedding_model` names a model the proxy does not serve | Use `nvidia-embed-nemo3.5-1B-multimodal`, or any model from `GET /v1/models`; check both columns on the profile |
| `/v1/models` answers `401` | The LiteLLM key is missing | Add `-H 'Authorization: Bearer <OPENAI_API_KEY>'` |
| A Qdrant call answers `401` | The API key header is missing | Add `-H 'api-key: qdrant'` |
| The fanout rejects a Qdrant write over the vector size | The embedding model changed after the collection was created | Use one model per product, or re-sync the product into a new collection |
| The ingestion migration fails on `ALTER TYPE` | It ran against SQLite | Migration `011` skips the enum change on SQLite. If you see this, the database is PostgreSQL and the type is missing. |
| A port is already in use | Another stack holds it | `docker ps`, then stop the container or change the host port |
| `npx vite` does nothing on Windows | Spawn problem in `npx` | Call `node node_modules/vite/bin/vite.js` |
| Every page sits on its loading state for a few seconds, and one API call takes about 2 seconds | In the browser, `localhost` resolves to `::1` before `127.0.0.1`, and uvicorn bound to `0.0.0.0` answers IPv4 only, so the first connection attempt times out. `127.0.0.1:8007/api/sources` answers in 20 ms while `localhost:8007/api/sources` takes 2 s, on every call | Open both UIs on `127.0.0.1`, not `localhost`. The retrieval frontend already defaults to `127.0.0.1` in `src/api.ts`. To serve IPv6 as well, start uvicorn on `--host ::` instead of `--host 0.0.0.0` |
| A page shows an empty list and no error, and the request log shows no failure | Vite answers an unknown path with `index.html` and status `200`, so a missing API route looks like an empty result rather than an error | Check the Network tab for a `200` whose body is HTML. Confirm the proxy target in `vite.config.ts` |

---

## 9. Where the pieces live

| Concern | Path |
|---|---|
| Ingestion backend | `rag-ingestion-manager/backend/` |
| Ingestion API routes | `rag-ingestion-manager/backend/apps/api/routes/` |
| Ingestion fanout engine | `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py` |
| Ingestion database models | `rag-ingestion-manager/backend/src/shared/db/models.py` |
| Ingestion migrations | `rag-ingestion-manager/backend/alembic/versions/` |
| Ingestion frontend | `rag-ingestion-manager/frontend/src/` |
| Ingestion compose file | `rag-ingestion-manager/docker-compose.yaml` |
| Retrieval backend | `rag-retrieval-chat-manager/backend/` |
| Retrieval API routes | `rag-retrieval-chat-manager/backend/apps/rag-api/src/rag_api/routes/` |
| Assistant endpoints | `.../routes/assistants.py` |
| Prompt template routes | `.../routes/prompt_templates.py` |
| Chat and streaming | `.../routes/chat.py` |
| Strategy resolution | `libs/rag-core/src/rag_core/assistant.py` |
| Store readers | `libs/vector-core/src/vector_core/lexical.py`, `.../relational.py` |
| Strategy dispatch | `libs/retrieval-core/src/retrieval_core/kp_retriever.py` |
| Reasoning patterns | `libs/rag-core/src/rag_core/reflection.py` |
| Retrieval settings | `libs/shared/src/rag_shared/config.py` |
| Retrieval migrations | `libs/database/alembic/versions/` |
| Retrieval frontend | `rag-retrieval-chat-manager/frontend/src/` |
| Observability code | `rag-retrieval-chat-manager/backend/libs/shared/src/rag_shared/tracing.py`, `metrics.py`, `logs.py`, `genai.py` |
| Collector and Grafana assets | `otel/otel-collector-config.yaml`, `otel/grafana/` |
| Shared libraries | `shared-libs/platform-common/`, `shared-contracts/` |
| Platform documentation | `vijay-docs/`, `design/` |

---

## 10. Reference

Deeper documentation for each area:

- `vijay-docs/README.md` — the documentation index (maps every page to its file)
- `vijay-docs/overall-detailed.md` — architecture, data lifecycle, storage matrix, shared contracts
- `vijay-docs/rag-ingestion-manager-docs/` — overall architecture plus 01 Overview Dashboard, 02 Fabric Viewer, 03 Knowledge Fabric, 04 Ingestion Profiles, 05 Knowledge Hub
- `vijay-docs/rag-retrieval-chat-manager-docs/` — overall architecture plus 17 page docs (01 Overview, 06 Pipelines, 07 Chat, 10 Dataset Validator, 11 Uploaded Datasets, 12 Synthetic Datasets, 13 Offline Evaluation, 14 Guard Config, 15 Guard Traces, 16 Guard Evaluation, 17 Guardrails Dataset)
- `otel/grafana/README.md` — dashboards, alert rules, `apply.py` and datasource requirements
- `design/README.md` — the build specification, data model, API contracts, evaluation/guardrail specs and ADRs
