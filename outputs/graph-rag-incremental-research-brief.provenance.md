# Provenance — graph-rag-incremental-research-brief.md

Produced **2026-12-27** for the question: *Which commercially free open-source Graph RAG implementation and Graph Store should `new-multi-rag` add for a text-only Ingestion Profile destination with incremental file add/update/delete in `universal_fanout`, and a Graph RAG retrieval strategy?*

## Evidence-gathering steps

| Step | Action | Used for |
|---|---|---|
| Repo inventory | `rg`/read across ingestion destination catalogue, profiles, knowledge products, `universal_fanout.py`, DB models, sources routes, settings/compose/Dockerfile, locks, tests/e2e, shared contracts, frontend profiles/visualizers, and retrieval contracts | Exact integration seams, text-only gate, ledger/purge/lock behavior, missing query strategy |
| Web search | Queries for Graph RAG frameworks, incremental deletion, graph store licenses, GraphRAG-Bench, GraphRAG-SDK/LightRAG/Graphiti issues | Locate primary repos/docs/issues |
| Primary-page reading | FalkorDB GraphRAG-SDK README, incremental updates, architecture, extraction, benchmark docs, releases, PR #493; FalkorDB 6.2.0/6.2.1/6.4.0 releases, licensing, third-party, Redis/Valkey docs; LightRAG README, releases, ProgrammingWithCore, issues #3659/#2795, PR #4519, paper; Microsoft GraphRAG README/issue #2590; Graphiti README, v1.0.1, issue #2034, paper; Neo4j GraphRAG README/license, Neo4j operations intro; Apache AGE, Kuzu, LadybugDB, Memgraph BSL/docs, SurrealDB license, PyMuPDF PyPI; GraphRAG-Bench paper/site; arXiv 2609.23315 abstract | Verify licenses, lifecycle, maintenance, compatibility, benchmarks, claims |
| Research agents | `ResearchGraphRAGFrameworks`, `ResearchGraphStores`, `ResearchRepoIntegration` read-only scouts | Cross-check frameworks/stores and repo seam map |
| Review agents | `Verifier-2` and `Reviewer-2` source/claim verification and engineering critique; corrections incorporated below | Fix overclaims, stale version pin, lifecycle/purge/license/retrieval gaps |
| Synthesis | Compared incremental deletion correctness, license constraints, repo seams, query strategy, cost/latency | Final brief and recommendation |

## Claim → evidence

| Claim in brief | Evidence | Type |
|---|---|---|
| GraphRAG-SDK 1.9.0 (Dec 22 2026), Apache-2.0; core deps include `falkordb[hiredis]`, `gliner`, `torch<2.16`, `hnswlib`; `pdf-fast` adds PyMuPDF | `[W1]` repo; `[W29]` releases; `[W39]` PyPI metadata; reviewer cross-check | web primary |
| GraphRAG-SDK `apply_changes`/`update`/`delete_document`; content-hash skip; orphan cleanup; shared entities preserved; chunk cache; finalize dedup; `update_concurrency=1`; pre-commit entities/edges not rolled back | `[W2]` incremental-updates docs; `[W3]` architecture docs | web primary |
| GraphRAG-SDK `apply_changes` accepts file paths for added/modified and ids for deleted, not in-memory text; `ingest`/`update` accept text; `finalize()` creates indexes/dedup/summaries | `[W2]`; `[W3]`; reviewer verified docs | web primary |
| GraphRAG-SDK quickstart pins `falkordb/falkordb:v4.22.2`; compatibility baseline >=4.20; normal PR CI pinned 4.22.2/6.0.2; PR #493 adds nightly/manual 6.2.1/edge and fixes vector-index test race; 6.4.0 not tested there | `[W1]`; `[W10]` PR #493 | web primary |
| FalkorDB 6.4.0 latest Dec 15 2026; fixes grouped aggregate/avg crash, MVCC range index, Valkey 9.2.2/Redis 8.10.5, loads 6.2 RDB v20; 6.2.1 has remaining known bugs | `[W7]` v6.2.1 release known issues; `[W34]` v6.4.0 release | web primary |
| FalkorDB dual AGPLv3/SSPLv1 from 6.2.0; pre-6.2 SSPL only; internal commercial use allowed subject to obligations; default images ship BSD Valkey, `-redis` tags Redis 8.10.x; third-party RedisGraph/Redis/RediSearch tri-licensed | `[W6]` v6.2.0; `[W8]` license FAQ; `[W9]` third-party; `[W37]` Redis/Valkey docs | web primary |
| Existing ingestion backend depends/imports PyMuPDF (AGPL-3.0 or commercial) | `R13` (`pyproject.toml:21`; `page_yielder.py:148`); `[W38]` PyPI metadata | repo + web primary |
| GraphRAG-SDK vendor benchmark 71.48 vs 55.39 vector RAG: SDK 1.3.0, `enable_cypher=True` (default false; 22% Medical/29% Novel answers), 1024-dim (default 256), 512-token chunks, one graph per corpus doc; competitor numbers copied not rerun; averages over 2,053/2,062 Medical and 1,995/2,009 Novel due skipped judge failures; Novel duplicate question; limitations stated | `[W4]` accuracy benchmark docs | web vendor |
| arXiv 2609.23315: FalkorDB raw 1.81ms query geomean but 18/20 shapes correct → excluded from full-workload comparisons; Corvic 2.19ms among 20/20; Ladybug 3.97–4.08ms; Neo4j 6.92ms; FalkorDB point update 0.85ms vs Neo4j 7.23ms; three of four authors Corvic-affiliated; synthetic | `[W32]` paper/HTML; reviewer/verifier checked 5.1, 7, A.1 | web paper + review |
| GraphRAG-Bench authors warn GraphRAG frequently underperforms vanilla RAG; benchmark tasks | `[W11]` arXiv abstract; `[W12]` site | web paper/site |
| FalkorDB vendor indexing time ~1.5h/510 chunks and ~4h/2500 chunks on 24 cores with gpt-4o-mini; API-extraction-bound | `[W4]` benchmark docs | web vendor |
| FalkorDB default extraction GLiNER local NER + LLM verification/relations; LLMExtractor alternative | `[W5]` extraction docs | web primary |
| LightRAG MIT; stable 1.5.8/RC 1.5.9rc2 Dec 9 2026; EMNLP 2025; `PGTableGraphStorage` plain tables vs `PGGraphStorage` needs AGE; OpenSearch storage deprecated for 2.0; workspace isolation | `[W13]` repo; `[W14]` release notes; `[W15]` docs; `[W17]` paper; reviewer verified PG backend distinction | web primary |
| LightRAG batch deletion N rebuilds; #2795 measured 1,593 vs ~21 LLM summary calls (~75x) on 85-doc batch; #2795 marked duplicate of #3659; #3659 open RFC; PR #4519 open deferred rebuild; PR #4312 merged DELETING visibility only | `[W16]` issue #3659; `[W35]` issue #2795; `[W36]` PR #4519 | web issues/PRs |
| Microsoft GraphRAG MIT maintenance mode; `graphrag update` ignores removed docs; removed docs/text units/entities/communities remain retrievable; caches/backups retain content; #2590 open | `[W18]` repo README; `[W19]` issue #2590 | web primary/issue |
| Graphiti Apache-2.0 v1.0.1 Dec 17 2026; temporal graph; Neo4j 5.26+/FalkorDB/Neptune/Relate; #2034 closed Oct 19 2026 as open-source limitation, 0.30.2/0.31.1 removed restated facts/left summaries/invalidations; PR #2025 fixed fact retention/summary rebuild, not invalidation restoration; Zep paper eval on Zep/Konig stack | `[W20]`; `[W21]`; `[W22]`; `[W23]` | web primary/issue/paper |
| Neo4j GraphRAG Python Apache-2.0+PSF; pipeline experimental; APOC Core required; Neo4j CE GPLv3 single-instance/one DB; latest LTS 5.26/current 2026.11; multi-db/clustering/RBAC Enterprise | `[W24]` repo/license; `[W25]` Neo4j operations intro | web primary |
| Apache AGE 1.8.0 Apache-2.0; Kuzu archived Oct 10 2025; LadybugDB MIT active Kuzu successor; Memgraph BSL + Additional Use Grant/change 2030 with Enterprise multi-tenancy/HA/index ACL; SurrealDB BSL core license | `[W26]`; `[W27]`; `[W31]`; `[W28]`; `[W33]`; `[W30]` | web primary |
| Repo integration seams, text-only gate, purge/pause/source/product PATCH behavior, legacy `graph_neo4j` cleanup, lock TTL 900, retrieval contract lacks graph, packaging/hf-cache gaps | `R1`–`R14` | repo code/docs |

## Review corrections incorporated

| Verifier/Reviewer finding | Action in final brief |
|---|---|
| W32 benchmark misquoted (FalkorDB excluded for only 18/20 correct; Corvic 2.19ms fastest among 20/20; three authors Corvic-affiliated) | Corrected §3 benchmark paragraph and provenance |
| FalkorDB pin 6.2.1 stale/has known crash/aggregate bugs; latest 6.4.0 | Switched recommendation to 6.4.0 or later tested AGPLv3; noted 6.2.1 known issues and 6.4.0 fixes/MVCC; noted PR #493 does not test 6.4.0 |
| SDK crash-safety overclaimed | Changed to crash-aware pending cutover; pre-commit entities/`RELATES` not rolled back; added failure test requirement |
| "Only lifecycle API" contradicted LightRAG/Graphiti | Narrowed to "only shortlisted heterogeneous `apply_changes` batch + content-hash + pending cutover" |
| Vendor benchmark caveats incomplete | Added SDK 1.3.0, non-default `enable_cypher`, 1024-dim, 512-token chunks, one graph/doc, skipped judge samples, duplicate question, competitors not rerun |
| PR #493 CI scope overstated | Clarified normal CI pinned 4.22.2/6.0.2, nightly/manual 6.2.1/edge, not 6.4.0 |
| License list missed default BSD Valkey and PyMuPDF existing AGPL exposure | Added Valkey/Redis tags and notices; added PyMuPDF AGPL/commercial at `pyproject.toml:21`/`page_yielder.py:148`; noted `[pdf-fast]` and SDK core deps |
| Source unlink/product PATCH purge descriptions wrong | Corrected to `DELETE /sources/{id}` + DB cascade and product PATCH source_ids/destination removal/config changes; noted no purger; product delete must drop whole graph/ontology; pause non-destructive |
| `document_id`/hash/temp-file/apply_changes semantics | Opaque stable sha256 doc id, reject `__pending__` testing, parsed-text hash not raw-byte hash, per-file text primitives or temp files for `apply_changes`, fanout temp file deleted before writers |
| `finalize()` and ledger/lock TTL gaps | Added mandatory finalize before synced, pending-finalize flag/retry, lock heartbeat vs 900s TTL, concurrency 1 |
| Config invalidation/purge fail-closed missing | Added invalidation on ontology/model/extraction_mode/enable_cypher/chunking; force rebuild; fail-closed/pending marker; don't swallow purge errors |
| Graph RAG query strategy deferred | Added required §4.3 with retrieval contract changes (`KpDestination`, `KpStrategy`, `KpStores`, assistant/retriever/eval/frontend), provenance mapping, not one result per mention |
| Deployment packaging gaps | Added FalkorDB service health/depends_on, 6380 optional host port, hf-cache on API or pre-bake GLiNER, build-essential/hnswlib, LLMExtractor package caveat, explicit extraction/judge models not summary model |
| `graph_name` per tenant vs KP and mutable slug rename risk | Changed to per Knowledge Product; recommend immutable graph name/persisted initial name; rename test; tenant prefix only if needed |
| LightRAG attribution/status/backend details | Specified #2795 measured 75x, #3659 open RFC, PR #4519 open, PR #4312 DELETING only; PGTableGraphStorage plain tables vs AGE requirement; OpenSearch deprecation |
| Graphiti #2034 closure nuance | Corrected: closed Oct 19 2026 as open-source limitation; PR #2025 fixed fact retention/summary rebuild but not invalidation restoration; still pilot v1.0.1 |
| test-connection/real inspect, UI text-only disable/omit, effective PATCH validation | Added concrete requirements and tests |

## Verification notes

- No live FalkorDB 6.4.0/GraphRAG-SDK/PyMuPDF/LightRAG implementation test, benchmark, migration, or code change was run in this research. Findings come from primary docs, repo code, and review agents.
- Compatibility of GraphRAG-SDK 1.9.0 with FalkorDB 6.4.0 is **unverified**; PR #493 covers 6.2.1/edge, not 6.4.0. Smoke-test 6.4.0 before pinning.
- Vendor benchmark is SDK 1.3.0 not 1.9.0 and uses non-default settings; synthetic database benchmark is Corvic-affiliated and excludes FalkorDB from full-workload correctness comparisons. Treat both as directional.
- FalkorDB 6.4.0 license/third-party notices and PyMuPDF AGPL/commercial obligations require legal review; AIStor/AGPL fallback assumptions are not legal advice.
- GraphRAG-Bench official leaderboard table is dynamically loaded; brief uses paper/site and vendor-published table with explicit caveats.
- Current date: 2026-12-27; release versions may change after this research.

## External sources

| Id | URL | Access / role |
|---|---|---|
| W1 | https://github.com/FalkorDB/GraphRAG-SDK | SDK README/features/license/quickstart |
| W2 | https://github.com/FalkorDB/GraphRAG-SDK/blob/main/docs/incremental-updates.mdx | incremental API/delete/cutover caveats |
| W3 | https://docs.falkordb.com/graphrag/architecture | pipeline/schema/storage/retrieval |
| W4 | https://docs.falkordb.com/graphrag/graphrag-accuracy-benchmark | vendor benchmark details/limitations |
| W5 | https://docs.falkordb.com/graphrag/extraction | extraction strategies/GLiNER/LLM |
| W6 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.2.0 | dual license/Valkey/upgrade |
| W7 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.2.1 | 6.2.1 fixes/known issues |
| W8 | https://docs.falkordb.com/references/license | AGPLv3/SSPLv1 terms |
| W9 | https://docs.falkordb.com/design/third-party | third-party licenses |
| W10 | https://github.com/FalkorDB/GraphRAG-SDK/pull/493 | CI matrix/test race |
| W11 | https://arxiv.org/abs/2506.05690 | GraphRAG-Bench paper |
| W12 | https://graphrag-bench.github.io/ | benchmark site/tasks |
| W13 | https://github.com/HKUDS/LightRAG | LightRAG repo/MIT |
| W14 | https://github.com/HKUDS/LightRAG/releases/tag/v1.5.9rc2 | release/OpenSearch deprecation |
| W15 | https://github.com/HKUDS/LightRAG/blob/main/docs/ProgramingWithCore.md | backends/delete/config |
| W16 | https://github.com/HKUDS/LightRAG/issues/3659 | deferred batch delete RFC |
| W17 | https://arxiv.org/abs/2410.05779 | LightRAG paper |
| W18 | https://github.com/microsoft/graphrag | maintenance mode/cost warning |
| W19 | https://github.com/microsoft/graphrag/issues/2590 | removed docs retained |
| W20 | https://github.com/getzep/graphiti | Graphiti README/license/backends |
| W21 | https://github.com/getzep/graphiti/releases/tag/v1.0.1 | Graphiti 1.0.1 |
| W22 | https://github.com/getzep/graphiti/issues/2034 | remove_episode issues |
| W23 | https://arxiv.org/abs/2501.13956 | Zep/Graphiti paper |
| W24 | https://github.com/neo4j/neo4j-graphrag-python | official GraphRAG package/experimental/APOC |
| W25 | https://neo4j.com/docs/operations-manual/current/introduction/ | Neo4j editions/features |
| W26 | https://github.com/apache/age | Apache AGE repo |
| W27 | https://github.com/kuzudb/kuzu | archived Kuzu repo |
| W28 | https://github.com/memgraph/memgraph/blob/master/licenses/BSL.txt | Memgraph BSL |
| W29 | https://github.com/FalkorDB/GraphRAG-SDK/releases | SDK v1.9.0/releases |
| W30 | https://surrealdb.com/license | SurrealDB license |
| W31 | https://github.com/LadybugDB/ladybug | LadybugDB MIT repo |
| W32 | https://arxiv.org/abs/2609.23315 | synthetic DB benchmark |
| W33 | https://memgraph.com/docs/database/getting-started/community-and-enterprise | Memgraph Community/Enterprise split |
| W34 | https://github.com/FalkorDB/FalkorDB/releases/tag/v6.4.0 | FalkorDB 6.4.0 release |
| W35 | https://github.com/HKUDS/LightRAG/issues/2795 | measured batch-delete rebuild overhead |
| W36 | https://github.com/HKUDS/LightRAG/pull/4519 | open deferred batch-delete PR |
| W37 | https://docs.falkordb.com/operations/redis-and-valkey | Valkey/Redis image licensing |
| W38 | https://pypi.org/project/PyMuPDF/ | PyMuPDF AGPL-3.0/commercial license |
| W39 | https://pypi.org/project/graphrag-sdk/ | GraphRAG-SDK dependencies/extras |

## Repository references

| Id | Path / notes |
|---|---|
| R1 | `rag-ingestion-manager/backend/apps/api/routes/knowledge_destination_schemas.py:43-211` |
| R2 | `rag-ingestion-manager/backend/apps/api/routes/ingestion_profiles.py:51-54,85,104,198-227,284-424` |
| R3 | `rag-ingestion-manager/backend/apps/api/routes/knowledge_products.py:163-195,301-475,505-507,665-733,836-1030,1094-1139,1142-1470` |
| R4 | `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py:1-13,152-191,495-500,586-590,713-718,809-984,1038-1137,1189-1243,1724-1758` |
| R5 | `rag-ingestion-manager/backend/src/shared/db/models.py:57-91,545-708` (`:590` FK cascade) |
| R6 | `rag-ingestion-manager/backend/src/shared/db/session.py:104`; `alembic/versions/010_knowledge_products.py:100-101`; `scripts/purge_neo4j_legacy.py` |
| R7 | `rag-ingestion-manager/backend/apps/api/routes/sources.py:552-579,1034-1066` |
| R8 | `rag-ingestion-manager/backend/pyproject.toml:23`; `docker-compose.yaml:299-310` |
| R9 | `rag-ingestion-manager/backend/tests/test_knowledge_destination_schemas.py:12-70`; e2e scripts |
| R10 | `rag-ingestion-manager/frontend/src/pages/IngestionProfilesPage.tsx:166-180,255-264,1015-1088`; `src/components/visualizers/index.ts:23-53` |
| R11 | `shared-contracts/shared_contracts/knowledge.py:18` (`SinkType`) |
| R12 | `rag-retrieval-chat-manager/backend/libs/rag-core/src/rag_core/assistant.py`; `libs/retrieval-core/src/retrieval_core/kp_retriever.py`; `apps/rag-api/src/rag_api/routes/assistants.py`, `evaluate.py`; `apps/eval-worker/src/eval_worker/tasks.py:211-219`; `frontend/src/api.ts:425-510`; `PipelinesPage.tsx` |
| R13 | `rag-ingestion-manager/backend/pyproject.toml:21`; `src/ingestion_service/core/page_yielder.py:148` |
| R14 | `rag-ingestion-manager/backend/src/ingestion_service/core/knowledge_sync.py:28`; `docker-compose.yaml:35-80`; `apps/api/main.py:38`; `Dockerfile` |
