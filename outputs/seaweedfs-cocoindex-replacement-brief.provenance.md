# Provenance — seaweedfs-cocoindex-replacement-brief.md

Produced **2026-12-27** for the question: *Can SeaweedFS replace MinIO and CocoIndex replace Pathway in `new-multi-rag`?*

## Evidence-gathering steps

| Step | Action | Used for |
|---|---|---|
| Project inventory | `rg` for `pathway`, `minio`, `s3`, `destination_type`, `knowledge_product`, `universal_fanout`; read `pyproject.toml`, compose files, `.env`, `s3_client.py`, `pathway_sync.py`, `airbyte_connector.py`, `pathway_worker/main.py`, `queue/client.py`, `apps/worker/main.py`, `pipeline_runner.py`, `sync_runner.py`, `universal_fanout.py`, `knowledge_destination_schemas.py`, `nifi_sync.py`, `dataset_storage.py`, `sources.py`, `gdrive_sync.py`, `knowledge_sync.py`, `design/12-deployment-and-ops.md`, `design/13-testing-and-acceptance.md`, `scripts/dev.sh` | Establish actual MinIO usage, no Pathway dependency, both ingestion paths, and live Pathway-named orchestration |
| Web search | Official GitHub/docs/wiki searches for SeaweedFS S3 compatibility, CocoIndex connectors/Plus, Pathway license/connectors, MinIO 2026 status and AIStor terms | Locate primary URLs; avoid unsupported third-party claims |
| Primary-page reading | SeaweedFS README, 4.59 release page, Amazon-S3-API wiki, Supported-APIs-vs-MinIO wiki, Quick Start weed-mini wiki, Docker Compose S3 wiki, Production Setup, SDK_COMPATIBILITY.md, Data Backup wiki; MinIO GitHub repo/README, AIStor Free Agreement, OSS→AIStor upgrade docs; CocoIndex README, v1 overview, connectors overview, Google Drive/Amazon S3/Qdrant/Postgres connector docs, live mode, Plus page, comparison page; Pathway LICENSE | Verify features, limitations, licenses, deployment/state model, terms and migration constraints |
| Research agents | `ResearchSeaweedFS`, `ResearchCocoIndex`, `ResearchCurrentStack` read-only scouts; returned repo evidence and source URLs | Cross-check repo usage, MinIO status, SeaweedFS risks, CocoIndex connector gaps |
| Live probe | Pulled `chrislusf/seaweedfs:4.59`; ran a fresh `weed mini` container on host port 18333; ran repository venv `minio` 7.2.20 and `boto3`; reran clean after first startup attempt disconnected before S3 was ready | Validate the exact S3 operations the repo uses |
| Review agents | `Verifier` source/claim verification and `Reviewer` engineering critique; findings incorporated below | Catch overclaims, port/cutover mistakes, missing legacy ingestion, and source errors |
| Synthesis | Compared MinIO/SeaweedFS/AIStor and Pathway/CocoIndex/current custom pipeline; separated replace-now, conditional and not-now options | Final brief and decision matrix |

## Live SeaweedFS probe detail

Environment: `chrislusf/seaweedfs:4.59` (image digest `sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef`), one all-in-one `weed mini` container, host port `18333` mapped to S3 port `8333`, credentials `probeaccess`/`probesecret`, pre-created bucket `probe-bucket`. A first startup attempt hit a remote disconnect while S3 was still initializing; the container was left running until logs showed `S3 Endpoint:`, then removed and recreated fresh for the clean run below.

```bash
docker run -d --name seaweedfs-probe -p 18333:8333 \
  -e AWS_ACCESS_KEY_ID=probeaccess \
  -e AWS_SECRET_ACCESS_KEY=probesecret \
  -e S3_BUCKET=probe-bucket \
  chrislusf/seaweedfs:4.59
# wait until docker logs show: S3 Endpoint:
```

Repository retrieval venv (`minio` 7.2.20):

```python
import io
from minio import Minio
from minio.error import S3Error
mc = Minio("127.0.0.1:18333", access_key="probeaccess", secret_key="probesecret", secure=False)
print("bucket_exists(probe-bucket) =", mc.bucket_exists("probe-bucket"))
print("bucket_exists(minio-bucket) before =", mc.bucket_exists("minio-bucket"))
mc.make_bucket("minio-bucket")
print("bucket_exists(minio-bucket) after =", mc.bucket_exists("minio-bucket"))
mc.put_object("minio-bucket", "datasets/p/f.csv", io.BytesIO(b"a,b\n1,2\n"), length=8, content_type="text/csv")
resp = mc.get_object("minio-bucket", "datasets/p/f.csv"); print("get_object =", resp.read()); resp.close(); resp.release_conn()
mc.remove_object("minio-bucket", "datasets/p/f.csv")
try:
    mc.get_object("minio-bucket", "missing")
except S3Error as e:
    print("missing get_object S3Error.code =", e.code)
```

Observed:

```text
bucket_exists(probe-bucket) = True
bucket_exists(minio-bucket) before = False
bucket_exists(minio-bucket) after = True
get_object = b'a,b\n1,2\n'
missing get_object S3Error.code = NoSuchKey
```

Repository ingestion venv (`boto3`):

```python
import boto3
s3 = boto3.client("s3", endpoint_url="http://127.0.0.1:18333",
                  aws_access_key_id="probeaccess", aws_secret_access_key="probesecret",
                  region_name="us-east-1")
try:
    s3.head_bucket(Bucket="missing-bucket"); print("head_bucket(missing) = unexpected ok")
except Exception as e:
    print("head_bucket(missing) =", type(e).__name__)
s3.head_bucket(Bucket="probe-bucket"); print("head_bucket(probe-bucket) = ok")
s3.create_bucket(Bucket="boto-bucket"); print("create_bucket(boto-bucket) = ok")
s3.put_object(Bucket="boto-bucket", Key="dir/file.txt", Body=b"hello", Metadata={"source-id": "s1"})
head = s3.head_object(Bucket="boto-bucket", Key="dir/file.txt")
print("head_object metadata =", head.get("Metadata"), "ContentLength =", head.get("ContentLength"))
print("get_object =", s3.get_object(Bucket="boto-bucket", Key="dir/file.txt")["Body"].read())
for i in range(3):
    s3.put_object(Bucket="boto-bucket", Key=f"dir/f{i}.txt", Body=b"x")
keys = []
for page in s3.get_paginator("list_objects_v2").paginate(Bucket="boto-bucket", Prefix="dir/"):
    keys += [o["Key"] for o in page.get("Contents", [])]
print("list_objects_v2(dir/) =", sorted(keys))
for k in ["dir/file.txt", "dir/f0.txt", "dir/f1.txt", "dir/f2.txt"]:
    s3.delete_object(Bucket="boto-bucket", Key=k)
s3.delete_bucket(Bucket="boto-bucket"); print("delete_bucket(boto-bucket) = ok")
```

Observed:

```text
head_bucket(missing) = ClientError
head_bucket(probe-bucket) = ok
create_bucket(boto-bucket) = ok
head_object metadata = {'source-id': 's1'} ContentLength = 5
get_object = b'hello'
list_objects_v2(dir/) = ['dir/f0.txt', 'dir/f1.txt', 'dir/f2.txt', 'dir/file.txt']
delete_bucket(boto-bucket) = ok
```

Not tested in the probe: >1,000-object pagination, negative auth/TLS, multi-node/replication, restart persistence, backup/restore, concurrent writers, multipart/large-object ETag behavior, full ingestion/fanout run, CocoIndex.

## Claim → evidence

| Claim in brief | Evidence | Type |
|---|---|---|
| MinIO repo says no longer maintained; source-only community distribution; AGPLv3 | GitHub repo README `THIS REPOSITORY IS NO LONGER MAINTAINED`, source-only text, license AGPLv3 [W10] | web primary |
| AIStor Free is proprietary, single-node, 10 TiB cap, non-commercial dev/test only, no production/support; OSS→AIStor upgrade is permanent/irreversible | AIStor Free Agreement effective 2026-11-14, sections 1–2 [W27]; MinIO upgrade docs "Considerations" [W28] | web primary |
| Project pins MinIO 2024 image with default root credentials; one bucket per source + dataset-fabric | `docker-compose.yaml:90-101`; `sources.py:322-325`; `design/12-deployment-and-ops.md:190-196` [R1][R5][R15] | repo code |
| Ingestion uses boto3/aioboto3 S3 operations; notification is log-only; watcher polls list; container endpoint is `minio:9000` | `s3_client.py:13-212`; `.env:29`; `pathway_sync.py:256-288` [R2][R3][R9] | repo code |
| Retrieval uses `minio` 7.2.20 Python SDK for `dataset-fabric` | `dataset_storage.py:20-123` [R4]; `uv.lock:1889-1901` [R19]; `rag_shared/config.py:116-125` [R3] | repo code |
| SeaweedFS is Apache-2.0 Go storage with master/volume/filer/S3; `weed mini` all-in-one at 8333; latest 4.59 | SeaweedFS README, 4.59 release, weed-mini wiki [W1][W2][W5] | web primary |
| SeaweedFS S3 supports the repo's bucket/object/ListObjectsV2/metadata surface; boto3 tested; minio-py not in SDK matrix but live probe passed | Amazon-S3-API wiki, SDK compatibility file [W3][W8]; live probe [LT1] | web + measured |
| SeaweedFS partial notifications, no ListenBucketNotification, no bucket replication/SelectObjectContent/Object Lambda | Amazon-S3-API wiki and Supported-vs-MinIO wiki [W3][W4] | web primary |
| SeaweedFS allow-all without creds; each bucket collection ~7 volumes, 30 GB default; adjust volume size/growth; `weed mini` 64 MB–1 GB auto-tune; single master/no default replication | weed-mini wiki; Amazon-S3-API wiki "Many Buckets"; Production Setup [W5][W3][W7] | web primary |
| SeaweedFS backup guide says whole-cluster backup not bulletproof and restore/testing is TODO | Data Backup wiki [W9] | web primary |
| Project docs/scripts use MinIO 9000/9001, `/minio/health/live`, `mc mirror` | `scripts/dev.sh:47,54,149`; `design/12-deployment-and-ops.md:57,119,150,251,262`; `design/13-testing-and-acceptance.md:170` [R15] | repo code/docs |
| No Pathway dependency/import; Airbyte Pathway execution is TODO placeholder; worker/queue/module are live custom orchestration and sync uses NiFi/GDrive | `pyproject.toml:10-34`, `airbyte_connector.py:335-362`, `pathway_worker/main.py:12-48`, `pathway_sync.py:27-139`, `gdrive_sync.py:1-8`, `queue/client.py:85-93`, `docker-compose.yaml:102-110` [R11][R8][R10][R9][R12][R18] | repo code |
| Legacy Pipeline ingestion is a second active path using source-bucket objects and Qdrant `FileIndexer` | `apps/worker/main.py:46-64`; `pipeline_runner.py:22-217`; `sync_runner.py` [R16] | repo code |
| Connector catalog lists Google Drive/S3/Azure; `nifi_sync` routes SFTP/Confluence/local folder/webscraper too | `sources.py:43-49` [R5]; `nifi_sync.py:52,61-105` [R17] | repo code |
| Current fanout writes Qdrant, OpenSearch, Postgres/pgvector, RedisVL; page images to source bucket | `universal_fanout.py:1-13,524-568,1724-1744`; `knowledge_destination_schemas.py:42-108` [R6][R7] | repo code |
| CocoIndex Apache-2.0 Rust/Python incremental `Target=F(Source)`, v1 redesign, embedded LMDB single-machine state, no server, catch-up/live | CocoIndex README, overview, live mode, Plus page [W12][W13][W19][W20] | web primary |
| CocoIndex sources/targets include LocalFS, S3 source-only, GDrive, Postgres, Qdrant, Valkey; no OpenSearch, RedisVL, S3 target, NiFi/Airbyte; custom targets supported | Connectors overview and connector pages [W14][W15][W16][W17][W18]; custom target docs [W26] | web primary |
| CocoIndex Plus: shared Postgres state available; multi-node/sharding/dynamic sources/multiple sources-targets marked on request | Plus page [W20] | web primary |
| CocoIndex target writes are not atomic across targets; Postgres batch commits per statement | CocoIndex Postgres connector docs caution [W18]; Qdrant is a separate backend [W14][W17] | web primary |
| Pathway is BSL 1.1 with single-machine free grant, stream-processing service restriction, Apache change date; optional commercial license | Pathway LICENSE and licensing guide [W23][W24] | web primary |
| Pathway is a streaming/dataflow engine with Airbyte/connectors, broader stateful stream operators | Pathway GitHub/README [W25] | web primary |
| Live probe passed exact boto3 and minio-py operations | Local fresh-container run above [LT1] | measured |

## Review corrections incorporated

| Reviewer/Verifier finding | Action in revised brief |
|---|---|
| Verifier: OSS CocoIndex pilot with two destinations contradicted Plus table "multiple sources and targets: not included/on request" | Pilot changed to two separate single-target OSS apps or confirm multi-target via Plus; §3.1/§3.4 qualified; matrix updated |
| Verifier: "only comments/TODO/worker names" understated live Pathway naming (`pathway_sync_queue`, `pathway_sync.py`, Compose service, scripts, tests) | Added R18; wording now distinguishes no framework dependency from live custom orchestration; cleanup is a coordinated deployment change |
| Verifier: R4 did not pin `minio` 7.2.20 | Added `uv.lock:1889-1901` as R19 and cited alongside R4 |
| Verifier: SFTP/Confluence/local-folder paths not supported by `sources.py` catalog citation | Added `nifi_sync.py:52,61-105` as R17 and corrected wording |
| Verifier: MinIO "no pre-compiled binaries" imprecise | Changed to "source-only distribution with no new pre-compiled releases (legacy binaries remain unmaintained)" |
| Verifier: "no Redis target" omitted Valkey | Changed to "no Redis/RedisVL target (a Valkey target exists, but not RedisVL semantics)" |
| Reviewer: AIStor Free/upgrade alternative omitted | Added AIStor Free license limits (proprietary, single-node, 10 TiB, non-commercial dev/test, no production/support) and permanent/irreversible OSS→AIStor upgrade with sources W27/W28; framed choice as SeaweedFS vs paid AIStor |
| Reviewer: port guidance broke container-to-container calls (`minio:9000` in `.env:29`, `s3_client.py` special case) | Replaced with run SeaweedFS on port 9000 + Compose alias `minio`, or update Compose/host endpoints to `seaweedfs:8333`/`localhost:8333` and update fallback; cited `.env:29` |
| Reviewer: cutover assumed non-existent read-only mode and lacked rollback/restart | Gate 3 now quiesces writers, runs final copy, verifies counts/ETags, switches env, restarts writers, reruns Gate 1, and records rollback/maintenance window |
| Reviewer: missed second active legacy `Pipeline` ingestion path | Added inventory row/Gate 1/R16; scoped CocoIndex evaluation to `universal_fanout` only |
| Reviewer: single-node SPOF/upgrades missing; volume sizing missing ~7 volumes per bucket | Added operational item 7 and volume-multiple risk |
| Reviewer: CocoIndex cross-target inconsistency risk omitted | Added cross-target consistency paragraph and failure-injection pilot bullet, cited W18/R6 |
| Reviewer: matrix contradicted passed smoke test | Matrix now says "Conditional adopt — Gate 0 passed; Gates 1–3 remain" |
| Reviewer: health/docs scope and concrete probe vague | Cited `scripts/dev.sh:47,54,149`, design docs lines, listed SeaweedFS ports, and suggested signed S3 HeadBucket/ListBuckets or documented master status |
| Reviewer: probe evidence not reproducible/fresh; `minio-bucket` existed from previous run | Removed old container, ran a fresh container and script with full commands/raw output; `bucket_exists(minio-bucket) before = False` → `after = True` |
| Reviewer: Plus capabilities overstated as bundled | Wording now says multi-node/sharding/dynamic sources/multiple sources-targets are on request; warns not to assume it solves multi-process architecture without trial/pricing |

## Verification notes

- External pages were read on 2026-12-27; CocoIndex docs self-identify as v1 and warn that v0 APIs are deprecated; CocoIndex releases are rapid (v1.4.1 on 2026-12-23 per release page/agent).
- MinIO repository status was verified from the GitHub repo README and archive state; AIStor Free terms were read directly; OSS→AIStor upgrade permanence was read directly. AIStor Enterprise pricing was not reviewed; no claim is made about its cost.
- The SeaweedFS comparison wiki is explicitly AI-generated from source scanning and a to-do list [W4]; only per-operation status in the S3 API wiki [W3], tested SDK matrix [W8], and live probe [LT1] are treated as compatibility evidence.
- Latest SeaweedFS release checked was 4.59 (2026-12-21) [W2]; SeaweedFS docs mention some notifications as "since 4.60" while 4.59 is current — not relied on by this brief because the repo's notification registration is a no-op.
- The live probe passed on single-node `weed mini`; it does not establish production capacity, durability, multi-node behavior, backup restore, negative-auth behavior, or full ingestion/fanout behavior.
- CocoIndex Plus pricing/contract and multi-node implementation were not tested; the brief treats Plus as a licensed/shared-state option requiring a scoped trial and pricing review.
- No CocoIndex pipeline was run and no benchmark was performed.

## External sources

| Id | URL | Access / role |
|---|---|---|
| W1 | https://github.com/seaweedfs/seaweedfs | accessed 2026-12-27; README/license/architecture/comparison |
| W2 | https://github.com/seaweedfs/seaweedfs/releases/tag/4.59 | accessed 2026-12-27; latest release 4.59 (2026-12-21) |
| W3 | https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API | accessed 2026-12-27; S3 operation table, notifications, bucket/volume notes |
| W4 | https://github.com/seaweedfs/seaweedfs/wiki/Supported-APIs-vs-MinIO | accessed 2026-12-27; AI-generated comparison caveat |
| W5 | https://github.com/seaweedfs/seaweedfs/wiki/Quick-Start-with-weed-mini | accessed 2026-12-27; mini mode, auth, ports, defaults |
| W6 | https://github.com/seaweedfs/seaweedfs/wiki/Docker-Compose-for-S3 | accessed 2026-12-27; S3 config/credentials |
| W7 | https://github.com/seaweedfs/seaweedfs/wiki/Production-Setup | accessed 2026-12-27; multi-component deployment, filer stores |
| W8 | https://github.com/seaweedfs/seaweedfs/blob/master/test/s3/SDK_COMPATIBILITY.md | accessed 2026-12-27; tested SDKs (boto3; no minio-py) |
| W9 | https://github.com/seaweedfs/seaweedfs/wiki/Data-Backup | accessed 2026-12-27; backup/restore caveats |
| W10 | https://github.com/minio/minio | accessed 2026-12-27; archived/no longer maintained, AGPLv3, source-only |
| W27 | https://www.min.io/legal/aistor-free-agreement | accessed 2026-12-27; AIStor Free Tier License terms |
| W28 | https://docs.min.io/aistor/administration/upgrade-aistor-server/open-source-minio/linux | accessed 2026-12-27; OSS→AIStor in-place upgrade permanence |
| W12 | https://github.com/cocoindex-io/cocoindex | accessed 2026-12-27; Apache-2.0/Rust/Python/README |
| W13 | https://cocoindex.io/docs/getting_started/overview.md | accessed 2026-12-27; incremental model, embedded state, no server |
| W14 | https://cocoindex.io/docs/connectors.md | accessed 2026-12-27; source/target catalog |
| W15 | https://cocoindex.io/docs/connectors/google_drive.md | accessed 2026-12-27; Google Drive connector |
| W16 | https://cocoindex.io/docs/connectors/amazon_s3.md | accessed 2026-12-27; S3 source-only connector |
| W17 | https://cocoindex.io/docs/connectors/qdrant.md | accessed 2026-12-27; Qdrant target |
| W18 | https://cocoindex.io/docs/connectors/postgres.md | accessed 2026-12-27; Postgres/pgvector target and batch atomicity caution |
| W19 | https://cocoindex.io/docs/programming_guide/live_mode.md | accessed 2026-12-27; catch-up/live mode |
| W20 | https://cocoindex.io/enterprise/ | accessed 2026-12-27; OSS LMDB vs Plus shared state, on-request capabilities |
| W21 | https://cocoindex.io/comparison/ | accessed 2026-12-27; positioning vs compute frameworks |
| W22 | https://github.com/cocoindex-io/cocoindex/releases | accessed via agent 2026-12-27; v1.4.1/release cadence |
| W23 | https://github.com/pathwaycom/pathway/blob/main/LICENSE.txt | accessed 2026-12-27; BSL 1.1 terms |
| W24 | https://github.com/pathwaycom/pathway/blob/main/docs/2.developers/4.user-guide/10.introduction/65.licensing-guide.md | accessed via agent 2026-12-27; free/paid limits |
| W25 | https://github.com/pathwaycom/pathway | accessed via agent 2026-12-27; streaming/dataflow scope |
| W26 | https://cocoindex.io/docs/advanced_topics/custom_target_connector/ | accessed via agent 2026-12-27; custom target support |

## Repository and live-probe references

| Id | Path / run |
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
| LT1 | Fresh local `chrislusf/seaweedfs:4.59` probe, 2026-12-27; exact commands and raw outputs shown above |
