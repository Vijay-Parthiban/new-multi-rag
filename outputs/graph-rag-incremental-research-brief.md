# Graph RAG and Graph Store for text-only incremental fanout

**Question:** Which commercially free/open-source Graph RAG implementation and Graph Store should `new-multi-rag` add for a text-only Ingestion Profile destination, with incremental graph updates driven by source file additions, edits, and removals in `universal_fanout`, and a Graph RAG retrieval strategy?

**Short answer:** Use **FalkorDB 6.4.0 or a newer tested AGPLv3 release with FalkorDB GraphRAG-SDK 1.9.x** (SDK Apache-2.0; FalkorDB server AGPLv3 option from 6.2.0). Among the shortlisted implementations it is the only one with a first-class heterogeneous `apply_changes(added, modified, deleted)` batch API plus content-hash no-op detection and pending-document cutover lifecycle matching `universal_fanout` [W1][W2][W3][W34]. Its cutover is **crash-aware, not fully atomic across all graph writes**: pending `Document`/chunks roll back or forward, but entities/`RELATES` edges written before the commit marker are not rolled back and need failure/retry tests [W2]. Its published GraphRAG-Bench score is strong but vendor-run and limited; treat it as a pilot hypothesis, not proof [W4][W11].

**License gate:** FalkorDB 6.4.0 is dual-licensed **AGPLv3 or SSPLv1**; pick AGPLv3, which is OSI-approved and permits internal commercial use with copyleft obligations [W6][W8][W34]. Default 6.4 images ship BSD-licensed **Valkey 9.2.2** (and Redis 8.10.5 on `-redis` tags), while bundled RedisGraph/Redis/RediSearch are tri-licensed RSALv2/SSPLv1/AGPLv3; include Valkey and third-party notices in legal review [W9][W37]. GraphRAG-SDK core dependencies include `falkordb[hiredis]`, `gliner`, `torch<2.16`, and `hnswlib`; avoid the `[pdf-fast]` extra unless PyMuPDF is accepted [W39]. **Existing AGPL exposure:** the ingestion backend already depends on `pymupdf>=1.24.0` and imports `fitz` (`pyproject.toml:21`; `page_yielder.py:148`); PyMuPDF is AGPL-3.0 or Artifex commercial [W38][R13]. If counsel rejects AGPLv3, LightRAG (MIT) alone does not make the stack permissive—PyMuPDF must also be replaced.

**Required query strategy:** a Graph Store destination is not a RAG strategy by itself. The Graph RAG query path must also be implemented in retrieval/chat, not deferred as “phase 2” (see §4.3). The current retrieval contract only knows Qdrant/OpenSearch/Postgres; it has no graph destination, no graph strategy, no `graph_name`, and no graph retriever [R12].

**Not recommended:** Microsoft GraphRAG (maintenance mode; `graphrag update` ignores removed documents, which stay indexed/retrievable—issue #2590 open [W18][W19]); Kuzu (archived October 2025 [W27]); plain Neo4j CE + `neo4j-graphrag-python` (official but experimental KG pipeline with no document add/update/delete/orphan lifecycle; you would build the incremental engine [W24]); Graphiti (temporal agent-memory graph; prior hard-delete defects, not an end-to-end document Graph RAG answer layer [W20][W22]).

## 1. Requirements and repository integration seams

| Requirement | Current seam | Implication |
|---|---|---|
| Ingestion Profile destination | `knowledge_destination_schemas.py:43-211`; profile API `ingestion_profiles.py:51-54,85,104,198-227,284-424`; profile copy `knowledge_products.py:392-409` | Add a new id (recommended `graph_falkordb`, not legacy `graph_neo4j`) with derived `graph_name` namespace and config defaults [R1][R2][R3] |
| Text-only category | `IngestionModality` is `TEXT`/`TEXT_IMAGES` (`models.py:57-91`); fanout currently forces `text_images` to Qdrant at `universal_fanout.py:713-718` | Add `modality_modes: ["text"]`; validate effective profile/product state and UI; explicit fanout backstop [R2][R4][R5][R10] |
| Add/update/delete | Ledger `KnowledgeProductFile` (`models.py:571-605`); add/update at `universal_fanout.py:809-984`; changed purge/rewrite at `:827-843`; delete sweep at `:1114-1137`; product purge at `:1189-1216` | Graph writer/purger must be idempotent, raise on failure, clean removed documents, and not mark synced before `finalize()` succeeds [R4][R5] |
| Writer/dispatch | `_WRITERS`/`_PURGERS` at `universal_fanout.py:1724-1742`; dispatch at `:1745-1758`; writer gets `(config, source_id, product_id, file_key, records)` | Add async-capable graph writer/purger; current writer gets chunk records only—no full parsed text, no pre-write hash; fanout deletes temp file before writers at `:883-885` [R4] |
| Text-only config/UI | Visualizer registry has four entries (`visualizers/index.ts:23-53`); profile page enables all options by default (`IngestionProfilesPage.tsx:166-180,255-264,1015-1088`) | Add modality metadata and disable/omit graph when `text_images`; validate PATCH that changes modality without resending destinations [R10] |
| Cleanup semantics | Pause/disable only sets `enabled=false`/`paused` (`knowledge_products.py:1017-1030`); apply-profile purges removed/changed/fingerprint types (`:443-475,924-1014`); product PATCH removes links/destinations without purge (`:869-907`); `DELETE /sources/{id}` removes links and DB cascade removes ledger rows without purger (`sources.py:552-579`, `models.py:590`); `purge_knowledge_product` only purges ledger-synced types [R3][R5][R7] | Pause must remain non-destructive; removal/config changes, source deletion, product source removal, product delete must purge the graph; product delete must drop whole `graph_name` + `graph_name__ontology`, not only ledger entries |
| Failure/retry | `purge_file_from_destinations` swallows exceptions (`universal_fanout.py:1239-1242`); `_purge_for_destination_types` clears synced flags (`knowledge_products.py:473`); `SYNC_LOCK_TTL_SECONDS=900` (`knowledge_sync.py:28`) shorter than extraction runs | Fail closed or persist cleanup marker; add lock heartbeat/TTL; `finalize()` failure must remain retryable [W4] |
| Legacy graph remnants | Old `graph_neo4j` deleted by migration `010_knowledge_products.py:100-101` and SQLite cleanup `session.py:104`; Neo4j 5.15 dependency/profile (`pyproject.toml:23`, compose `:299-310`) | Use new destination id; Neo4j leftovers are not needed for FalkorDB path [R6][R8] |
| Tests/contracts | Four-destination schema test (`tests/test_knowledge_destination_schemas.py:12-70`), e2e hardcoded lists, `shared_contracts/knowledge.py:18` `SinkType` | Update tests, e2e, contracts, frontend engine count/registry [R9][R11] |

## 2. Evaluation of Graph RAG implementations and stores

| Option | License / status | Incremental add/update/delete | Graph store / isolation | Ops and text fit | Verdict |
|---|---|---|---|---|---|
| **FalkorDB GraphRAG-SDK** (SDK 1.9.0 Dec 22 2026; server 6.4.0 Dec 15 2026) | SDK **Apache-2.0** [W1][W29]; server **AGPLv3 or SSPLv1** from 6.2.0 [W6][W8][W34] | `apply_changes(added, modified, deleted)`, `update`, `delete_document`; SHA-256 no-op; orphan entity/edge cleanup; shared entities preserved; chunk extraction cache; pending cutover (entities/edges pre-commit not rolled back); `finalize()` dedups only pending entities [W1][W2][W3] | FalkorDB only; `graph_name` per Knowledge Product; `Document → Chunk → Entity` + `MENTIONED_IN` provenance; fulltext/vector/relationship expansion/multi-path retrieval [W1][W3] | Prose/text-first; default GLiNER local NER + LLM; `LLMExtractor` avoids model load but `torch`/`gliner` packages still install; needs new service [W5] | **Primary recommendation**; requires new service, AGPL/PyMuPDF legal review, 6.4 smoke test, full lifecycle integration |
| **LightRAG** (MIT; stable 1.5.8, RC 1.5.9rc2 Dec 9 2026) | **MIT** [W13][W14]; EMNLP 2025 [W17] | Incremental insert; document delete rebuilds shared entities/relations; batch deletion currently N rebuilds; issue #3659 open, PR #4519 open; #2795 measured ~75x redundant LLM calls on 85-doc batch; PR #4312 added DELETING visibility only [W15][W16][W35][W36] | `PGTableGraphStorage` uses plain Postgres tables (fits existing `pgvector/pgvector:pg16`); `PGGraphStorage` requires Apache AGE custom image; also Neo4j/Memgraph/Mongo/Qdrant; `workspace` isolation; OpenSearch storage deprecated/removed in 2.0 [W13][W14][W15] | Text/PDF/DOCX; REST/Python; server auth off by default; needs own workspace/LLM config | **MIT fallback**, only after PR #4519 is merged/tested and deletion volume fits; not primary today |
| **Graphiti** (Apache-2.0; v1.0.1 Dec 17 2026) | **Apache-2.0** [W20][W21] | Episodes incremental; temporal fact invalidation; hard delete via episode/node/edge APIs. Issue #2034 (closed Oct 19 2026 as open-source limitation) showed 0.30.2/0.31.1 `remove_episode` deleted restated facts, left summaries/invalidations; PR #2025 fixed retention/summary rebuild, not invalidation restoration [W22] | Neo4j 5.26+, FalkorDB, Neptune, Relate; `group_id` tenancy; hybrid semantic/BM25/graph search [W20][W21] | Agent-memory/temporal focus; no built-in document Graph RAG answer/citation layer; needs custom extraction/query; Neo4j upgrade from 5.15 [W20][R8] | **Only if temporal contradiction tracking is required**; pilot deletion/shared entities |
| **Neo4j Community + `neo4j-graphrag-python`** | Python **Apache-2.0 + PSF** [W24]; Neo4j CE **GPLv3**, latest LTS 5.26/current 2026.11; single-instance/one database, multi-db/RBAC/clustering Enterprise [W25] | KG builder writes entities/relations but is experimental and has no document lifecycle; update/delete/orphan cleanup must be custom Cypher; APOC Core required [W24] | Neo4j Community one DB; isolate with `graph_namespace` property/label (not separate DB); built-in vector/fulltext indexes [W25] | Reuse Neo4j container (upgrade 5.15→5.26+), APOC install, JVM footprint; more code to own | **Best fallback if new graph service is prohibited**; higher implementation/verification burden |
| **Microsoft GraphRAG** | **MIT**; largely maintenance mode, no new features/PRs [W18] | `graphrag update` adds docs only; removed docs remain indexed/retrievable, open #2590; caches/backups retain content [W19] | File-based Parquet/LanceDB; batch research pipeline [W18] | Expensive indexing; CLI-centric | **Reject for file-removal requirement** |
| **Apache AGE + Postgres** | **Apache-2.0**; current 1.8.0; PG 11–18 support [W26] | Standard Cypher CRUD; no built-in Graph RAG extraction/retrieval/lifecycle | Multiple graphs inside Postgres; no extra service, custom AGE image [W26] | No native vector/full-text; pair pgvector/OpenSearch; deep traversals weaker; high custom work | **License-conservative storage fallback**, not turnkey Graph RAG |
| **Memgraph** | **BSL 1.1 + Additional Use Grant** (internal production allowed; no DBaaS/competing; Apache-2.0 change date 2030-09-12) [W28] | Cypher, ACID, `MERGE`/`DETACH DELETE`, vector/text search [W33] | In-memory; manual replication in Community; multi-tenancy/HA/index ACL Enterprise [W33] | Not OSI open source until change date | Not shortlisted under “free open source” |
| **SurrealDB** | **BSL 1.1** core (free self-host production, no DBaaS; Apache-2.0 within four years); SDKs Apache/MIT [W30] | ACID, graph edges, vector/FTS; SurrealQL not Cypher | Namespaces/databases; single binary | Not OSI open source until change date; rewrite layer | Not shortlisted |
| **LadybugDB** | **MIT**; active Kuzu successor [W31] | Embedded Cypher/vector/FTS/ACID | Embedded single-writer; no mature shared server | Local experiments only | Not shortlisted for multi-worker fanout |
| **Kuzu** | **MIT**, archived Oct 10 2025, read-only [W27] | Unmaintained | Embedded | Dead upstream | **Reject** |

**Why not existing Neo4j remnants?** They reduce infra work to upgrade the container, but `neo4j-graphrag-python` supplies extraction/retrievers only; its KG pipeline is experimental and we would own the document add/update/delete, shared-entity cleanup, retries, and crash behavior [W24]. GraphRAG-SDK supplies that lifecycle already. Neo4j CE remains a valid fallback when no new service may be added.

## 3. Why FalkorDB GraphRAG-SDK wins for this fanout

1. **Document lifecycle matches the ledger.** Stable document ids, `delete_document()` scoped orphan cleanup, shared entities preserved, stale `RELATES` edges removed, and `apply_changes()` batch ordering (deletes → updates → adds) [W2].
2. **No-op and incremental cost.** Content hash skips byte-identical documents; `cache_unchanged_chunks=True` reuses extraction for unchanged chunks (caveat: ontology/prompt/model changes require full extraction); `finalize()` checks only new entities and follows change size, not graph size [W2][W3].
3. **Per-Product isolation and provenance.** `ConnectionConfig(graph_name=...)` isolates graphs; ontology in `<graph_name>__ontology`; `MENTIONED_IN` links entities to chunks for citations [W1][W3].
4. **Retrieval paths.** Fulltext/vector chunk search, entity name/alias lookup, `MENTIONED_IN` traversal, 2-hop neighbor expansion, relationship vector search, optional text-to-Cypher [W3].

**Benchmark evidence and limits:**

- **Vendor GraphRAG-Bench result is SDK 1.3.0 (Aug 2026), not 1.9.0.** It reports 71.48 overall (Novel 66.09, Medical 76.87) vs vector-RAG-with-rerank 55.39; LightRAG 53.84; HippoRAG2 60.67; MS GraphRAG local 48.05. Competitor figures were copied from the Aug 2026 leaderboard and **not rerun**. The run used non-default `enable_cypher=True` (SDK default false; used in 22% Medical and 29% Novel answers), 1024-dim embeddings (SDK default 256), 512-token chunks, and one graph per corpus document. Judge failures skipped samples: averages over 2,053/2,062 Medical and 1,995/2,009 Novel predictions; Novel has a duplicate question id. Two datasets do not generalize [W4].
- **Directional DB benchmark:** arXiv 2609.23315 (synthetic 1.02M-node graph) recorded FalkorDB at 1.81 ms query geomean but only **18/20 query shapes correct**, so it is **excluded from full-workload comparisons**; among 20/20 systems it reports Corvic AI 2.19 ms, Ladybug 3.97–4.08 ms, Neo4j 6.92 ms. FalkorDB's 0.85 ms point-update result is included and fastest vs Neo4j 7.23 ms. Three of four authors are Corvic AI Research and the paper benchmarks their own Corvic engine; synthetic workload, directional only [W32]. The GraphRAG-Bench paper also warns GraphRAG frequently underperforms vanilla RAG [W11][W12].
- **Indexing cost is LLM/embedding-bound.** Vendor benchmark: ~1.5 h for 510 chunks and ~4 h for ~2,500 chunks on 24 cores with `gpt-4o-mini`, dominated by API extraction [W4]. Default extraction runs local GLiNER NER + LLM verification/relations; `LLMExtractor` avoids local model loading but more LLM calls [W5]. Run project-corpus evaluation and cost/latency measurement before enabling.

**FalkorDB version/compatibility caveats:**

- Use **6.4.0+ tested AGPLv3 release**, not 6.2.1. 6.2.1 still listed known wrong-aggregate/crash bugs (#3375 etc.); 6.4.0 (Dec 15 2026) fixes grouped aggregates/`avg()` crash, adds MVCC range index, loads 6.2 RDB v20, and ships Valkey 9.2.2/Redis 8.10.5 [W7][W34].
- GraphRAG-SDK quickstart still pins `falkordb/falkordb:v4.22.2` (pre-AGPLv3, SSPL-only) [W1][W6]. Compatibility baseline is FalkorDB ≥4.20. PR #493 (merged Dec 10 2026) keeps normal PR CI pinned to `v4.22.2`/`6.0.2`, adds nightly/manual 6.2.1/edge runs, and fixed a vector-index test race; it does **not** test 6.4.0 [W10]. Smoke-test SDK 1.9.0 against 6.4.0 before pinning.
- Single write queries are atomic; multi-query updates rely on the SDK's pending state machine, not general multi-query ACID. Pre-commit entities/`RELATES` edges are not rolled back by the cutover [W2]. FalkorDB is in-memory plus RDB/AOF persistence; size RAM and test backup/restore.

## 4. Recommended repository implementation

### 4.1 Destination contract, service, and license

- **Destination id:** `graph_falkordb` (new id; old `graph_neo4j` cleanup/migration untouched) [R6].
- **Catalogue/config:** name “Graph Store (FalkorDB GraphRAG)”, category “Graph RAG”, `namespace_fields: ["graph_name"]`, `modality_modes: ["text"]`. Fields: `extraction_model` (chat), `embedding_model` (embedding), `extraction_mode` (`ner_llm` default / `llm_only`), `enable_cypher` (bool default false), `ontology` (JSON/YAML optional), `dedup_judge_model` (chat; **do not default extraction/judge to the cheap summary model**; SDK docs warn weak judges cause wrong merges), chunk settings inherited from profile.
- **Connection env only:** add `falkordb_host`, `falkordb_port`, auth; never expose connection fields in profile config (schema test bans them) [R9].
- **Immutable namespace:** use per-Knowledge-Product `graph_name`, e.g. `kp_{product_id.hex[:16]}`, not a slug derived from mutable product name. Existing `product_store_names()` derives from `slug`+id8; rename + destination PATCH can change it and orphan the old graph (`knowledge_products.py:343-370,846-907`) [R3]. If matching existing `kp_<slug>_<id8>`, persist the initial name and never recompute; add rename test. There is no tenant/org column—do not claim per-tenant isolation.
- **New FalkorDB service/packaging:** add `falkordb` service with persistent volume, healthcheck, and `depends_on` for API/worker; use `falkordb:6379` inside Compose and optional host port `6380:6379` for debugging (existing Redis uses 6379). Pin `falkordb/falkordb:6.4.0` or later smoke-tested AGPLv3 image; include license/third-party/Valkey notices [W6][W8][W9][W34][W37]. Add `graphrag-sdk[litellm]` and `falkordb` dependencies; avoid `[pdf-fast]` unless PyMuPDF is accepted [W39][W38]. Because API hosts pollers too (`apps/api/main.py:38`) and only worker mounts `hf-cache` (`docker-compose.yaml:75`), either mount `hf-cache` in API or pre-bake `urchade/gliner_medium-v2.1`; add `build-essential`/C++ toolchain or an `hnswlib` wheel in the Dockerfile (`python:3.11-slim` + `pip install -e .`); `LLMExtractor` avoids model loading but `torch`/`gliner` packages still install [R14].
- **Text-only gate:** reject enabled `graph_falkordb` when effective modality is `text_images` in profile create/update (including PATCH that changes only modality), product create/update/apply; add `modality_modes` to frontend option types and hide/disable/omit (or send `enabled:false`) in profile and KnowledgeProduct modals; keep fanout explicit backstop [R2][R4][R10].

### 4.2 Purge, invalidation, fanout, and failure contract

- **Purge semantics:** ordinary pause/disable is non-destructive (`enabled=false`, `status=paused`) and must not delete graph data [R3]. Purge must run when:
  1. product is deleted: drop whole `graph_name` and `graph_name__ontology` graphs, not only ledger-synced files (`purge_knowledge_product` misses partial graph writes);
  2. `DELETE /sources/{id}`: purge each affected product file graph before deleting KP links (current path deletes links and DB cascade removes ledger rows without purger [R7][R5]);
  3. product PATCH removes `source_ids` or removes/config-changes a destination (`knowledge_products.py:869-907`); apply-profile removes/changes types; pipeline fingerprint changes purge all destinations [R3];
  4. graph config changes (`ontology`, extraction/embedding models, `extraction_mode`, `enable_cypher`, chunking) invalidate existing graph; use `update(force=True, cache_unchanged_chunks=False)` or drop/rebuild; `_pipeline_fingerprint` currently ignores destination config [R3].
- **Fail closed:** `purge_file_from_destinations` catches all exceptions (`universal_fanout.py:1239-1242`) while `_purge_for_destination_types` clears synced flags; do not swallow graph purge/delete errors. Persist a cleanup/pending marker or fail the operation so retries cannot lose graph deletion.
- **Fanout API mapping:** GraphRAG-SDK `apply_changes(added, modified, deleted)` accepts **file paths** for added/modified and **document ids** for deleted, not in-memory text [W2]. Either call per-file `ingest(text=..., document_id=...)`, `update(text=..., document_id=...)`, `delete_document(...)` (these raise), or write parsed text to temp files kept until the writer finishes and call `apply_changes` once per tick, checking every `BatchEntry.is_success` and raising on failures. Do not rely on the existing temp file—fanout unlinks it at `universal_fanout.py:883-885` before writers.
- **Hash/document id:** fanout's `content_hash` is SHA-256 of raw file bytes, computed after destination calls (`universal_fanout.py:979,1089`); SDK hashes loaded text [W3]. Do not pass the raw-byte hash as SDK content hash—let SDK hash parsed text or compute parsed-text hash before dispatch. Use an opaque stable `document_id = f"{source_id}:{sha256(file_key.encode()).hexdigest()}"`; raw file keys can contain `__pending__`, which SDK rejects. Persist original `file_key`/`source_id` on Document metadata and page/chunk provenance in `TextChunk.metadata`; test a file named `__pending__report.txt`.
- **Finalize and ledger:** `finalize()` is mandatory (entity dedup, relation embeddings, indexes). Do not mark `graph_falkordb` synced before it succeeds. Because `destinations_synced` is per-file, either call `finalize()` in the writer per file or defer graph ledger marking and persist a pending-finalize flag until tick-end finalize succeeds; a failed finalize must retry next tick even when no file changed [R4][W2][W3].
- **Lock and concurrency:** `SYNC_LOCK_TTL_SECONDS=900` (`knowledge_sync.py:28`) is shorter than 1.5–4 h extraction runs; add heartbeat/renewal or a TTL covering the batch [R14][W4]. Keep `update_concurrency=1` for orphan-cleanup correctness; preserve per-product serialization [W2].
- **Inspect/test-connection:** add a real FalkorDB/SDK connectivity check (ping/version/auth), not schema-only success; expose graph stats/counts in inspect and add a `graph_falkordb` visualizer registry entry [R3][R10].
- **Tests:** text-only profile/PATCH/product/UI; immutable graph name across rename; pause/resume retains data; product delete drops both graphs; source delete/product source removal/destination removal/config change purge; config invalidation; partial graph purge failure retry; update/delete shared-entity correctness; crash/interrupted update; finalize failure retry; lock expiry > extraction; `__pending__` file key; `test-connection` failure.

### 4.3 Required Graph RAG query strategy

The destination is only indexing. The required retrieval work is:

- Add `graph_falkordb` to `KpDestination`, a graph value to `KpStrategy`, and `graph_name` to `KpStores`; update `rag_core/assistant.py` (`STRATEGY_LABELS`, `STRATEGY_DESTINATION`, `RETRIEVAL_STRATEGIES`, `RETRIEVAL_DESTINATIONS`, `strategies_for_product`, `stores_for_product`, `resolve_strategy`), `retrieval_core/kp_retriever.py`, `rag-api/routes/assistants.py`, `evaluate.py`, `eval-worker/tasks.py:211-219` (currently builds `KpStores` only when Qdrant/OpenSearch exists), frontend `api.ts:425-510`, and `PipelinesPage.tsx` [R12].
- Either add GraphRAG-SDK/FalkorDB settings to retrieval or expose an authenticated ingestion graph-retrieval endpoint; retrieval maps product/pipeline to `graph_name` and runs `MultiPathRetrieval` or SDK `completion`.
- Map `MultiPathRetrieval` passages **plus** `retriever_result.metadata["provenance"]["chunks"]` to `RerankedChunk`; do not assume one result item per `MENTIONED_IN` edge. Preserve source chunk/page provenance for chat citations.
- Benchmark graph strategy against existing hybrid/Qdrant on project golden sets before defaulting.

## 5. When to choose alternatives

- **LightRAG (MIT)** only if AGPL/PyMuPDF is unacceptable (and you replace PyMuPDF), use `PGTableGraphStorage` with existing pgvector Postgres (plain tables; avoid `PGGraphStorage` unless custom AGE image), and only after LightRAG PR #4519 deferred batch rebuild is merged and tested; its OpenSearch backend is deprecated for 2.0 [W13][W14][W15][W16][W35][W36][W38].
- **Neo4j CE 5.26 LTS/current + `neo4j-graphrag-python`** if a new graph service is prohibited and you accept implementing document lifecycle/APOC/orphan cleanup yourself [W24][W25].
- **Memgraph/SurrealDB** only after legal accepts BSL terms [W28][W30][W33]; **LadybugDB** only for embedded single-writer experiments [W31]; **Graphiti** only if temporal fact invalidation is a separate requirement and deletion/shared-entity behavior is piloted on v1.0.1 [W20][W21][W22]; **AGE** only as a permissive storage fallback with custom Graph RAG [W26].
- **Reject** Microsoft GraphRAG for removal workflows [W18][W19], Kuzu for new work [W27].

## 6. Sources

| Id | Source URL | Role |
|---|---|---|
| W1 | https://github.com/FalkorDB/GraphRAG-SDK | SDK Apache-2.0, README, quickstart, features |
| W2 | https://github.com/FalkorDB/GraphRAG-SDK/blob/main/docs/incremental-updates.mdx | update/delete/apply_changes, content hash, cutover caveats, concurrency |
| W3 | https://docs.falkordb.com/graphrag/architecture | pipeline, schema, provenance, retrieval |
| W4 | https://docs.falkordb.com/graphrag/graphrag-accuracy-benchmark | vendor benchmark details/limitations |
| W5 | https://docs.falkordb.com/graphrag/extraction | GLiNER/LLM extraction, LLMExtractor |
| W6 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.2.0 | AGPLv3/SSPLv1 dual license from 6.2.0 |
| W7 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.2.1 | 6.2.1 fixes and remaining known issues |
| W8 | https://docs.falkordb.com/references/license | AGPLv3/SSPLv1 licensing FAQ |
| W9 | https://docs.falkordb.com/design/third-party | third-party licenses (RedisGraph/Redis/RediSearch etc.) |
| W10 | https://github.com/FalkorDB/GraphRAG-SDK/pull/493 | CI pins/nightly 6.2.1/edge, test race fix |
| W11 | https://arxiv.org/abs/2506.05690 | GraphRAG-Bench paper |
| W12 | https://graphrag-bench.github.io/ | benchmark site/tasks |
| W13 | https://github.com/HKUDS/LightRAG | MIT repo/features |
| W14 | https://github.com/HKUDS/LightRAG/releases/tag/v1.5.9rc2 | release status, OpenSearch deprecation |
| W15 | https://github.com/HKUDS/LightRAG/blob/main/docs/ProgramingWithCore.md | storage backends, workspace, delete APIs |
| W16 | https://github.com/HKUDS/LightRAG/issues/3659 | open deferred batch delete RFC; references #2795 |
| W17 | https://arxiv.org/abs/2410.05779 | LightRAG paper |
| W18 | https://github.com/microsoft/graphrag | MIT, maintenance-mode/cost warning |
| W19 | https://github.com/microsoft/graphrag/issues/2590 | removed docs remain indexed after update |
| W20 | https://github.com/getzep/graphiti | Apache-2.0 temporal graph/backends |
| W21 | https://github.com/getzep/graphiti/releases/tag/v1.0.1 | Graphiti 1.0.1 release |
| W22 | https://github.com/getzep/graphiti/issues/2034 | `remove_episode` deletion defects/history |
| W23 | https://arxiv.org/abs/2501.13956 | Zep/Graphiti paper (vendor stack) |
| W24 | https://github.com/neo4j/neo4j-graphrag-python | Apache/PSF package, experimental pipeline/APOC |
| W25 | https://neo4j.com/docs/operations-manual/current/introduction/ | CE GPLv3 single-instance/one DB vs EE |
| W26 | https://github.com/apache/age | Apache-2.0 AGE extension |
| W27 | https://github.com/kuzudb/kuzu | archived Oct 10 2025 |
| W28 | https://github.com/memgraph/memgraph/blob/master/licenses/BSL.txt | Memgraph BSL/Additional Use Grant |
| W29 | https://github.com/FalkorDB/GraphRAG-SDK/releases | SDK v1.9.0/release cadence |
| W30 | https://surrealdb.com/license | SurrealDB BSL core terms |
| W31 | https://github.com/LadybugDB/ladybug | MIT embedded graph DB |
| W32 | https://arxiv.org/abs/2609.23315 | synthetic graph DB benchmark (18/20 correctness caveat) |
| W33 | https://memgraph.com/docs/database/getting-started/community-and-enterprise | Memgraph Community/Enterprise split |
| W34 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.4.0 | latest 6.4.0 fixes, MVCC/range index, Valkey 9.2.2 |
| W35 | https://github.com/HKUDS/LightRAG/issues/2795 | measured ~75x redundant batch-delete rebuilds |
| W36 | https://github.com/HKUDS/LightRAG/pull/4519 | open deferred batch-delete rebuild PR |
| W37 | https://docs.falkordb.com/operations/redis-and-valkey | BSD Valkey vs Redis image licenses/persistence |
| W38 | https://pypi.org/project/PyMuPDF/ | PyMuPDF AGPL-3.0/commercial dual license |
| W39 | https://pypi.org/project/graphrag-sdk/ | SDK dependency/extras metadata (`falkordb`, `gliner`, `torch`, `hnswlib`; `pdf-fast`) |

**Repository references:** R1 `rag-ingestion-manager/backend/apps/api/routes/knowledge_destination_schemas.py:43-211`; R2 `apps/api/routes/ingestion_profiles.py:51-54,85,104,198-227,284-424`; R3 `apps/api/routes/knowledge_products.py:163-195,301-475,505-507,665-733,836-1030,1094-1139,1142-1470`; R4 `src/ingestion_service/core/universal_fanout.py:1-13,152-191,495-500,586-590,713-718,809-984,1038-1137,1189-1243,1724-1758`; R5 `src/shared/db/models.py:57-91,545-708`; R6 `src/shared/db/session.py:104`, `alembic/versions/010_knowledge_products.py:100-101`, `scripts/purge_neo4j_legacy.py`; R7 `apps/api/routes/sources.py:552-579,1034-1066`; R8 `pyproject.toml:23`, `docker-compose.yaml:299-310`; R9 `tests/test_knowledge_destination_schemas.py:12-70`, e2e scripts; R10 `frontend/src/pages/IngestionProfilesPage.tsx:166-180,255-264,1015-1088`, `frontend/src/components/visualizers/index.ts:23-53`; R11 `shared-contracts/shared_contracts/knowledge.py:18`; R12 `rag-retrieval-chat-manager/backend/libs/rag-core/src/rag_core/assistant.py`, `libs/retrieval-core/src/retrieval_core/kp_retriever.py`, `apps/rag-api/src/rag_api/routes/assistants.py`, `evaluate.py`, `apps/eval-worker/src/eval_worker/tasks.py:211-219`, `frontend/src/api.ts:425-510`, `PipelinesPage.tsx`; R13 `rag-ingestion-manager/backend/pyproject.toml:21`, `src/ingestion_service/core/page_yielder.py:148`; R14 `src/ingestion_service/core/knowledge_sync.py:28`, `docker-compose.yaml:35-80`, `apps/api/main.py:38`, `Dockerfile`, `src/shared/db/models.py:590`.
