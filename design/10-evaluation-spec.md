# 10 — Evaluation Datasets, Offline Runs, Synthesis and Online Metrics

Evaluation spans one dataset contract, four authoring paths, an offline run on the eval worker
and online chat metrics. Page usage is in
`vijay-docs/rag-retrieval-chat-manager-docs/10-dataset-validator.md` through
`13-offline-evaluation.md`.

## 1. Files

| File | Responsibility |
|---|---|
| `dataset_schema.py`, `dataset_storage.py` | Contract, aliases, parsing, canonical JSONL, MinIO |
| `runner.py`, `retrieval_metrics.py`, `rerank_metrics.py`, `source_match.py` | Row scoring and formula metrics |
| `ragas_client.py`, `custom_metrics.py`, `attribution.py` | Judge metrics, triad, dataset checks, diagnosis |
| `synthesis.py`, `synthesis_constants.py` | DeepEval synthesizer and evolution names |
| `apps/eval-worker/src/eval_worker/tasks.py` | `run_evaluation`, `run_synthesis`, `compute_chat_metrics` |

RQ queue `eval` on Redis; the API enqueues, the worker executes. DB access is sync `psycopg`.

## 2. Dataset contract

`GoldenDatasetItemPayload`:

| Field | Type | Rule |
|---|---|---|
| `question` | string | Required, non-blank |
| `ground_truth_answer` | string or null | The reference for judge metrics |
| `expected_sources` | list | `{name, page?}` objects, or strings normalized to them |
| `turns` | list or null | `{role, content}` with role `user`/`assistant`; must hold one user turn |
| `metadata` | dict | Free-form; also carries `question_type` / `evolutions`, `category`, `label` |

`GoldenDatasetPayload`: `name` (non-blank), `description`, `kind` (derived, never read from a
file), non-empty `items`. A multi-turn row keeps its assistant turns as `metadata.expected_turns`; a
`metadata.question_type` string is mirrored into `metadata.evolutions`. A dataset that mixes
single-turn and multi-turn rows is rejected; RAGAS and DeepEval both refuse such a file.

## 3. Aliases

Every accepted column/field name, canonical first:

| Canonical | Aliases |
|---|---|
| `question` | `question`, `user_input`, `input`, `query` |
| `ground_truth_answer` | `ground_truth_answer`, `reference`, `expected_output`, `expected_outcome` |
| `reference_context` | `reference_context`, `reference_contexts`, `context` |
| `source_doc_id` | `source_doc_id`, `expected_sources`, `source` |
| `turns` | `turns`, `conversation`, `messages` |

`response` is not an alias: for RAGAS it is the model's answer, and reading it as the
reference would score a run against itself; it is a fallback only when no answer alias exists.
`_NON_METADATA_KEYS` (`metadata`, `additional_metadata`, `custom_column_key_values`,
`response`, `actual_output`) are excluded from metadata, as are consumed aliases; every other
scalar key becomes metadata.

Source values: a string or list; `CSR_p5;CSR_p6` splits on `;` and `,`; `N/A`, `none`, `null`,
`-` mean no source. A `_p<digits>` suffix parses into `{name, page}` so a CSV can carry a page.
`reference_context` is stored under `metadata.reference_context`; a value starting with `none`
(the unanswerable marker) is dropped.

## 4. Storage

A dataset file never goes into a Knowledge Product bucket — the ingestion sync would chunk it
into the product's stores. Files go to `dataset_fabric_bucket` (default `dataset-fabric`),
which no source lists.

| Key | Use |
|---|---|
| `datasets/<profile>/<kind>/<file>` | A plain Dataset Fabric upload |
| `datasets/<kp>/<profile>/v<version>/<kind>/<file>` | A dataset held by a profile version |

`CONTENT_TYPES`: `.csv`, `.json`, `.jsonl`, `.xlsx`, `.parquet`; the synchronous MinIO SDK runs
through `asyncio.to_thread`. The canonical file is JSONL, one object per row: `question`,
`ground_truth_answer`, `expected_sources`, `metadata`, and `turns` on a multi-turn row — the
only lossless interchange for list-valued fields, since `from_csv` reads every cell as text.

Tables: `golden_datasets` (`kind`, `profile_id`, `storage_bucket`, `storage_key`,
`original_filename`, `source_format`, `row_count`, `version_id`), `golden_dataset_items`
(`question`, `ground_truth_answer`, `expected_sources`, `turns`, `metadata`), `evaluation_runs`
(`status`, `config`, `aggregate_metrics`), `evaluation_run_items` (chunk lists, metric blocks,
`generated_answer`, `generated_turns`, `error_message`).

## 5. Kinds

`kind` is computed from the items: any row with `turns` makes the dataset `multi_turn`,
otherwise `single_turn`. Offline Evaluation uses it to gate the selected pipeline. Multi-turn
rows replay user turns only; assistant turns are targets in `metadata.expected_turns`.

## 6. Sources

| Source | Path | Shape |
|---|---|---|
| JSON body / upload | `POST /evaluate/datasets`, `/datasets/upload` | Payload, or `.csv`/`.json`/`.jsonl` (a CSV needs `name`) |
| Hugging Face | `POST /evaluate/datasets/huggingface` | `m-ric/huggingface_doc_qa_eval` via datasets-server |
| Synthetic | `POST /synthetic-datasets/.../versions` | DeepEval synthesizer, section 12 |
| Dataset Validator | `POST /api/dataset-validator/profiles/{id}/rows` | Rows from stored chat turns |
| Bundled goldens | `golden/dataset.json` | Seed for local verification |

**Profiles and versions.** `synthetic_dataset_profiles` (`source`, `knowledge_product_id`,
`qdrant_collection`, `fabric_profile_id`, `pipeline_slug`) and `synthetic_dataset_versions`
(`version_no`, `status`, `config`, `progress`, `is_active`, `row_count_single`,
`row_count_multi`); `golden_datasets.version_id` links a dataset to its version. One version
per profile is active, and both authoring pages work on it.

## 7. Offline run

`POST /evaluate/runs` takes `{dataset_id, config}` where `config` defaults to an empty
`EvalRunConfig`.

`EvalRunConfig` (the page sends a subset; the route resolves the rest from the deployment):
retrieval settings (`retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`,
`top_k`), `generation_model`, `k_values` (`[1,3,5,10]`), store names (`collection`,
`embedding_model`, `sparse_embedding_model`, `rag_strategy`, `opensearch_index`, `pg_schema`,
`pg_table`), `sample_size` (1-500), `seed`, `row_concurrency` (1-16), `rag_mode`,
`self_corrective_max_loops`, `router_enabled` (false for determinism), `judge_model`,
`pipeline_slug`, `session_memory_prefix`, `session_memory_ttl_s`.

The route rejects `rag_strategy == "image_vision"` with 422 `STRATEGY_NOT_EVALUABLE`, resolves
the pipeline's retrieval settings and session-memory namespace, creates the run and enqueues
`eval_worker.tasks.run_evaluation`. `GET /evaluate/runs/{id}` returns status, progress,
`aggregate_metrics` and a `diagnosis` block rebuilt from the stored row metrics; it reads row
metrics only, not chunk text, because the page polls it every 2.5 s.

Worker flow: mark running; build `KpStores`, `PipelineConfig` and (if named) `SessionMemory`;
load the items; apply `_sample(size, seed)`; score each row. `evaluate_item` calls
`RAGPipeline.chat` — the live path, so corrective branches run — then `_score`; each row is
saved as it finishes and an OTel synthetic trace is emitted. Rows are independent and run
through `ThreadPoolExecutor` at `config.row_concurrency or settings.eval_row_concurrency` (`1`
= sequential). The run completes with `aggregate_run_metrics`, or fails with the error text.

## 8. Metric catalogue

Judge calls share one event loop per row, so a row waits on its slowest call, not on three
waves: `compute_row_metrics` gathers retrieval, generation and triad together. The triad scores
`answer_relevancy`, and the generation call skips it to avoid a duplicate call.

| Block | Keys | Needs |
|---|---|---|
| Retrieval | `mrr`, `map`, `precision_at_{k}`, `recall_at_{k}`, `hit_at_{k}`, `ndcg_at_{k}` | `expected_sources` |
| Rerank | `kendall_tau` | pre/post chunk lists |
| Rerank | `mrr_before`, `mrr_after`, `mrr`, `mrr_delta`, `mrr_before_at_k`, `ndcg`, `ndcg_at_{k}` (k != 5) | `expected_sources` |
| Judge retrieval | `context_precision`, `context_recall`, `context_entity_recall` | contexts + reference |
| Judge generation | `faithfulness`, `answer_relevancy`, `answer_correctness` (also `accuracy`), `semantic_similarity`, `factual_correctness`, `bleu`, `rouge`, `chrf` | contexts for `faithfulness`; reference for correctness/similarity/factual/BLEU/ROUGE/chrF |
| Triad | `context_relevance`, `response_groundedness`, `answer_relevancy` | question + answer + contexts; no reference |
| Custom | `behavior_match`, `keypoint_coverage` | `metadata.expected_behavior`, `metadata.keypoints_covered` |
| Timing | `retrieve_ms`, `rerank_ms`, `generate_ms`, `total_ms` | pipeline stage timings |

Relevance is chunk-level, so one file can match several chunks. `map`'s divisor is
`max(expected_count, hits)`; bare `ndcg` is the k=5 value stored chat traces read.
`answer_relevancy` needs embeddings; its failure loses only the embedding metrics.
`behavior_match` is one column for every row, so its mean means one thing; `keypoint_coverage`
is absent when the row lists tags instead of phrases. `effective_query` is a string and the
aggregate skips it.

## 9. Skips and coverage

A metric with missing input is absent with a reason, never zero:

| Reason | Keys |
|---|---|
| `no_expected_sources` | Every formula retrieval and rerank key |
| `no_reference` | `context_precision`, `context_recall`, `context_entity_recall`, `answer_correctness`, `semantic_similarity`, `factual_correctness`, `bleu`, `rouge`, `chrf` |
| `no_contexts` | The three judge retrieval keys |

Context precision and recall are also skipped for `label == "incorrect"` and for category
`out_of_corpus` or `unanswerable`, where the whole retrieval judge block is empty. Reasons are
stored in each block as `skipped: {key: reason}`.

## 10. Aggregate math

`aggregate_run_metrics` reads only completed rows: each numeric key gets `mean_<key>` over the
rows carrying it, and a key ending `_ms` also gets `p50_<key>` / `p95_<key>`.
`coverage[stage][key]` counts the rows behind each mean — a mean of 2 and a mean of 40 must not
read the same — and `skipped[stage]` is the union of skip reasons.
`categories` repeats the shape per `metadata.question_type` (falling back to `category`) with
its own coverage and `item_count`; a row with neither is left out. The result also carries
`item_count` and the run `config`.

`diagnosis` is rebuilt at read time from the row metrics: triad means, `stage_counts`,
`dominant_stage`, a sentence summary, `scored_items` / `unscored_items`. Stages: `healthy`,
`retrieval`, `rerank`, `generation_grounding`, `generation_relevance`, `unknown`; `PASS_MARK`
is 0.7 and rerank is blamed only when `mrr_after + 0.05 < mrr_before_at_k`. A row with no
score is `unknown`, never a pass.

## 11. Multi-turn replay

`_run_conversation` generates one session id, loads memory before each user turn, calls
`pipeline.chat`, appends the user/assistant pair to memory and records the transcript; it
clears the session in `finally` (a failed clear expires on TTL). Only the last turn is scored,
so `question` equals the last user turn, and `generated_turns` holds the transcript the page
pairs with `metadata.expected_turns` by index. The Redis path is the production one.

## 12. Synthetic generation

`POST /synthetic-datasets/profiles/{id}/versions` stores a `VersionCreate` (`model`, `kinds`,
`single`, `multi`) and enqueues one job per kind (timeout 7200 s). `KindConfig`: `rows` (7),
`turns` (2), `chunks_per_context` (4), `max_goldens_per_context` (2), `filtration` (`enabled`,
`threshold` 0.5, `max_retries` 3), `evolutions`, `num_evolutions` (1), `styling`,
`conversational_styling`.

`synthesis.py` drives `deepeval.synthesizer.Synthesizer` through `LiteLlmModel` (the proxy,
not a provider SDK). Contexts are chunk groups whose `file_key` becomes `expected_sources`.
Evolutions: `reasoning`, `multicontext`, `concretizing`, `constrained`, `comparative`,
`hypothetical`, `in_breadth`; the RAG-safe default is `multicontext`, `concretizing`,
`constrained`, `comparative`.

Single-turn rows use `golden.input` / `golden.expected_output`; multi-turn rows call
`generate_conversational_goldens_from_contexts`, then `_split_turns` asks for ordered Q/A pairs
and a malformed split is skipped and counted. Metadata: `source: "synthetic"`, `model`,
`evolutions`, `context_quality`, `synthetic_input_quality`, `source_contexts`,
`synthetic_profile_id`, `synthetic_version_id`; multi adds `scenario`, `expected_outcome`,
`expected_turns`. Progress goes to `version.progress` per context group.

## 13. Dataset Validator

Conversations come from `conversation_turns`, filled by the OTel Collector (`routes/otlp.py`);
the client sends only a session id and the labels, never question text.
`POST /api/dataset-validator/profiles/{id}/rows` takes `{kind, rows: [FeedbackRow]}` with
`session_id`, `graded_turn` (multi-turn, 1-based, >= 2), `ground_truth_answer`,
`expected_sources`, `question_type`, `expected_behavior` (`answer_from_corpus` |
`refuse_or_abstain`).

`build_item`: a single-turn row needs exactly one stored turn; multi-turn needs at least two
and replays the first `k` user turns (`k = graded_turn or len(turns)`); `answer_from_corpus`
needs a non-empty answer; `refuse_or_abstain` keeps no answer or sources. Metadata records
`expected_behavior`, `source: "dataset_feedback"`, trace ids, `trace_mode`, `added_at`, and the
question type. Skips: `conversation_not_found`, `already_added`, `wrong_kind`,
`answer_required`, `invalid_row`. The dataset is created on first add, then rewritten to MinIO
as one JSONL file.

## 14. Online chat metrics

After a completed turn the route enqueues `compute_chat_metrics` when `ragas_enabled and
chat_metrics_async`. The task reads the trace's chunk lists and runs:

- Retrieval: RAGAS `context_precision` / `context_recall` on pre-rerank chunks, answer as
  reference. Reranker: `kendall_tau`, plus `mrr` / `ndcg` against a Jaccard overlap guess.
  Generation: `faithfulness` and `answer_relevancy` on post-rerank chunks.

`flatten_chat_metrics` writes `chat_message_metrics` (`context_precision`, `context_recall`,
`faithfulness`, `answer_relevancy`, `kendall_tau`, `mrr`, `ndcg`) and keeps the nested result
in `raw_ragas`. Read paths: `GET /chat/messages/{id}/metrics`, `GET /chat/stats?limit=N`.

## 15. Known gap: `reference_context`

`reference_context` is parsed, stored in `metadata.reference_context` and shown in the
preview, but no scoring path reads it: judge metrics use retrieved chunks and
`expected_sources` uses file names, not gold passages, so a dataset cannot measure retrieval
against a gold passage. Closing it means a context-precision variant plus a coverage key.

## Recreate checklist

- [ ] Implement the contract, aliases, metadata folding, mixed-kind rejection and JSONL output.
- [ ] Create the dataset, profile and version tables with `version_id` linkage; accept all
      six sources.
- [ ] Implement run creation, config resolution, enqueue and the polling response.
- [ ] Implement the worker row loop with per-row saves, sampling and `ThreadPoolExecutor`.
- [ ] Implement every metric in section 8 with its input requirement and skip reason.
- [ ] Compute `mean_*`, `p50_*`, `p95_*`, coverage, categories and the diagnosis block.
- [ ] Implement multi-turn replay, the DeepEval synthesizer, the validator builder and the
      online metrics.
