# Provenance — vision-rag-valero-test-report.md

Produced **2026-12-27** for the task: provision a `text_images` Ingestion Profile using EmbeddingGemma2 and all destinations, create a Knowledge Product over datasource `valero-docs`, create a VisionRAG pipeline using `og-muse-ember-1.1-vision` with guardrails enabled, and test it against complex images, charts, graphs and tables in the source PDFs.

## Evidence-gathering steps

| Step | Action | Used for |
|---|---|---|
| Live inventory | Read `GET /api/sources`, `/api/sources/{id}/files`, `/api/ingestion-profiles`, `/api/knowledge-products`, `/api/pipelines`, model catalogue, destination catalogue, guardrail configs | Existing IDs, model availability, destination/guardrail choices |
| Implementation inspection | Read `ingestion_profiles.py`, `knowledge_products.py`, `knowledge_destination_schemas.py`, `universal_fanout.py`, `pipelines.py`, `assistants.py`, `chat.py`, `rag_core/pipeline.py`, `retrieval_core/kp_retriever.py`, `reranker_core/litellm_reranker.py`, `generation_core/vision_generator.py`, `guardrails-service/config.py` and `server.py`, `rag_shared/config.py` | Confirm `text_images` destination gate, image indexing path, VisionRAG model/retrieval behavior, guardrails phases, reranker and env loading |
| Model probing | Direct LiteLLM `/v1/embeddings`, `/v1/chat/completions`, `/v1/rerank` calls using `127.0.0.1:4000` | Confirm `collab-embeddinggemma-2` accepts text + page image (768-dim); `nvidia-embed-nemo3.5-1B-multimodal` and `nvidia-nemotron-3.5-rerank-8b` are degraded; measure `collab/Nemotron-3.5-Rerank-1B-BF16` at 58.7 s for one page image |
| PDF/visual reference | Downloaded both source PDFs from the source content endpoint; used PyMuPDF text extraction and rendered pages 4/10/11/21 of 2019 and pages 14/20 of 2020 to check ground truth | Build expected answers for charts, maps/infographics and tables |
| Provisioning | POST profile, product, pipeline; PATCH pipeline `rerank_enabled=false` | Created objects listed in report |
| Ingestion verification | Polled product/files endpoints until 2 files synced and 55 pages indexed; Qdrant exact count 55; verified file ledger `destinations_synced=["vector_qdrant"]` | Ingestion and destination findings |
| Pipeline tests | 8 `POST /api/assistants/valero-vision-rag/chat` calls; checked answer, sources, latency, and matching guardrails traces | PASS/BLOCKED table |
| Local service remediation | Updated gitignored `rag-retrieval-chat-manager/backend/.env.local` loopback URLs to `127.0.0.1`; restarted LiteLLM once after a 20-image VL rerank request hung it; restarted retrieval/guardrails with IPv4 overrides | Reproducible live tests |

## Claim → evidence

| Claim | Evidence | Type |
|---|---|---|
| Profile ID `1fb1732e-6d2f-4821-96ff-eaf55e866621`, modality `text_images`, both embedding models `collab-embeddinggemma-2`, all 4 destinations enabled | `POST /api/ingestion-profiles` response; `GET /api/ingestion-profiles` | live API |
| Product ID `00fa6abb-9bc0-40f4-92a1-6a234d9dc67a`, 2 files synced, 55 pages, all 4 destinations enabled, status idle | `POST /api/knowledge-products`; `GET /api/knowledge-products/{id}` and `/files` | live API |
| `collab-embeddinggemma-2` embeds real page PNG at 768 dims | Direct `/v1/embeddings` POST with a repository PNG and page 1 PNG | live model probe |
| `text_images` intersects enabled destinations with `{vector_qdrant}` | `rag-ingestion-manager/backend/src/ingestion_service/core/universal_fanout.py:713-718`; file ledger `destinations_synced` | repo code + live ledger |
| Qdrant collection has 55 points | `POST /collections/kp_valero_docs_vision_rag_00fa6abb/points/count` exact | live Qdrant |
| Pipeline `a7e61c0c-b660-45d5-b545-93e2d071a787`, slug `valero-vision-rag`, `image_vision`, `og-muse-ember-1.1-vision`, guardrails `f4388451-8acc-4ba3-b487-5c9de1195e08`, `rerank_enabled=false` | `POST /api/pipelines`; `PATCH /api/pipelines/{id}`; `GET /api/assistants/valero-vision-rag` | live API |
| Default reranker degraded; VL reranker 58.7 s per full page image | Direct `/v1/rerank` calls; LiteLLM error `Function id ... DEGRADED function cannot be invoked` | live model probe |
| Line chart answer: 73% WASO, 407 million shares; page 14 | Chat response + guardrails output trace `56c2cfd5...` query; guard block false; 41.8 s | live API |
| Donut chart answer blocked by `self_check_facts`; direct vision model returns Growth 40% / Sustaining 60% | Chat response; guardrails output trace detail; direct `/v1/chat/completions` on indexed page 14 | live API/model |
| Scatter/donut mixed query blocked by `self_check_facts` | Chat response; guardrails trace blocked_by `self_check_facts` output, detail references Financials not in text | live API |
| Map refining pass: 15 refineries, U.S./Canada/U.K., 3.2M bbl/day; p10 in top 3 | Chat response; source list pages `[2020 p7, 2019 p25, 2019 p10]`; guard pass | live API |
| Map renewables pass: DGD 18,000 bbl/day (~275M gal/year), Norco, Louisiana; 14 ethanol plants | Chat response; source list includes 2019 p10; guard pass | live API |
| Logistics pass: ~3,100 miles, ~130M bbl, 200+ bays, ~5,200 railcars, 50+ docks, 2 Panamax vessels | Chat response; source 2019 p11; guard pass | live API |
| Table 2020 p20 pass: FCF $(946)M; total $19,913M; average $2,213M | Chat response; source 2020 p20; guard pass | live API |
| Table 2020 p4 pass: revenues $64,912M/$108,324M; net $(1,421)M/$2,422M; EPS $(3.50)/$5.84 | Chat response; source 2020 p4; guard pass | live API |
| `sources` returns up to 20 chunks while vision model sees 3 images | `vision_generator.py:55-66` image cap; chat response sources length 20 | repo code + live API |
| `localhost:4000` IPv6 HTTP hung after LiteLLM restart; `127.0.0.1:4000` worked | Direct socket + HTTP probes; `.env.local` changed locally; retrieval service env inspection | live host probe |

## Verification notes

- No tracked repository files were changed by this task. `rag-retrieval-chat-manager/backend/.env.local` is gitignored.
- Local retrieval API (`8001`) and guardrails service (`18000`) were restarted with IPv4 loopback overrides; the original service processes were stopped because their old env/flows timed out on `localhost:4000`.
- The test report's "Pass/BLOCKED" labels classify the assistant's returned HTTP 200 response as blocked when the response text is the guardrail block message and the matching guardrails trace has `blocked=true`.
