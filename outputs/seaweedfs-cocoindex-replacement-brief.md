# SeaweedFS and CocoIndex as replacements for MinIO and Pathway in `new-multi-rag`

**Question:** Can SeaweedFS replace MinIO and can CocoIndex replace Pathway in this project?

**Short answer:** They answer two different questions.

1. **SeaweedFS is a credible MinIO replacement, conditional on sizing and full-pipeline verification; the exact S3 client smoke test passed in a live 4.59 container.** This project uses only a narrow S3 subset: bucket create/head/delete, object put/get/head/delete, recursive `ListObjectsV2`, and user metadata. A live test against `chrislusf/seaweedfs:4.59` on 2026-12-27 passed the repository's exact `boto3` and `minio-py` operations, including metadata round-trip and `minio.error.S3Error` parsing [LT1]. SeaweedFS supports those operations and documents `boto3`/AWS SDK compatibility [W1][W3][W8], while the project's MinIO dependency is a **2024 image of an archived, unmaintained upstream** [W10][R1]. The migration is mostly deployment/configuration work, not an application rewrite, because `minio-py` (used by the retrieval side) was not explicitly in SeaweedFS's tested SDK matrix [W8][R4] but the live probe passed. SeaweedFS also needs explicit volume budgeting because this project creates one bucket per source [W3][R5].

2. **CocoIndex is not a drop-in replacement for Pathway in this repository, because the Pathway framework is not actually implemented here.** There is no `pathway` package dependency [R11]; the only Airbyte/Pathway execution path is a TODO placeholder [R8]; the “pathway” worker, Redis queue, and sync module are live custom orchestration that delegate connector sync to NiFi/Google Drive helpers [R9][R10][R12][R18]. The real ingestion engine is custom code: two ingestion paths, page rendering, custom chunking, a file ledger, and four destination writers (Qdrant, OpenSearch, Postgres/pgvector, RedisVL) [R6][R7][R16]. CocoIndex could be evaluated as a replacement for **part of that custom fanout**, especially Qdrant/Postgres target reconciliation [W13][W14][W17][W18], but it is not a platform replacement today: it has no built-in OpenSearch, Redis/RedisVL (a Valkey target exists, but not RedisVL semantics), or MinIO/S3 target, no NiFi/Airbyte connector, no HTTP API/scheduler, and open-source state is a single-machine embedded LMDB store [W14][W15][W16][W20].

## 1. What the repository actually uses

| Area | Actual implementation | Evidence |
|---|---|---|
| Object storage | MinIO at `minio/minio:RELEASE.2024-01-16T16-07-38Z`, ports 9000/9001, default `minioadmin` credentials, named `minio_data` volume | `rag-ingestion-manager/docker-compose.yaml:90-101` [R1] |
| Ingestion S3 client | `boto3` synchronous client per call in threads; `aioboto3` helper exists but has no live caller; operations are head/create/put/get/delete/head-object/list-v2/delete-bucket | `rag-ingestion-manager/backend/src/shared/storage/s3_client.py:13-212` [R2] |
| Retrieval S3 client | `minio` Python SDK, synchronous, used for `bucket_exists`, `make_bucket`, `put_object`, `get_object`, `remove_object`; only bucket is `dataset-fabric` | `rag-retrieval-chat-manager/backend/libs/eval-core/src/eval_core/dataset_storage.py:20-123` [R4]; `rag-retrieval-chat-manager/backend/libs/shared/src/rag_shared/config.py:116-125` [R3] |
| Bucket layout | One `source-<name>-<id8>` bucket per source plus `dataset-fabric`; page PNGs live under `_pages/` inside the source bucket | `rag-ingestion-manager/backend/apps/api/routes/sources.py:322-325` [R5]; `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py:524-568` [R6] |
| Bucket events | Notification registration is a log-only no-op; live detection is a 5-second polling loop over `list_objects` | `s3_client.py:198-212` [R2]; `pathway_sync.py:256-288` [R9] |
| Ingestion engine | Custom `universal_fanout`: PDF page rendering, multiple chunk strategies, ledger in DB, writers for Qdrant, OpenSearch, Postgres/pgvector, RedisVL | `universal_fanout.py:1-13,1724-1744` [R6]; `apps/api/routes/knowledge_destination_schemas.py:42-108` [R7] |
| Legacy pipeline ingestion | `run_pipeline_job`/`sync_pipeline` copy source-bucket objects to `storage/minio_sources/<bucket>` and index directly to Qdrant via `FileIndexer`; separate from Knowledge Product fanout; worker consumes `ingestion:pipeline:jobs`/`ingestion:sync:jobs` | `apps/worker/main.py:46-64`, `core/pipeline_runner.py:22-217`, `core/sync_runner.py` [R16] |
| "Pathway" code | No Pathway framework/package dependency in `pyproject.toml`; Airbyte sync is a placeholder with commented `import pathway`; the live `pathway-worker`, Redis `pathway_sync_queue`, and `pathway_sync.py` are custom orchestration that poll Redis/sources every 10s and delegate connector sync to NiFi/Google Drive helpers | `pyproject.toml:10-34` [R11]; `airbyte_connector.py:335-362` [R8]; `pathway_worker/main.py:12-48` [R10]; `gdrive_sync.py:1-8` [R12]; `queue/client.py:85-93`, `docker-compose.yaml:102-110` [R18] |

This distinction changes the recommendation: **MinIO is a real runtime dependency; the Pathway framework is not installed**. The Pathway-named worker, queue, and module are live custom orchestration, so treat their rename/removal as a coordinated deployment change, not a drop-in deletion; removing the dead Airbyte placeholder is safe.

## 2. SeaweedFS vs MinIO

### 2.1 Why replacement is worth evaluating now

MinIO's public repository now states **“THIS REPOSITORY IS NO LONGER MAINTAINED”**, directs users to AIStor Free/Enterprise, and the community edition is a source-only distribution with no new pre-compiled releases (legacy binaries remain unmaintained) [W10]. The repository is AGPLv3; the project pins a 2024 community image with default root credentials [W10][R1]. Regardless of SeaweedFS, the current pinned MinIO image is not receiving fixes; the 2026 upstream state is the strongest reason to move.

MinIO's README points to AIStor Free, but AIStor Free is not a free production replacement: the AIStor Free Tier License (effective 2026-11-14, v11.x+) is proprietary, single-node, capped at 10 TiB, limited to non-commercial development/test use, and excludes production and support [W27]; production requires paid AIStor Enterprise options. MinIO also documents an open-source-to-AIStor in-place upgrade that it says is permanent and cannot be reversed [W28]. The real choice is SeaweedFS (Apache-2.0) versus a paid AIStor license/upgrade path, not versus free AIStor; compare license/support and whether the irreversible upgrade is acceptable.

### 2.2 What SeaweedFS provides

SeaweedFS is an Apache-2.0 Go distributed storage system (master, volume servers, filer, S3 gateway) optimized for many small files with one disk read per blob and O(1) lookup [W1]. `weed mini` is an all-in-one process for single-node/small-cluster S3 deployments: master, volume, filer, S3 gateway, WebDAV, Admin UI, and maintenance, with an endpoint on port 8333 [W5]. The latest release reviewed is **4.59 (2026-12-21)** [W2].

The project's needed S3 surface is covered by the documented S3 API:

| Needed operation | SeaweedFS status | Notes |
|---|---|---|
| `HeadBucket`, `CreateBucket`, `DeleteBucket`, `ListBuckets` | Supported [W3][W4] | `DeleteBucket` deletes the bucket collection; app already empties objects first [W3][R2] |
| `PutObject`, `GetObject`, `HeadObject`, `DeleteObject`, `CopyObject`, `DeleteObjects` | Supported [W3][W4] | User metadata, range reads, checksums documented |
| `ListObjectsV2` (with pagination and prefix) | Supported [W3][W4] | `boto3` compatibility is tested in the SDK matrix [W8] |
| Multipart upload, presigned URLs, versioning, Object Lock, tags, CORS, policy | Supported [W1][W3] | Not currently used by this repo [R2][R4] |
| Bucket notifications | Partial since 4.57; targets configured in `/etc/s3/notification/targets.json`; no `ListenBucketNotification` stream [W3][W4] | Not a blocker: this repo's registration is a no-op and watcher polls list [R2][R9] |
| Bucket replication, `SelectObjectContent`, Object Lambda | Not supported/partial [W3][W4] | Not used by this repo |

The S3 compatibility wiki warns that its comparison page is **AI-generated from source scanning and is a to-do list**, not an authoritative conformance certificate [W4]. The SDK compatibility document explicitly tests `boto3` 1.x but does **not** list `minio-py` [W8]; the retrieval path uses `minio` 7.2.20 [R4][R19]. A disposable SeaweedFS 4.59 container was therefore run against the exact operations: `minio-py` `bucket_exists`, `make_bucket`, `put_object` (bytes + content type), `get_object`, `remove_object`, `S3Error` parsing; and `boto3` missing/existing `head_bucket`, `create_bucket`, `put_object` with metadata, `get_object`, `head_object` metadata, recursive `list_objects_v2` with prefix, `delete_object`, and `delete_bucket` [LT1]. All passed on single-node `weed mini`; this does not replace load, failure, multi-node, or full ingestion/fanout tests.

### 2.3 Migration changes and risks

**Code surface is small.** No application code should need an API rewrite if the S3 endpoint, credentials, bucket names, keys, and metadata behavior are preserved. The ingestion side reads `MINIO_ENDPOINT`/`MINIO_ACCESS_KEY`/`MINIO_SECRET_KEY`/`MINIO_USE_SSL` [R3]; the retrieval side has the same settings and defaults to `localhost:9000` [R3][R15]. Keep bucket names and object keys unchanged. Keep the endpoint working everywhere: either run SeaweedFS S3 on port 9000 (`weed mini ... -s3.port=9000`) and keep the Compose service name/alias `minio`, or change every endpoint to `seaweedfs:8333` inside Compose and `localhost:8333` on the host, updating the `minio:9000` fallback in `s3_client.py:25-29`. Publishing `8333:9000` only changes the host port; containers still connect to `minio:9000` (`rag-ingestion-manager/.env:29`) and fail unless SeaweedFS listens on 9000 [R3].

**Operational changes that are not optional:**

1. **Authentication:** SeaweedFS starts in unauthenticated “Allow All” mode if no credentials are configured [W5]. Configure access/secret keys (via env or S3 config JSON) and never expose an unauthenticated Admin UI/WebDAV/S3 gateway; `weed mini` binds admin/WebDAV like other components unless restricted [W1][W5][W6]. Rotate away from `minioadmin` defaults.
2. **Volume sizing for bucket-per-source:** each S3 bucket maps to one collection and normally consumes about seven volumes; SeaweedFS docs quote 30 GB default volumes and warn that many buckets can exhaust volumes, suggesting lowering `-volumeSizeLimitMB` or setting `fs.configure -locationPrefix=/buckets/ -volumeGrowthCount=1` [W3]. Budget volumes for the expected source-bucket count; `weed mini` auto-tunes volume size (64 MB–1 GB based on disk), so verify the chosen layout in staging [W5][W7].
3. **Health checks, docs, scripts:** update `scripts/dev.sh:47,54,149`, `design/12-deployment-and-ops.md:57,119,150,251,262`, and `design/13-testing-and-acceptance.md:170` (`/minio/health/live`). Use a concrete probe such as a signed S3 `HeadBucket`/`ListBuckets` through the configured client or the documented master status endpoint; document SeaweedFS ports (8333 S3, 9333 master, 8888 filer, 12535 Admin UI, 7333 WebDAV) and keep Admin UI/WebDAV unexposed or authenticated.
4. **Backup/restore:** the project docs currently specify `mc mirror` for MinIO [R15]. SeaweedFS provides `weed backup`, `filer.backup`, and metadata save/load, but its own backup guide warns the whole-cluster copy procedure is **not bulletproof** and calls consistent distributed restore/testing a TODO [W9]. Use an independent S3-to-S3 mirror (rclone/AWS CLI or `mc` if verified) or `weed filer.backup`, and run an actual restore drill before switching.
5. **Deletion semantics:** `DeleteBucket` removes the bucket collection [W3]; the app's `delete_bucket()` lists and deletes objects first [R2], so the current route fits, but any future code relying on S3 “bucket must be empty” rejection should be reviewed.
6. **Version/pin:** pin SeaweedFS 4.59 (or a later explicit release) and keep data layout/version documented; note `weed mini` defaults are documented as potentially evolving [W5]. SeaweedFS README's comparison claims about MinIO are vendor/competitor framing [W1]; the MinIO repository archive/README is the independent reason to move [W10].
7. **Topology, durability, upgrades:** `weed mini` runs one master with no default replication; it is a single-node SPOF and cannot be rolled as one process [W5]. For production, either explicitly accept that with tested backup/restore, or deploy separate master/volume/filer components, set replication (for example `-master.defaultReplication=010`), and define a version-pinned restart/upgrade test with data [W7].

### 2.4 Recommendation for SeaweedFS

**Adopt SeaweedFS as the target object store after the remaining gates; do not keep the current MinIO image as the long-term plan.** Treat cutover as a gated migration:

- Gate 0 — **passed in a disposable SeaweedFS 4.59 container [LT1]**: `head_bucket` on missing/present buckets, `create_bucket`, `put_object` with bytes and metadata, `head_object` metadata, recursive `list_objects_v2` with prefix, `get_object`, `delete_object`, `delete_bucket`, and `minio-py` `bucket_exists`/`make_bucket`/`put`/`get`/`remove` including `S3Error` handling. Still add a >1,000-object pagination case in staging.
- Gate 1 — run both ingestion paths: source sync → Knowledge Product `universal_fanout` → all four destinations, and legacy `Pipeline` run/sync → Qdrant, verifying MinIO copy, ETag/size change detection, page-image keys, and retrieval dataset upload/read.
- Gate 2 — test auth, backup/restore, restart persistence, and a volume-budget scenario with multiple source buckets.
- Gate 3 — quiesce all writers (stop ingestion API, worker, pathway-worker, retrieval API, and eval worker, or block uploads), run a final S3-to-S3 copy, verify bucket/object counts and spot-check ETags/sizes, switch `MINIO_ENDPOINT`/credentials/health checks in both stacks, restart every writer, and rerun Gate 1. Record rollback: stop writers, reverse-sync objects written after cutover or revert while MinIO is still read-only, then restore MinIO; name the maintenance window and verifier.

## 3. CocoIndex vs Pathway and vs the real ingestion engine

### 3.1 What CocoIndex is

CocoIndex is an Apache-2.0 Rust-core/Python incremental data transformation framework: `Target = F(Source)`. You write Python functions, declare target rows/files, and the engine memoizes work, tracks source *and code* changes, and reconciles inserts/updates/deletes [W12][W13]. It supports catch-up runs and a `live=True` mode for sources with change feeds; it stores state in an embedded local database and runs as a library/CLI rather than a server [W13][W19]. The docs explicitly call v1 a ground-up redesign from v0 [W13][W14], and the repo has rapid v1 releases (v1.4.1 on 2026-12-23) [W22].

Its **sources** include local filesystem, Amazon S3/compatible stores (read-only; MinIO/Tigris named), Azure Blob, Google Drive, OCI, Discord, Postgres, Kafka, and Iggy [W14][W15][W16]. Its **targets** include Postgres/pgvector, Doris, SQLite, Snowflake, BigQuery, LanceDB, Qdrant, Turbopuffer, Valkey, zvec, Neo4j, FalkorDB, SurrealDB, Google Docs, Kafka, and Iggy [W14][W17][W18]. There is **no built-in OpenSearch target, no Redis/RedisVL target (a Valkey target exists, but not RedisVL semantics), no S3/MinIO write target, and no NiFi/Airbyte connector** [W14][W16]. Custom target connectors are supported [W26].

The open-source edition runs one flow process with embedded LMDB state. CocoIndex Plus is the licensed edition: its plan page lists shared Postgres state as available, while multi-node compute, sharding, dynamic sources, and multiple sources/targets are marked on request [W20]. Do not assume Plus solves the current multi-process worker/Redis-lock architecture without a scoped trial and pricing. CocoIndex itself supplies no HTTP API, UI, database catalog, or scheduler in the open-source docs; you schedule updates/run the CLI [W13][W20].

### 3.2 Pathway comparison

Pathway is a real Rust Differential Dataflow-based streaming/batch Python framework with stateful joins, windows, sorting, temporal operators, persistence, and a large connector/Airbyte catalog [W23][W25]. Its license is **BSL 1.1**, not Apache-2.0; the license grants limited free production use on a single machine, excludes Stream Data Processing Services, and converts to Apache-2.0 after a change date (not earlier than July 2027 per version) [W23][W24]. Pathway is active upstream, but **none of it is installed or called in this repository** [R11][R8][R10].

| Dimension | Pathway | CocoIndex | Consequence for this repo |
|---|---|---|---|
| Model | Stateful streaming/dataflow engine; batch+stream, joins/windows | Declarative incremental target reconciliation (`Target = F(Source)`) | CocoIndex fits derived-index refresh; it does not replace Pathway's streaming operators if those were ever needed |
| License | BSL 1.1; single-machine free grant; Apache later | Apache-2.0 core; Plus is licensed | License is cleaner for CocoIndex, but the repo pays no Pathway license today because it does not use Pathway |
| Connectors | Airbyte, Kafka, databases, GDrive, S3, etc. | Local/S3/GDrive/Azure/Postgres/Kafka/etc.; no NiFi/Airbyte | Existing custom Google Drive/NiFi/Azure sync code remains |
| Targets | Broad; user writes sinks | Qdrant/Postgres/pgvector etc.; no OpenSearch/Redis/S3 write | Two of four project sinks plus page-image writes need custom code |
| Runtime/state | Python app, in-memory engine, persistence options | In-process library, embedded single-machine LMDB; Plus for shared Postgres state | Current API + worker + Redis-lock multi-process architecture does not map directly to OSS CocoIndex |
| Ops | You manage engine/cluster/license | You schedule runs; no server/UI/API; telemetry opt-out | Must keep FastAPI/Postgres/Redis/UI orchestration |

### 3.3 Fit against the actual custom pipeline

The current `universal_fanout` already implements a file-level incremental ledger (`KnowledgeProductFile` with ETag/size, `destinations_synced`, purge-before-write, per-product Redis lock, progress events) [R6][R14]. CocoIndex's strongest overlap is replacing the **Qdrant and Postgres** writer/reconciliation loops and chunk/file memoization with `@coco.fn(memo=True)`/target declarations [W13][W17][W18]. It cannot directly replace:

- **OpenSearch** BM25/sparse indexing and **RedisVL** semantic cache/raptor/parent-child writes: no built-in targets [W14][R6].
- **Page image writes** under `_pages/...`: S3 is a source connector only [W14][W16][R6].
- **Source connector sync**: the project's connector catalog lists Google Drive, S3, and Azure Blob, while `nifi_sync` also routes SFTP, Confluence, local folder, and webscraper paths [R5][R17]; CocoIndex has Google Drive, S3, Azure Blob, and localfs, but no NiFi/Airbyte [W14].
- **Dynamic multi-tenant product/destination configuration**, DB-backed API/UI, progress streaming, Redis locks, and cleanup of dataset snapshots [R3][R6][R14].
- **Custom PDF rendering/chunking/structured SQL loading**: reusable Python logic can be wrapped in `@coco.fn`, but CocoIndex does not render PDF pages or implement this repo's chunk strategies [R13][R6].

**Cross-target consistency:** CocoIndex makes each target backend apply writes independently; the Postgres target docs state that a batch is not atomic and each statement commits on its own, and Qdrant/OpenSearch/Redis are separate backends [W18]. A failure between targets can leave stores divergent; any pilot must inject a mid-update target failure and compare recovery against the existing `KnowledgeProductFile.destinations_synced` ledger/purge path [R6].

A CocoIndex pilot would therefore be a **partial writer rewrite**, not a “replace Pathway” task. The first clean use case would be a narrow Qdrant+Postgres knowledge product with a custom target adapter for OpenSearch/Redis if the team wants to keep CocoIndex long-term; until that pilot is measured, keeping the existing custom fanout is lower risk. CocoIndex Plus should be evaluated only if dynamic/multi-source shared-state orchestration becomes a product requirement and the license cost is acceptable [W20]. Any CocoIndex evaluation is scoped to `universal_fanout` only; the legacy `Pipeline` runner remains untouched and out of the pilot [R16].

### 3.4 Recommendation for CocoIndex

**Do not replatform to CocoIndex now.** Remove the unused Airbyte/Pathway placeholder and rename the live Pathway-named worker/queue/module in a separate coordinated change; no framework dependency is involved, but `pathway_worker`, `pathway_sync_queue`, and `pathway_sync.py` are live scheduled source-sync orchestration, so keep the worker running until the rename is deployed [R8][R9][R10][R18]. Then, if the team wants incremental engine leverage, run a time-boxed spike:

- either two separate single-target OSS apps (one Qdrant, one Postgres) or confirm with CocoIndex that multi-target-per-app is available/desired through Plus; the OSS plan page lists multiple sources/targets as not included/on request [W20];
- one knowledge product across those Qdrant/Postgres targets;
- wrap existing PDF/chunk/embedding functions in `@coco.fn(memo=True)`;
- compare code size, failure recovery, delete/update correctness, and latency against `universal_fanout.py`;
- test failure injection across targets and compare with the existing ledger/purge path;
- prototype custom targets for OpenSearch/Redis and test shared-state constraint before deciding;
- do not move MinIO/page-image or API/DB/UI responsibilities into CocoIndex.

## 4. Decision matrix

| Candidate | Replace | Verdict | Why |
|---|---|---|---|
| **SeaweedFS 4.59** | MinIO | **Conditional adopt — Gate 0 passed; Gates 1–3 remain** | Current MinIO image is from archived/unmaintained upstream; app uses a common S3 subset SeaweedFS supports; Gate 0 live probe passed both `boto3` and `minio-py`; migration is env/compose/ops, not code rewrite; remaining risks are bucket-volume sizing, backup/restore, auth hardening, single-node topology, and full-pipeline/cutover validation |
| **CocoIndex OSS** | Pathway | **No framework replacement needed; clean up naming separately** | No Pathway dependency/runtime exists; Pathway-named worker/queue/module are live custom orchestration; rename in a coordinated deployment change |
| **CocoIndex OSS** | Custom universal fanout | **Conditional narrow pilot only** | Good incremental fit for Qdrant/Postgres; missing OpenSearch/Redis/RedisVL/S3 targets, NiFi/Airbyte, dynamic multi-source state, scheduler/API; OSS state is embedded LMDB; multiple targets per app not included in OSS plan [W14][W20] |
| **CocoIndex Plus** | Shared ingestion platform | **Not now** | Licensed shared-state option; multi-node/dynamic sources/multiple sources-targets marked on request; need scoped trial/pricing before relying on it [W20] |

## 5. Limits and caveats

- A single-node SeaweedFS 4.59 compatibility probe passed the exact `minio-py` and `boto3` operations [LT1]. No full ingestion/fanout run, multi-node/replication test, backup/restore drill, performance test, or CocoIndex pipeline run was done; those remain cutover/pilot gates. `minio-py` is still absent from SeaweedFS's documented tested SDK matrix [W8][R4].
- SeaweedFS's “Supported APIs vs MinIO” page is AI-generated and explicitly a to-do list [W4]; use the per-operation S3 API wiki [W3] and a live test for decisions.
- SeaweedFS's MinIO comparison is authored by SeaweedFS [W1]; MinIO's archived repository/README is the independent basis for urgency [W10].
- CocoIndex state/deployment details and Plus pricing/features may evolve; the docs reviewed are v1-era and the project releases frequently [W20][W22].
- This report does not choose a SeaweedFS cluster topology (mini vs multi-master) or a CocoIndex production runbook; those are follow-up design/verification tasks.

## 6. Sources

### Primary external sources (accessed 2026-12-27)

| ID | Source | Used for |
|---|---|---|
| W1 | https://github.com/seaweedfs/seaweedfs | Repo/license/architecture, S3 operations, `weed mini`, MinIO comparison |
| W2 | https://github.com/seaweedfs/seaweedfs/releases/tag/4.59 | Latest release 4.59 (2026-12-21) |
| W3 | https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API | S3 operation status, notifications, per-bucket collection/volume constraints, DeleteBucket |
| W4 | https://github.com/seaweedfs/seaweedfs/wiki/Supported-APIs-vs-Minio | S3 gaps; explicitly AI-generated/to-do caveat |
| W5 | https://github.com/seaweedfs/seaweedfs/wiki/Quick-Start-with-weed-mini | `weed mini`, auth/default allow-all warning, ports, defaults |
| W6 | https://github.com/seaweedfs/seaweedfs/wiki/Docker-Compose-for-S3 | S3 credentials/config JSON deployment |
| W7 | https://github.com/seaweedfs/seaweedfs/wiki/Production-Setup | Multi-component deployment, filer stores, S3 setup |
| W8 | https://github.com/seaweedfs/seaweedfs/blob/master/test/s3/SDK_COMPATIBILITY.md | `boto3` tested; `minio-py` not listed |
| W9 | https://github.com/seaweedfs/seaweedfs/wiki/Data-Backup | Backup/restore caveats |
| W10 | https://github.com/minio/minio | MinIO archived/no longer maintained, AGPL, source-only community distribution |
| W27 | https://www.min.io/legal/aistor-free-agreement | AIStor Free Tier License: proprietary, non-commercial, single-node, 10 TiB, no production/support |
| W28 | https://docs.min.io/aistor/administration/upgrade-aistor-server/open-source-minio/linux | MinIO OSS-to-AIStor in-place upgrade: permanent and irreversible |
| W12 | https://github.com/cocoindex-io/cocoindex | Apache-2.0, Rust/Python, README/project scope |
| W13 | https://cocoindex.io/docs/getting_started/overview.md | Incremental model, embedded state, library/CLI, no server |
| W14 | https://cocoindex.io/docs/connectors.md | Supported sources/targets; no OpenSearch/Redis/S3 target; custom targets |
| W15 | https://cocoindex.io/docs/connectors/google_drive.md | Google Drive source support |
| W16 | https://cocoindex.io/docs/connectors/amazon_s3.md | S3 source-only support; MinIO/Tigris mention; aiobotocore |
| W17 | https://cocoindex.io/docs/connectors/qdrant.md | Qdrant target support |
| W18 | https://cocoindex.io/docs/connectors/postgres.md | Postgres/pgvector target support |
| W19 | https://cocoindex.io/docs/programming_guide/live_mode.md | Catch-up/live mode behavior |
| W20 | https://cocoindex.io/enterprise/ | OSS LMDB vs Plus Postgres shared state/multi-node/dynamic sources |
| W21 | https://cocoindex.io/comparison/ | Scope/positioning versus compute frameworks; not a benchmark |
| W22 | https://github.com/cocoindex-io/cocoindex/releases | Rapid v1 releases/v1.4.1 |
| W23 | https://github.com/pathwaycom/pathway/blob/main/LICENSE.txt | Pathway BSL 1.1 terms, single-machine grant, Change Date |
| W24 | https://github.com/pathwaycom/pathway/blob/main/docs/2.developers/4.user-guide/10.introduction/65.licensing-guide.md | Pathway community/scale licensing details |
| W25 | https://github.com/pathwaycom/pathway | Pathway streaming/dataflow scope and connectors |
| W26 | https://cocoindex.io/docs/advanced_topics/custom_target_connector/ | Custom target connector support |

### Repository sources

| ID | Path |
|---|---|
| R1 | `rag-ingestion-manager/docker-compose.yaml:90-101` |
| R2 | `rag-ingestion-manager/backend/src/shared/storage/s3_client.py:13-212` |
| R3 | `rag-ingestion-manager/backend/src/shared/config/settings.py:65-71`; `rag-retrieval-chat-manager/backend/libs/shared/src/rag_shared/config.py:116-125`; `rag-ingestion-manager/.env:29` |
| R4 | `rag-retrieval-chat-manager/backend/libs/eval-core/src/eval_core/dataset_storage.py:20-123` |
| R5 | `rag-ingestion-manager/backend/apps/api/routes/sources.py:43-49,322-325,532-536,558-579` |
| R6 | `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py:1-13,524-568,1724-1744` |
| R7 | `rag-ingestion-manager/backend/apps/api/routes/knowledge_destination_schemas.py:42-108` |
| R8 | `rag-ingestion-manager/backend/src/ingestion_service/core/airbyte_connector.py:335-362` |
| R9 | `rag-ingestion-manager/backend/src/ingestion_service/core/pathway_sync.py:27-139,256-288` |
| R10 | `rag-ingestion-manager/backend/apps/pathway_worker/main.py:12-48` |
| R11 | `rag-ingestion-manager/backend/pyproject.toml:10-34` |
| R12 | `rag-ingestion-manager/backend/src/ingestion_service/core/gdrive_sync.py:1-8` |
| R13 | `rag-ingestion-manager/backend/src/ingestion_service/core/page_yielder.py:21-68` |
| R14 | `rag-ingestion-manager/backend/src/ingestion_service/core/knowledge_sync.py:1-10,100-180` |
| R15 | `design/12-deployment-and-ops.md:57,119,150,190-196,251,262`; `design/13-testing-and-acceptance.md:170`; `scripts/dev.sh:47,54,149` |
| R16 | `rag-ingestion-manager/backend/apps/worker/main.py:46-64`; `src/ingestion_service/core/pipeline_runner.py:22-217`; `src/ingestion_service/core/sync_runner.py` |
| R17 | `rag-ingestion-manager/backend/src/ingestion_service/core/nifi_sync.py:52,61-105` |
| R18 | `rag-ingestion-manager/backend/src/shared/queue/client.py:85-93`; `rag-ingestion-manager/docker-compose.yaml:102-110`; `rag-ingestion-manager/backend/scripts/run-pathway-worker.sh` |
| R19 | `rag-retrieval-chat-manager/backend/uv.lock:1889-1901` (`minio` 7.2.20) |
| LT1 | Live probe 2026-12-27: `docker run --name seaweedfs-probe -p 18333:8333 -e AWS_ACCESS_KEY_ID=probeaccess -e AWS_SECRET_ACCESS_KEY=probesecret -e S3_BUCKET=probe-bucket chrislusf/seaweedfs:4.59`; repository venvs ran `minio` 7.2.20 and `boto3`; exact script/result summarized in provenance |
