# 13 — Offline Evaluation

**Sidebar label:** Offline Evaluation · **Routes:** `/golden-evaluations`, `/golden-evaluations/runs/:runId`
**Components:** `frontend/src/pages/GoldenEvaluationsPage.tsx`, `EvalRunDetailPage.tsx`

## 1. Purpose and route

The page benchmarks **one pipeline configuration** against a golden dataset stored in Postgres. The
operator picks a pipeline, picks a dataset profile and kind, sets how many rows to sample, starts a
run, and reads aggregate and per-question scores split into **retrieval**, **reranking** and
**generation**, with a RAG-triad stage diagnosis.

Datasets are authored elsewhere: the Synthetic and Uploaded Datasets pages own profiles and
versions. This page lists only the profiles whose `pipeline_slug` matches the selected pipeline, and
uses the newest dataset of the chosen kind in the active version.

`AppLayout.tsx` mounts `GoldenEvaluationsPage` for `path === "/golden-evaluations"` and
`EvalRunDetailPage` for `/golden-evaluations/runs/<id>`; the detail match is tested before the exact
match so both do not switch on. Requests go to `RAG_API_URL` (port `8001`).

## 2. UI layout and sections

```
+------------------------------------------------------------------------------------------------+
| Offline Evaluation                                                                             |
| "Pick a pipeline configuration, run a random sample of the evaluation set, read the scores"     |
+-----------------------------------------------------+------------------------------------------+
| Dataset profile  ( filtered to the pipeline )       | Run                                       |
|  Purpose line                                       | Pipeline configuration                    |
|  (*) Only Single turn   n rows · <filename>         |  name · strategy · product                 |
|  ( ) Only Multi-Turn    not uploaded (frozen)       |  strategy, chat model, sampling            |
|  "Not uploaded for this profile" on a missing kind  |  prompt template, guardrails              |
|                                                     |  product, modality                         |
|                                                     |  Memory: enabled · 86400 s TTL             |
|                                                     |  chunking, retrieval, the three stores     |
|                                                     |  Rows to test [ 5 ]                        |
|                                                     |  LLM-as-a-judge [ Service default ]        |
|                                                     |  [gate banner when one applies]            |
|                                                     |  [Run evaluation on N rows]                |
+-----------------------------------------------------+------------------------------------------+
| Runs (10 per page, server-side skip/limit)                                                     |
| Run | Status | Progress | Created | Config                                                    |
+------------------------------------------------------------------------------------------------+
| Overall KPIs: stage tabs Retrieval / Reranker / Generation, list or bar toggle                   |
| RAG TRIAD: context relevance, groundedness, answer relevance + reading sentence + stage chips    |
| Metrics by Category: one row per question_type                                                  |
| Evaluation Rubric: Excellent >= 85%, Good 65-84%, Poor < 65%                                     |
| [Open full run details] -> /golden-evaluations/runs/<id>                                         |
+------------------------------------------------------------------------------------------------+
```

The run detail page carries the run configuration and timing, the same triad panel, and one
expandable row per question: its three scores, its stage badge with the reason, the generated answer
beside the expected answer, and both chunk lists (retrieved and reranked). A checkbox filters to the
rows with a problem. The detail page polls every 5 s while the run is live; the list page polls every
2.5 s. Both stop on `completed` or `failed`.

Two gates freeze the run button, each with an `alert alert-warn` that states the reason:

| Gate | Condition | Copy summary |
|---|---|---|
| Strategy | `rag_strategy` not in `vector`, `lexical`, `hybrid`, `self_rag`, `corrective` | Image Vision RAG cannot be evaluated offline; scoring reads text passages |
| Memory | multi-turn dataset and the pipeline has no session memory | Enable a Redis destination on its Knowledge Product, or pick a single-turn dataset |

The run panel's **Retrieval** line reads the selected pipeline's chunk count, rerank switch,
reranker model and top count; when reranking is off it reads "rerank off, all of them reach the
prompt". The **Memory** row reads `enabled · <n> s TTL` or `none · <reason>`.

## 3. API endpoints used

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/pipelines` | Pipeline selector (`8007`) |
| `GET` | `/api/knowledge-products` | Product names (`8007`) |
| `GET` | `/api/synthetic-datasets/profiles`, `/api/uploaded-datasets/profiles` | Dataset profiles |
| `GET` | `/api/synthetic-datasets/profiles/{id}`, `/api/uploaded-datasets/profiles/{id}` | Versions and datasets |
| `GET` | `/prompt-templates`, `/guardrails/configs` | Configuration summary |
| `GET` | `/api/knowledge-products/config/litellm-models?model_kind=chat` | Judge model list (`8007`) |
| `GET` | `/api/assistants/{slug}` | Session-memory probe for the Memory row |
| `GET` | `/evaluate/pipeline-defaults` | Deployment fallback for retrieval settings |
| `POST` | `/evaluate/runs` | Create a run |
| `GET` | `/evaluate/runs/{run_id}` | Run status, progress, aggregate metrics, diagnosis |
| `GET` | `/evaluate/runs/{run_id}/items` | Per-item scores and chunks |
| `GET` | `/evaluate/datasets/{dataset_id}/runs` | Runs of the chosen dataset |

`POST /evaluate/runs` body: `{dataset_id, config}`. The page fills `config` with `rag_strategy`,
`retrieve_limit`, `rerank_enabled`, `rerank_model`, `top_k`, `generation_model`, `pipeline_slug`,
the resolved store names (`collection`, `embedding_model`, `sparse_embedding_model`,
`opensearch_index`, `pg_schema`, `pg_table`), `sample_size` and `judge_model`. It sends **no**
`retrieval_mode` and **no** `seed`, so the deployment mode applies and every run draws a fresh
random sample.

## 4. Backend behaviour

**Run creation.** The route is `async def` and does four things before it enqueues:

1. Refuses `image_vision` with `422 STRATEGY_NOT_EVALUABLE`.
2. Resolves `retrieval_mode` (`dense`), `retrieve_limit` (20), `rerank_enabled` (true),
   `rerank_model` (`nvidia-rerank`) and `top_k` (5) from the request, then the pipeline, then the
   deployment defaults. `rerank_model` is the pipeline's pinned model or the deployment's.
3. Resolves the session-memory handle from `pipeline_slug`: `_resolve_assistant` returns
   `pipeline["_session_memory"]`, and the `(prefix, ttl)` tuple is written into the stored config.
   The Redis namespace never reaches the browser.
4. Stores the run `queued` and enqueues `eval_worker.tasks.run_evaluation` on the RQ `eval` queue
   (default timeout 3600 s).

**Worker.** `run_evaluation(run_id)` marks the run `running`, rebuilds a `PipelineConfig` from the
stored config including `strategy` and `stores`, reads the dataset items including `turns`, builds
one `SessionMemory` for the run when a prefix is present, and calls
`evaluate_item(..., session_memory=...)` per row. It aggregates and marks the run `completed`. A
per-item exception is stored on that item as `failed` and the loop continues; an unhandled error
marks the run `failed`.

**A row runs the real pipeline.** `evaluate_item` calls **`RAGPipeline.chat`**, the path a live turn
takes. That is what makes `self_rag` and `corrective` measurable: their grading and revision live in
the pipeline. A multi-turn row replays its user turns through the pipeline's own Redis memory, one
`chat` call per turn, and clears the session in a `finally`.

| Strategy behaviour | Effect on a row |
|---|---|
| `self_rag` | Drops passages below `relevance_threshold` (default 0.5); an ungrounded answer is rewritten once |
| `corrective` | Drops the same; with nothing left it answers `NO_RELEVANT_PASSAGES_ANSWER` and returns no chunks |
| any mode | Rerank cuts to `effective_top_k()`: `top_k` when reranking is on, `retrieve_limit` when off |

A corrective abstention stores only the two custom metrics, because the Ragas metrics need contexts.
That is a correct reading of a refusal, not a failed row.

**Run statuses** are `queued`, `running`, `completed`, `failed`; **item statuses** are `pending`,
`completed`, `failed`. `items_total` is the dataset size, `items_completed` / `items_failed` count
run items, and a failed item never increments `items_completed`. A failed run stores
`aggregate_metrics = {"error": ...}` and exposes it as `error_message` only when `status == "failed"`.

## 5. Metrics, coverage and skip rules

### 5.1 Retrieval (formula-based, no judge)

`compute_retrieval_metrics(chunks, expected_sources, k_values)` returns `mrr`, `map`, and for every
requested k (`k_values`, default `[1, 3, 5, 10]`) `precision_at_k`, `recall_at_k`, `hit_at_k`,
`ndcg_at_k`. Precision and recall use binary relevance from source matching; `ndcg_at_k` uses the
same binary gain.

| Key | Definition |
|---|---|
| `mrr` | `1 / rank` of the first relevant chunk over the full list |
| `map` | average precision over the ranked list |
| `precision_at_k` | relevant chunks in the top k / k |
| `recall_at_k` | expected sources matched in the top k / total expected |
| `hit_at_k` | 1.0 if any expected source is in the top k |
| `ndcg_at_k` | binary-gain DCG over the top k divided by the ideal DCG |
| `effective_query` | the standalone question a session turn was rewritten into; stored only when it changed |

With no expected sources the block is **empty**, not zero. Source matching is name-substring after
normalisation (URL `netloc + path`, otherwise basename), with an optional exact page comparison
(`metadata.page_index + 1`).

### 5.2 Reranking

`compute_rerank_metrics(before, after, expected_sources, k_values)` returns `kendall_tau`,
`mrr_before`, `mrr_after`, `mrr`, `mrr_delta`, `mrr_before_at_k` (the retriever's MRR cut to the
reranker's depth, the only same-depth pair), `ndcg` (k = 5) and `ndcg_at_k` for each other k.

`kendall_tau` measures reordering only (1.0 unchanged, -1.0 reversed). With no expected sources only
`kendall_tau` is produced; the source-based readings are undefined. That is why a run whose dataset
names no ingested files can show `kendall_tau` non-zero while `mrr`, `ndcg` and `recall` are zero.

### 5.3 Generation and judge metrics

Ragas metrics, one event loop per row:

| Key | Inputs | Needs |
|---|---|---|
| `context_precision` | question, reference, contexts | reference and contexts |
| `context_recall` | question, reference, contexts | reference and contexts |
| `context_entity_recall` | reference, contexts | reference and contexts |
| `faithfulness` | answer, post-rerank contexts | contexts |
| `answer_relevancy` | question, answer | answer |
| `answer_correctness` | answer, reference (LLM + embeddings) | reference |
| `semantic_similarity` | answer, reference (embeddings) | reference |
| `factual_correctness` | answer, reference | reference |
| `bleu`, `rouge` (rougeL F), `chrf` | answer, reference | reference |

The RAG triad (`context_relevance`, `response_groundedness`, `answer_relevancy`) is merged into the
same `generation_metrics` block. `context_relevance` reads the question and the retrieved contexts;
`response_groundedness` reads the answer against its evidence. Both need no ground truth, so they
score every row that has contexts.

Custom metrics, computed in-process with no judge and no `ragas_enabled`:

| Key | Definition |
|---|---|
| `behavior_match` | 1.0 when the answer matches `metadata.expected_behavior` (`refuse_or_abstain` wants an abstention; every other value wants a real answer) |
| `keypoint_coverage` | fraction of `metadata.keypoints_covered` values present in the answer; absent, not zero, when the row's keypoints are bare tags |

Stage timings are copied from the pipeline: `retrieve_ms` in retrieval, `rerank_ms` in reranking,
`generate_ms` and `total_ms` in generation.

### 5.4 Skip reasons and coverage

A metric that cannot run is recorded by name with a reason in the block's `skipped` map, so it is
absent from the means instead of averaging in as a zero:

| Reason | Applies to | When |
|---|---|---|
| `no_expected_sources` | every retrieval and rerank metric | the row has no expected sources |
| `no_reference` | every judge retrieval and judge generation metric | the row has no ground-truth answer |
| `no_contexts` | every judge retrieval metric | the run produced no reranked passages |

The aggregate groups each stage's mean, and when the key ends in `_ms` also `p50_<key>` and
`p95_<key>`. It carries a `coverage` block per stage: the number of rows each metric could score. A
mean over 2 rows and a mean over 40 read the same without it.

`aggregate_run_metrics` returns:

```
{
  "retrieval":  { "mean_mrr", "mean_map", "mean_precision_at_5", ..., "p50_retrieve_ms", ... },
  "reranker":   { "mean_mrr_before", "mean_mrr_after", "mean_mrr_delta", "mean_kendall_tau",
                  "mean_ndcg", ..., "p50_rerank_ms", ... },
  "generation": { "mean_faithfulness", "mean_answer_relevancy", "mean_answer_correctness",
                  "mean_context_relevance", "mean_response_groundedness", "mean_bleu", ...,
                  "p50_generate_ms", "p95_total_ms", ... },
  "coverage":   { "retrieval": { "mrr": n, ... }, "reranker": {...}, "generation": {...} },
  "categories": { "<question_type>": { <same blocks>, "coverage", "item_count" } },
  "skipped":    { "<metric>": "<reason>" },
  "item_count": n,
  "config":     { ... }
}
```

Runs with no completed items return empty stage blocks. `None` values (for example `kendall_tau`)
are excluded from the mean rather than counted as zero. The per-category block is keyed by
`metadata.question_type`, falling back to `metadata.category`.

### 5.5 Stage diagnosis

`diagnose()` in `eval_core/attribution.py` reads the triad, computed when the report is read, not
stored:

```
no triad score                                  -> unknown
context_relevance < PASS_MARK (0.7)             -> retrieval, or rerank when the reranked MRR
                                                   fell more than 0.05 below the retrieved MRR
response_groundedness < PASS_MARK               -> generation_grounding
answer_relevancy < PASS_MARK                    -> generation_relevance
partial triad                                   -> unknown
all pass                                        -> healthy
```

`GET /runs/{id}` returns the means, the per-stage counts and the dominant stage; `GET
/runs/{id}/items` returns each row's `triad` and `diagnosis` with its reason and evidence.

## 6. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `golden_datasets`, `golden_dataset_items` | yes | no (authored on the dataset pages) |
| `dataset_profiles` and versions (profile link, active version) | yes | no |
| `evaluation_runs`, `evaluation_run_items` | yes | yes |
| `pipelines`, Knowledge Products, stores | yes | no |
| Redis session keys | replay and append during a multi-turn run | cleared in `finally` |

Run config defaults: `k_values` `[1, 3, 5, 10]`, `sample_size` null (1–500), `seed` null,
`rag_mode` `normal`, `self_corrective_max_loops` 3, `router_enabled` false.

## 7. Limits and notes

- `image_vision` is refused by the route, not only by the page; retrieval-to-generation scoring reads
  text passages.
- A multi-turn dataset needs an enabled Redis destination on the pipeline's Knowledge Product. A slug
  that resolves to a product without one runs stateless, whatever the dataset kind.
- Judge output budget is 8192 tokens (`JUDGE_MAX_TOKENS`). At 4096 a five-passage
  `AnswerCorrectness` truncated and the key silently disappeared.
- `rag_mode`, `self_corrective_max_loops` and `router_enabled` remain in the run config but are not
  `PipelineConfig` fields, so they have no effect.
- Offline runs share the `eval` queue with per-message chat metrics on one worker; a backlog of
  `compute_chat_metrics` jobs delays them.
- A worker started before a change to `eval_core` keeps the old code; restart it after such a change.
