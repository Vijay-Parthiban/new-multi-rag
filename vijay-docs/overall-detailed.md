# new-multi-rag — End-to-End Architecture (both projects)

**Last updated:** 2026-12-01

## 1. System overview

Two decoupled projects share one data tier:

| Project | Backend | Frontend | Role |
|---|---|---|---|
| `rag-ingestion-manager` | 8007 | 5173 | Sources, parsing, chunking, embeddings, fanout into four destinations, Knowledge Products |
| `rag-retrieval-chat-manager` | 8001 | 5174 | Retrieval, rerank, generation, chat, guardrails, evaluation, dataset authoring |
| `guardrails-service` | 18000 | — | NeMo rails and Guardrails AI validators, one catalog |
| LiteLLM proxy | 4000 | — | The only model gateway for chat, embeddings, rerank and judges |

Infrastructure: Postgres (5432), Redis (6379), Qdrant (6333), MinIO (9000), OpenSearch (9200),
OTel collector (4317/4318). All are containers declared by the ingestion compose.

## 2. Ingestion path

1. **Source.** A connector source (NiFi-backed Google Drive, S3, Azure Blob) or a manual upload
   source. Each source owns a MinIO bucket `source-<name>-<id8>`; deleting the source empties and
   removes the bucket. Polling is live (3 s loop) or scheduled in seconds or minutes.
2. **Parse.** `page_yielder.py` yields one page at a time: PDF (PyMuPDF, optional 150 dpi PNG),
   DOCX, CSV, JSON, Markdown/plain text. NUL bytes are stripped before any chunker sees the text.
3. **Profile.** An Ingestion Profile carries `modality_mode` (`text` or `text_images`), one of
   eight chunk strategies and its `chunk_config`, `text_embedding_model` and
   `image_embedding_model`. Both models are now `nvidia-embed-nemo3.5-1B-multimodal`
   (2048 dimensions). The vector size is taken from the model output, never configured.
4. **Fanout.** One sync per Knowledge Product, guarded by a Redis lock. Each file is written in
   parallel to the enabled destinations: Qdrant (dense), OpenSearch (BM25), Postgres pgvector
   (relational chunks) and RedisVL (cache). Each product names its own stores
   (`kp_<slug>_<id8>`), so products never share a collection or index.
5. **Change detection and purge.** ETag and size decide whether a file changed. A changed or
   deleted file is purged from every destination that holds it, keyed on `(source_id, file_key)`.
   Deleting a product purges all of them.
6. **Apply Profile.** The product stores a fingerprint of the profile's chunking, modality and
   both embedding models. A different fingerprint purges the destinations and the next sync
   rewrites them, which is what a model change needs.
7. **Datasets are not corpus.** Dataset files live in the `dataset-fabric` bucket, which no source
   lists, so they never enter a Knowledge Product's destinations.

## 3. Retrieval and chat path

1. **Resolve the assistant.** `GET /api/pipelines/by-slug/<slug>` on the ingestion API returns the
   pipeline, its Knowledge Product and the stores it reads; the RAG API resolves the stores and
   the embedding model per turn.
2. **Retrieve.** Hybrid by default: one Qdrant query with a dense prefetch and a sparse prefetch,
   fused with reciprocal rank fusion; a lexical strategy reads OpenSearch, a dense strategy reads
   Qdrant alone. `retrieve_limit` defaults to 20.
3. **Rerank.** Optional, per pipeline (`rerank_enabled`, `rerank_model`, `rerank_top_k`). The
   default `nvidia-rerank` is end of life, so rerank must be off or pointed at a live model.
4. **Generate.** LiteLLM chat completion with the pipeline's model and prompt template, streaming
   over SSE. Image chunks take the vision pass; a fusion pass combines text and image answers.
5. **Session memory.** Only for a product with an enabled Redis destination. A follow-up is
   rewritten into a standalone question, the transcript is stored under the session prefix, and
   `GET`/`DELETE /api/assistants/<slug>/sessions/<id>` expose it.
6. **Assistant endpoints.** `/api/assistants/<slug>/chat`, `/chat/stream`, the session routes, and
   `/v1/assistants/<slug>/chat/completions` for OpenAI-compatible clients.

## 4. Guardrails

- One service, one catalog: `ban_list`, `detect_pii`, `toxic_language` (Guardrails AI family) and
  `self_check_input`, `jailbreak_heuristics`, `template_scope`, `pii_retrieval`,
  `self_check_output`, `self_check_facts` (NeMo rails). LLM-backed rails take a `model` setting;
  the Guard Config page writes one shared judge.
- A config has a guard list, a mode (`input`/`output`/`both`) and per-guard settings including
  `on_fail`. `fix` repairs the text and the turn continues; `noop` and `exception` stop it.
- Every checked phase writes a `guardrails_traces` row: query, response, blocked flag, blocking
  guard, phase, and the per-guard results. The trace is the audit record and the input to
  pipeline-mode evaluation.
- The service fails open on transport errors: each guard reports `error`, the turn continues, and
  the trace shows it.

## 5. Evaluation stack

**Online.** Each chat message is scored on the `eval` queue by the evaluation worker: RAGAS
faithfulness, answer relevancy and context precision/recall plus chat latency; results land on the
message trace and the monitoring page.

**Offline.** A run selects a dataset and a pipeline, replays each row through `RAGPipeline.chat`
(or the service defaults), and stores per-row and aggregate scores.

- Dataset sources: uploaded (CSV/JSON/JSONL), generated (synthetic or dataset-validator), and the
  bundled golden files.
- Row schema: `question`, `ground_truth_answer`, `expected_sources` (`{name, page?}`), `turns`
  (multi-turn), `metadata`. Stored as canonical JSONL in the dataset-fabric bucket and as
  `golden_datasets`/`golden_dataset_items` rows.
- Metrics: retrieval `precision/recall/hit/ndcg_at_k`, `mrr`, `map`; rerank `ndcg*` and `mrr_*`;
  judge context precision/recall/entity recall, faithfulness, answer relevancy, answer
  correctness, semantic similarity, factual correctness, BLEU/ROUGE/chrF; custom
  `behavior_match`/`keypoint_coverage`; latency `p50/p95`.
- A metric with no input is absent with a reason (`no_expected_sources`, `no_reference`,
  `no_contexts`), never a zero. Coverage per stage is stored on the aggregate.
- Multi-turn rows replay every user turn and score the last answer.

**Guard evaluation** has its own runs and datasets: `service` mode calls `/validate` per row;
`pipeline` mode posts each row through `/api/assistants/<slug>/chat` and reads the traces. The
aggregate reports block accuracy, benign pass, over-block, severity-weighted recall, mask
correctness, infra error rate, detection recall and flag false alarms, with unverified rails
called out separately.

## 6. Storage and naming

| Store | What it holds | Naming |
|---|---|---|
| MinIO | Source files, rendered pages (`_pages/`), datasets | `source-<name>-<id8>`, `dataset-fabric`, `datasets/<kp>/<profile>/v<n>/<kind>/<file>` |
| Qdrant | Dense vectors per product | `kp_<slug>_<id8>` |
| OpenSearch | BM25 index per product | `kp_<slug>_<id8>` |
| Postgres (ingestion) | Sources, files, profiles, products, destinations, pipelines | — |
| Postgres (rag) | Chat sessions, messages, traces, datasets, eval runs, guardrails configs/traces/eval runs | — |
| Redis | Session memory, the `eval` queue, sync locks | — |

## 7. Runtime

- Host mode: `scripts/dev.sh deps` starts the containers, then one terminal per process
  (`ingestion-api`, `ingestion-worker`, `ingestion-web`, `retrieval-api`, `retrieval-worker`,
  `retrieval-web`, `scraper-api`, `scraper-worker`). Hot reload for the APIs and frontends.
- On Windows the RQ workers must use `--worker-class rq.worker.SimpleWorker`.
- Exactly one `eval` worker: several workers with different code versions produce inconsistent
  evaluation numbers.
- `uv sync --all-packages` is required in the retrieval backend; the root project has no
  dependencies of its own.

## 8. Known constraints (2026-12-01)

- The corpus collections are 2048-dimensional; only a 2048-dimension embedding model can write to
  them without a rebuild.
- `nvidia-rerank` is end of life. Rerank is enabled by default in the retrieval config, so a
  pipeline must disable it or name a live model.
- The LiteLLM proxy serves a fixed model list and enforces provider quotas (the Groq daily token
  limit was the cause of an earlier 500/503 wave). The guardrails service depends on the same
  proxy for its LLM rails.
- `reference_context` in uploaded datasets is stored but not scored; retrieval gold sources drive
  the retrieval and rerank metrics.

## 9. Where the detail lives

- Ingestion: `rag-ingestion-manager-docs/overall-rag-ingestion-manager.md` and its five page docs.
- Retrieval: `rag-retrieval-chat-manager-docs/overall-rag-retrieval-chat-manager.md` and its
  sixteen page docs.
- Operations: `two_project_run.md`.
