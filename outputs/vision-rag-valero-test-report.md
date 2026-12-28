# Valero Vision RAG — provisioning and pipeline test

**Date:** 2026-12-27  
**Datasource:** `valero-docs` (`740589c2-d411-4799-974e-3f7f1ca9e56c`), 2 PDFs, 19.9 MB  
**Documents:** `2019_Valero_Annual_Report_Web.pdf` (34 pages), `2020-Summary-Annual-Report.pdf` (21 pages)

## Provisioned objects

| Object | ID / name | State |
|---|---|---|
| Ingestion Profile | `1fb1732e-6d2f-4821-96ff-eaf55e866621` — **Valero Docs Text+Images EmbeddingGemma2** | `modality_mode=text_images`; `text_embedding_model=collab-embeddinggemma-2`; `image_embedding_model=collab-embeddinggemma-2`; all 4 destinations enabled (`vector_qdrant`, `lexical_opensearch`, `relational_pgvector`, `cache_redisvl`) |
| Knowledge Product | `00fa6abb-9bc0-40f4-92a1-6a234d9dc67a` — **Valero Docs Vision RAG** | source `valero-docs`; profile copied; 4 destinations enabled; status `idle` |
| Pipeline | `a7e61c0c-b660-45d5-b545-93e2d071a787` — **Valero Vision RAG** | slug `valero-vision-rag`; `rag_strategy=image_vision`; `chat_model=og-muse-ember-1.1-vision`; `embedding_model=collab-embeddinggemma-2`; `guardrails_config_id=f4388451-8acc-4ba3-b487-5c9de1195e08`; `rerank_enabled=false` |

Endpoint: `POST http://127.0.0.1:8001/api/assistants/valero-vision-rag/chat`

## Ingestion result

- Both PDFs synced with no file errors.
- 55 page images written under `_pages/<file>/page-*.png` and embedded at 768 dimensions using `collab-embeddinggemma-2`; Qdrant collection `kp_valero_docs_vision_rag_00fa6abb` has **55 points**.
- Although all four destinations are enabled on the profile and product, only `vector_qdrant` is written for `text_images`. This is the existing design gate in `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py:713-718`: `enabled_types = enabled_types & {"vector_qdrant"}`. OpenSearch, Postgres and RedisVL stayed idle with no rows written.

## Pipeline test results

All tests used the live assistant endpoint with the attached guardrails config. The configured default reranker was unusable (`nvidia-nemotron-3.5-rerank-8b` returns `400 DEGRADED function cannot be invoked`; `collab/Nemotron-3.5-Rerank-1B-BF16` took **58.7 s for one full-page image**, and a 20-page-image request hung LiteLLM). Reranking was therefore disabled on the pipeline; vector search ranks pages, and `VisionGenerator` sends the top 3 page images to `og-muse-ember-1.1-vision`.

| # | Type | Question focus | Expected answer | Observed | Source page | Guardrails | Result |
|---|---|---|---|---|---|---|---|
| 1 | Line chart | 2020 dividend/WASO chart: 2020 WASO % and shares | 73%, 407 million shares | 73%; 407 million shares | `2020-Summary-Annual-Report.pdf` p14 | Passed | **PASS** (41.8 s) |
| 2 | Donut chart | % of total capital investments = Growth / Sustaining | Growth 40%, Sustaining 60% | Blocked by `self_check_facts` at output phase | p14 | Blocked | **BLOCKED** (41.7 s) |
| 3 | Scatter chart + donut | BEST sector on S&P 500 FCF volatility/return chart; Growth % | Financials; 40% | Blocked by `self_check_facts` at output phase | p14 | Blocked | **BLOCKED** (32.2 s) |
| 4 | Map / infographic | 2019 Map of Operations: refineries, throughput | 15 refineries in U.S., Canada, U.K.; 3.2 million bbl/day | 15 refineries; 3.2 million barrels/day | `2019_Valero_Annual_Report_Web.pdf` p10 (within top 3) | Passed | **PASS** (25.2 s) |
| 5 | Map / infographic | Diamond Green Diesel capacity/location; ethanol plants | 18,000 bbl/day (~275M gal/yr), Norco, Louisiana; 14 plants | 18,000 barrels/day (~275 million gallons/year), Norco, Louisiana; 14 plants | 2019 p10 (within top 3) | Passed | **PASS** (21.2 s) |
| 6 | Infographic | 2019 logistics assets | ~3,100 miles pipeline; ~130M bbl shell capacity; 200+ truck racks; ~5,200 railcars; 50+ docks; 2 Panamax vessels | All six figures correct | 2019 p11 | Passed | **PASS** (24.1 s) |
| 7 | Table | 2020 Non-GAAP free cash flow / total / average | $(946)M; $19,913M; $2,213M | All three correct | 2020 p20 | Passed | **PASS** (26.7 s) |
| 8 | Table | 2020 vs 2019 financial summary | Revenues $64,912M/$108,324M; net income $(1,421)M/$2,422M; diluted EPS $(3.50)/$5.84 | All six values correct | 2020 p4 | Passed | **PASS** (31.2 s) |

**Score:** 6 of 8 tests passed; 2 of 8 were blocked by output guardrails (`self_check_facts`), not by retrieval or vision generation.

## Findings

1. **Guardrails fact-check is text-only and yields false positives for chart-only facts.**  
   In the blocked donut-chart test, `self_check_facts` reported: *"Passage lists 60%, 40%, and >50% near Sustaining/Growth labels but does not clearly state Sustaining is 60% and Growth is 40%; that specific mapping is unsupported."* A direct vision-model call on the same page returned Growth **40%** and Sustaining **60%** correctly. The guardrail compares the answer against extracted page text, not the page image, so visual-only facts fail it. The line-chart question passed only because the page text also contains the 73% / 407 million figures.

2. **`sources` over-reports cited pages.**  
   The chat response returns all retrieved chunks (up to `retrieve_limit=20`) as `sources`, while `VisionGenerator` caps the vision model at the first 3 images. Only those first 3 images were read; the remaining citations are not evidence for the answer.

3. **All destination stores enabled, but `text_images` writes Qdrant only.**  
   Profile/Product destination rows are enabled for all 4 stores. File ledger shows `destinations_synced=["vector_qdrant"]`. If the requirement is to populate all 4 stores for Vision RAG page records, `universal_fanout.py` needs a deliberate change; current behavior is by design.

4. **Reranking cannot be enabled as-pipeline-default on this host.**  
   `nvidia-nemotron-3.5-rerank-8b` is degraded. The working VL reranker `collab/Nemotron-3.5-Rerank-1B-BF16` is too slow on full 150-dpi page images (58.7 s per image) and stalls on 20-image requests. The pipeline is left with `rerank_enabled=false`.

5. **Host service networking fixed during testing.**  
   After a LiteLLM restart, `localhost:4000` over IPv6 hung while `127.0.0.1:4000` worked. `rag-retrieval-chat-manager/backend/.env.local` was changed locally (gitignored) to use `127.0.0.1` for `LITELLM_BASE_URL` and `GUARDRAILS_URL`; retrieval API and guardrails service were restarted with IPv4 loopback. Guardrails service now uses `http://127.0.0.1:4000` when started with the override; `scripts/dev.sh guardrails-service` still rewrites `host.docker.internal` to `localhost`.

## Provenance

See `vision-rag-valero-test-report.provenance.md`.
