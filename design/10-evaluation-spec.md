# 10 — Evaluation Datasets, Offline Runs, Synthesis and Online Metrics

Evaluation spans one dataset contract, four authoring paths, an offline run on the eval worker
and online chat metrics. Page usage is in
`vijay-docs/rag-retrieval-chat-manager-docs/10-dataset-validator.md` through
`13-offline-evaluation.md`.

## 1. Files

| File | Responsibility |
|---|---|
| `dataset_schema.py`, `dataset_storage.py` | Contract (incl. `reference_contexts`), aliases, parsing, canonical JSONL, MinIO |
| `runner.py`, `retrieval_metrics.py`, `rerank_metrics.py`, `source_match.py`, `strategy_metrics.py` | Row scoring (judge + judge-free context pair), formula metrics, strategy extension metrics, skip reasons |
| `ragas_client.py`, `custom_metrics.py`, `attribution.py` | Judge metrics, non-LLM context pair, triad, dataset checks, diagnosis |
| `coverage.py`, `model_catalog.py` | Pre-run coverage preview; LiteLLM `/v1/model/info` role resolution + fallbacks |
| `synthesis.py`, `synthesis_constants.py`, `synthesis_strategy.py` | DeepEval synthesizer, evolution names and Core/strategy-aware presets |
| `apps/eval-worker/src/eval_worker/tasks.py` | `run_evaluation`, `run_synthesis`, `compute_chat_metrics` |

RQ queue `eval` on Redis; the API enqueues, the worker executes. DB access is sync `psycopg`.

## 2. Dataset contract

`GoldenDatasetItemPayload`:

| Field | Type | Rule |
|---|---|---|
| `question` | string | Required, non-blank |
| `ground_truth_answer` | string or null | The reference for judge metrics |
| `expected_sources` | list | `{name, page?}` objects or strings; storage keeps the supplied shape and `source_match.parse_expected_sources` interprets it at scoring time |
| `reference_contexts` | list[str] | The row's gold passages (real column, migration 017); non-empty strings; a `NONE ...` unanswerable marker is dropped |
| `turns` | list or null | `{role, content}` with role `user`/`assistant`; must hold one user turn |
| `metadata` | dict | Free-form; also carries `question_type` / `evolutions`, `category`, `label`, the legacy `reference_context` mirror, and optional strategy extensions (`expected_route`, `expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`, `expected_columns`) |

`GoldenDatasetPayload`: `name` (non-blank), `description`, `kind` (derived, never read from a
file), non-empty `items`. A multi-turn row keeps its assistant turns as `metadata.expected_turns`; a
`metadata.question_type` string is mirrored into `metadata.evolutions`. A dataset that mixes
single-turn and multi-turn rows is rejected; RAGAS and DeepEval both refuse such a file.
`reference_contexts` is canonical; the JSONL export writes it when non-empty, and a legacy
`metadata.reference_context` string (joined by blank lines) is still accepted and mirrored for old
readers.

## 3. Aliases

Every accepted column/field name, canonical first:

| Canonical | Aliases |
|---|---|
| `question` | `question`, `user_input`, `input`, `query` |
| `ground_truth_answer` | `ground_truth_answer`, `reference`, `expected_output`, `expected_outcome` |
| `reference_contexts` | `reference_contexts`, `reference_context`, `context` |
| `source_doc_id` | `source_doc_id`, `expected_sources`, `source` |
| `turns` | `turns`, `conversation`, `messages` |

`response` is not an alias: for RAGAS it is the model's answer, and reading it as the
reference would score a run against itself; it is a fallback only when no answer alias exists.
`_NON_METADATA_KEYS` (`metadata`, `additional_metadata`, `custom_column_key_values`,
`response`, `actual_output`) are excluded from metadata, as are consumed aliases; every other
scalar key becomes metadata.

Source values: a string or list; `CSR_p5;CSR_p6` splits on `;` and `,`; `N/A`, `none`, `null`,
`-` mean no source. Storage keeps strings such as `CSR_p5`; `source_match.parse_expected_sources`
splits a `_p<digits>` suffix into `{name, page}` at scoring time. Matching is case-insensitive on
the normalized basename; a page-less expected source matches any page of that name, while an
expected page requires the chunk's page to equal it (source metadata `page_index` is 0-based and
becomes page 1). `reference_contexts` accepts a list, a JSON-ish list string, or a string split on
blank lines; a
value starting with `none` (the unanswerable marker) is dropped. A single string is mirrored into
`metadata.reference_context` for legacy readers; migrate 017 backfills the column from that mirror
and splits it into separate passages.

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
`ground_truth_answer`, `expected_sources`, `reference_contexts` (when non-empty), `metadata`, and
`turns` on a multi-turn row — the only lossless interchange for list-valued fields, since
`from_csv` reads every cell as text.

Tables: `golden_datasets` (`kind`, `profile_id`, `storage_bucket`, `storage_key`,
`original_filename`, `source_format`, `row_count`, `version_id`), `golden_dataset_items`
(`question`, `ground_truth_answer`, `expected_sources`, `reference_contexts` JSONB default `[]`
since migration `017`, `turns`, `metadata`), `evaluation_runs` (`status`, `config`,
`aggregate_metrics`), `evaluation_run_items` (chunk lists, metric blocks, `generated_answer`,
`generated_turns`, `error_message`).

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
| Dataset Validator | `POST /api/dataset-validator/profiles/{id}/rows` | Rows from stored chat turns, trace-enriched with `reference_contexts` and page-aware `expected_sources` |
| Bundled goldens | `golden/dataset.json` | Seed for local verification |

**Profiles and versions.** `synthetic_dataset_profiles` (`source`, `profile_type`
`core`/`strategy`, `knowledge_product_id`, `qdrant_collection`, optional `fabric_profile_id`,
`pipeline_slug`, `pipeline_name`, `pipeline_strategy`, `archived_at`) and
`synthetic_dataset_versions` (`version_no`, `status`, `config`, `progress`, `is_active`,
`row_count_single`, `row_count_multi`); `golden_datasets.version_id` links a dataset to its
version. One version per profile is active, and both authoring pages work on it. A Knowledge
Product has at most one Core profile per author/source (`uq_synthetic_profile_core`); strategy
profiles are linked to a same-product pipeline and snapshot its strategy, and multiple strategy
profiles may share one pipeline. Strategy profiles prefill from `synthesis_strategy` presets,
including a dedicated `structured` preset; structured profiles require at least one structured
source file (CSV/Excel/Parquet/JSON/XML/SQL) in the Knowledge Product (`NO_STRUCTURED_FILES`
otherwise), both at profile create/update and in the worker.

**Profile consumers.** The Dataset Validator and Offline Evaluation filter by profile type and
source: the Synthetic/Manual toggle shows that source's single Core profile plus all same-source
strategy profiles linked to the selected pipeline. A Core profile has no pipeline link and covers
every pipeline of its Knowledge Product; a strategy profile covers only its linked pipeline. Its
preview/edit routes accept the synthetic/manual profile id through `golden_datasets.version_id`
(legacy Fabric profile ids remain accepted when `dataset.profile_id` matches).

Synthetic `Regenerate` is copy-on-write: it creates a new dataset named `<profile> v<n> · <kind>
· regen <UTC stamp>`, moves the version link to it, and sets the previous dataset's `version_id`
to NULL so its rows and evaluation runs stay intact. Uploading a replacement of the same kind
inside an uploaded version still calls `EvaluationRepository.delete_dataset` on the previous
dataset (cascading its runs) and then creates the replacement.

## 7. Offline run

`POST /evaluate/runs` takes `{dataset_id, config}` where `config` defaults to an empty
`EvalRunConfig`.

`EvalRunConfig` (the page sends a subset; the route resolves the rest from the deployment):
retrieval settings (`retrieval_mode`, `retrieve_limit`, `rerank_enabled`, `rerank_model`,
`top_k`), `generation_model`, `k_values` (`[1,3,5,10]`), store names (`collection`,
`embedding_model`, `sparse_embedding_model`, `rag_strategy`, `opensearch_index`, `pg_schema`,
`pg_table`), `sample_size` (1-500), `seed`, `row_concurrency` (1-16; default
`settings.eval_row_concurrency`, **4**), `evaluation_tier` (`fast`/`standard`/`deep`), `paired_dataset_id`,
`paired_dataset_name`, `primary_dataset_name`, `dataset_scopes`, `strategy_config`,
`model_settings` (pipeline sampling settings), `rag_mode`, `self_corrective_max_loops`,
`router_enabled` (false for determinism), `judge_model`,
`judge_model_replaced`, `rerank_model_replaced`, `judge_same_as_generator`, `ragas_enabled`
(pinned), `deep_judge_metrics` (pinned), `pipeline_slug`, `session_memory_prefix`,
`session_memory_ttl_s`, and the prompt pinning fields `system_prompt`, `prompt_template_id`,
`prompt_template_name`, `prompt_version_no`, `prompt_commit_sha`.

Tiers: `fast` sets `ragas_enabled=false` and records judge metrics as skipped with `tier_fast`;
`standard` runs the core suite and respects `deep_judge_metrics` (default false);
`deep` enables `ragas_context_entity_recall_enabled` and `ragas_deep_judge_enabled` and adds the
optional context-entity plus claim-heavy deep diagnostics. `ragas_judge_model` falls back to the
proxy catalog when its configured alias is unavailable (`og-muse-ember-1.1` today).

`GET /evaluate/datasets/{id}/coverage` is the pre-run check: it calls
`eval_core.coverage.preview_coverage` over row dicts and returns counts, predicted per-family
status and warnings without blocking a run.

**Paired profile selection and sampling.** The Offline Evaluation page knows the selected
pipeline's Knowledge Product and shows only that KP's Core profile for the active source tab plus
every same-source strategy profile linked to the selected pipeline. Single-turn and multi-turn
datasets are distinct runs; changing profile/kind does not merge history. For a paired run the
page clamps `Rows to test` to the smaller available dataset:
`effectiveRows = min(requested, strategy rows, Core rows)`. It displays that count for both
profiles (`2 × effectiveRows` total) and sends `sample_size = effectiveRows`, with the strategy
dataset as `dataset_id` and the Core dataset as `paired_dataset_id`. The worker samples
`min(dataset_count, sample_size)` from each dataset with the same seed, so a 5-row pair yields up
to 5 strategy + 5 Core rows.

The run route accepts every assistant strategy, including `image_vision` and `structured`, and
requires a same-kind paired dataset when `paired_dataset_id` is sent. It resolves the pipeline's
retrieval/embedding settings and session-memory namespace; for `image_vision` the embedding model
is `knowledge_product.image_embedding_model` (falling back to `text_embedding_model`), matching the
live assistant route, and the pipeline's `model_settings` are pinned onto the run so offline
sampling matches live turns. It resolves
the judge and rerank roles through `eval_core.model_catalog.resolve_model` against LiteLLM
`GET /v1/model/info` (cached 300 s): a requested alias the proxy does not serve is replaced by a
live fallback (`og-muse-ember-1.1` for judge, `nvidia-nemotron-3.5-rerank-8b` for rerank) and
the replaced name is stored (`judge_model_replaced`, `rerank_model_replaced`). For a pipeline run
it resolves the active prompt template (or an explicit `prompt_template_id` request override),
stores `prompt_template_id`, `prompt_template_name`, `prompt_version_no`, `prompt_commit_sha` and
the rendered `system_prompt` on the run, pins `evaluation_tier`/`ragas_enabled`/`deep_judge_metrics`,
creates the `queued` run and enqueues `eval_worker.tasks.run_evaluation`. `GET /evaluate/runs/{id}` returns status, progress,
`aggregate_metrics` and a `diagnosis` block rebuilt from the stored row metrics; it reads row
metrics only, not chunk text, because the page polls it every 2.5 s.

Worker flow: mark running; build `KpStores`, `PipelineConfig` and (if named) `SessionMemory`;
load the items; apply `_sample(size, seed)`; score each row. `evaluate_item` calls
`RAGPipeline.chat` using the configured retrieval strategy, stores, models, `model_settings` and
the run's pinned `system_prompt` (the pipeline's active prompt template or explicit request
override). Every row gets
its own `PipelineConfig` copy with empty history, so multi-turn replay cannot leak one row's
conversation into another row. It does **not** apply the pipeline's guardrails config; guardrails
have their own evaluation flow. `_score` computes formula retrieval, rerank,
the judge-free `nonllm_context_*` pair, the judge metrics and custom checks; a failed judge call
is recorded, not silently dropped, and a skipped metric's numeric value is removed rather than
left in the mean beside its `skipped` entry. Judge scoring uses the standalone
`effective_query` when a session turn was rewritten. Each row is saved as it finishes and an OTel
synthetic trace is emitted (traces to Arize AX/Langfuse, a redacted trace copy and metrics/logs to
Grafana Cloud). Rows are independent and run through `ThreadPoolExecutor` at
`config.row_concurrency or settings.eval_row_concurrency` (`4` by default; `1` = sequential).
A paired run adds a second same-kind dataset's items, each with `benchmark_scope` `core` or
`strategy`; `dataset_scopes` records each dataset id as `strategy` or `core` and the page shows
each scope separately in metrics and question rows. It samples `sample_size` from each dataset, so
the frontend sends the clamped per-profile count. `structured` and `image_vision` are evaluable
through the normal pipeline path. The Offline Evaluation page shows every assistant strategy; only
the memory gate can freeze a run (a missing Core/strategy profile shows the profile-required
warning). For `image_vision`, LLM/non-LLM context metrics plus `context_relevance` and
`response_groundedness` are recorded as skipped with `image_evidence_not_in_text_context`;
reference, custom and visual-citation metrics still run. The diagnosis classifies intentional
triad skips (`image_evidence_not_in_text_context`, `no_contexts`, `refusal_row`) as
`not_applicable` rather than `unknown`; when Answer relevance is still scored, the summary calls
this expected image-vision behavior instead of a run problem.
Each row's asyncio event loop gets its own `AsyncOpenAI` judge client and closes it when the
loop ends, so concurrent worker threads do not share one httpx pool across loops. The run
completes with `aggregate_run_metrics`, or fails with the error text.

## 8. Metric catalogue

Judge calls share one event loop per row, so a row waits on its slowest call, not on three
waves: `compute_row_metrics` gathers retrieval, generation and triad together. The triad scores
`answer_relevancy`, and the generation call skips it to avoid a duplicate call.

| Block | Keys | Needs |
|---|---|---|
| Retrieval | `mrr`, `map`, `precision_at_{k}`, `recall_at_{k}`, `hit_at_{k}`, `ndcg_at_{k}` | `expected_sources` |
| Retrieval (judge-free) | `nonllm_context_recall`, `nonllm_context_precision` | retrieved contexts + `reference_contexts` |
| Rerank | `kendall_tau` | pre/post chunk lists |
| Rerank | `mrr_before`, `mrr_after`, `mrr`, `mrr_delta`, `mrr_before_at_k`, `ndcg`, `ndcg_at_{k}` (k != 5) | `expected_sources` |
| Judge retrieval | `context_precision`, `context_recall`, `context_entity_recall` (last is enabled by `evaluation_tier="deep"` or `settings.ragas_context_entity_recall_enabled`, default false) | contexts + reference |
| Judge generation | `faithfulness`, `answer_relevancy`, `answer_correctness` (also legacy `accuracy`), `semantic_similarity`, `factual_correctness`, `bleu`, `rouge`, `chrf` | contexts for `faithfulness`; question + answer for `answer_relevancy`; reference for correctness/similarity/factual/BLEU/ROUGE/chrF (these run without contexts) |
| Deep diagnostics | `context_utilization`, `noise_sensitivity_relevant`, `noise_sensitivity_irrelevant` | only when `deep_judge_metrics=true` or `evaluation_tier="deep"` |
| Conversation | `conversation_completeness`, `conversation_relevancy`, `knowledge_retention` | multi-turn generated transcript (user/assistant turns); scored even when the final answer alone is not enough |
| Triad | `context_relevance`, `response_groundedness`, `answer_relevancy` | question + answer for `answer_relevancy`; contexts for the other two; no reference |
| Reasoning strategy | `abstention_rate`, `grader_keep_rate`, `grader_reject_rate`, `grounding_rate`, `revision_rate` | `self_rag`/`corrective` route, grader counts, grounding verdict and revision flag |
| Custom | `behavior_match`, `keypoint_coverage` | `metadata.expected_behavior`, `metadata.keypoints_covered` |
| Strategy extension | `route_accuracy` (`adaptive`/`self_rag`/`corrective`; adaptive values `no_retrieval`/`single_step`/`multi_step`, self-reflective `normal`/`abstained`); `adaptive_rounds`, `subquery_recall` (`adaptive`); `sql_valid`, `sql_exact_match`, `execution_accuracy`, `table_recall`, `column_recall` (`structured`); `visual_citation_recall`, `visual_citation_precision` (`image_vision`; precision uses answer `Image N` citations, recall checks reranked visual evidence); `over_refusal_rate`, `under_refusal_rate` | optional metadata fields in the table below; absent expected fields are recorded as explicit `no_expected_*` skips, not zeroed |
| Timing | `retrieve_ms`, `rerank_ms`, `generate_ms`, `grade_ms`, `grounding_ms`, `revise_ms`, `total_ms` | pipeline stage timings; reasoning stages appear when the strategy reports them |
| Token usage | `prompt_tokens`, `completion_tokens`, `total_tokens` | provider `usage` copied from the pipeline latency map when > 0 |

Strategy extension inputs (`metadata`; JSON/JSONL top-level keys fold into `metadata`, CSV cells
arrive as strings):

| Field | Used by | Metric |
|---|---|---|
| `expected_route` | `adaptive`: `no_retrieval`, `single_step`, `multi_step`; `self_rag`/`corrective`: `normal`, `abstained` | `route_accuracy` against `adaptive_route` or `route` |
| `expected_subqueries` | `adaptive` | `subquery_recall` against `adaptive_queries`; `adaptive_rounds` always reports rounds run |
| `expected_sql` | `structured` | `sql_exact_match` (whitespace/case/semicolon and identifier quoting normalised); `sql_valid` reports execution validity |
| `expected_result` | `structured` | `execution_accuracy` (order-insensitive row comparison against `structured_rows`) |
| `expected_tables`, `expected_columns` | `structured` | `table_recall`, `column_recall` against executed SQL metadata |
| `expected_behavior` | all strategies | `behavior_match` plus `over_refusal_rate` / `under_refusal_rate` |

Relevance is chunk-level, so one file can match several chunks. `map`'s divisor is
`max(expected_count, hits)`; bare `ndcg` is the k=5 value stored chat traces read.
`answer_relevancy` needs embeddings; its failure loses only the embedding metrics.
`behavior_match` is one column for every row, so its mean means one thing; `keypoint_coverage`
is absent when the row lists tags instead of phrases. `route` is stored as a string (`normal` /
`abstained` or the adaptive route) for detail/diagnostics and the aggregate skips it.
`effective_query` is also a string and is skipped by the aggregate.
`factual_correctness` is RAGAS bidirectional claim-level NLI over `answer` and `reference`
(precision/recall/F1): a terse ground truth can score `0` when the answer adds true contextual
detail, and an expanded reference can lower recall when the answer omits that detail. Ground truths
must be complete factual answers; parsed claim verdicts yielding `0` are not judge failures.

`nonllm_context_recall` and `nonllm_context_precision` use RAGAS `NonLLMContextRecall` /
`NonLLMContextPrecisionWithReference` over a pure text comparison (`rapidfuzz`), so they run even
when `ragas_enabled` is false. The LLM `context_entity_recall` is off by default
(`ragas_context_entity_recall_enabled=false`): it is the slowest judge metric and a reasoning
judge can exhaust its budget; the deterministic pair and LLM context precision/recall cover the
same ground. When a judge call times out or raises, the metric is omitted and its name is added
to the block's `skipped` map with `judge_timeout` or `judge_error`, never zero.

## 9. Skips and coverage

A metric with missing input is absent with a reason, never zero:

| Reason | Keys |
|---|---|
| `no_expected_sources` | Every formula retrieval and rerank key |
| `no_reference` | `context_precision`, `context_recall`, `context_entity_recall`, `answer_correctness`, `semantic_similarity`, `factual_correctness`, `bleu`, `rouge`, `chrf` |
| `no_reference_contexts` | `nonllm_context_recall`, `nonllm_context_precision` |
| `no_contexts` | Every metric that reads retrieved passages: LLM/non-LLM context precision/recall, `faithfulness`, `context_relevance`, `response_groundedness` |
| `refusal_row` | Those same passage-reading metrics, including `nonllm_context_recall`/`nonllm_context_precision`, when `metadata.expected_behavior == "refuse_or_abstain"` |
| `judge_timeout` | The metric whose judge call timed out |
| `judge_error` | The metric whose judge call raised or returned an invalid/parseable response |
| `tier_fast` | Every LLM judge metric (retrieval, generation, triad, conversation, deep) when `evaluation_tier="fast"` disables judges |
| `ragas_disabled` | Every RAGAS judge metric when `ragas_enabled=false` outside the fast tier |
| `not_reasoning_strategy` | Grader/grounding/revision strategy metrics on plain retrieval strategies |
| `not_self_reflective` | Grounding/revision metrics when a corrective strategy does not check or revise grounding |
| `grader_fail_open` | Grader keep/reject metrics when the relevance grader failed open and kept every passage |
| `grader_unavailable` | Grader keep/reject metrics when the grader produced no verdict |
| `grounding_unavailable` | Grounding/revision metrics when the self-reflective check produced no verdict |
| `image_evidence_not_in_text_context` | LLM and non-LLM context metrics plus `context_relevance`/`response_groundedness` on `image_vision`: visual answers have no text passages |
| `route_unavailable` | `route_accuracy` when the pipeline result has no route |
| `no_adaptive_queries` | `subquery_recall` when adaptive ran no subqueries |
| `no_expected_route` | `route_accuracy` when row metadata has no `expected_route` |
| `no_expected_subqueries` | `subquery_recall` when row metadata has no `expected_subqueries` |
| `no_expected_sql` | `sql_exact_match` when row metadata has no `expected_sql` |
| `no_expected_result` | `execution_accuracy` when row metadata has no `expected_result` |
| `no_expected_tables` | `table_recall` when row metadata has no `expected_tables` |
| `no_expected_columns` | `column_recall` when row metadata has no `expected_columns` |
| `no_expected_pages` | `visual_citation_recall`, `visual_citation_precision` when expected sources carry no page |
| `no_visual_citations` | `visual_citation_precision` when the answer cites no `Image N` reference |
| `incorrect_label` | LLM context precision/recall when the row is labelled `incorrect` |
| `unanswerable_category` | LLM context precision/recall when the row category is `out_of_corpus` or `unanswerable` |

Context precision and recall are also skipped for `label == "incorrect"` and for category
`out_of_corpus` or `unanswerable`, where the whole retrieval judge block is empty. Reasons are
stored in each block as `skipped: {key: reason}`. A static missing-input reason wins over a judge
failure for the same metric, because that metric was never attempted.

`image_evidence_not_in_text_context` overrides passage-reading metric scores on
`image_vision` (LLM/non-LLM context precision/recall, `context_relevance`,
`response_groundedness`); reference-based generation, custom and visual-citation metrics still run.
`evaluation_tier="deep"` forces `ragas_context_entity_recall_enabled` and
`ragas_deep_judge_enabled`; `standard` respects the deployment defaults; `fast` records every
LLM judge key under `tier_fast`.

**Coverage preview.** `GET /evaluate/datasets/{id}/coverage` returns
`items_total`, `rows_with_ground_truth`, `rows_with_expected_sources`,
`rows_with_reference_contexts`, `rows_with_turns`, a `predicted` map and `warnings`:

| Key | Source on the row | `full` / `partial` / `none` |
|---|---|---|
| `retrieval`, `rerank` | `expected_sources` | share of rows carrying sources |
| `context_llm` | `ground_truth_answer` | share of rows carrying a ground-truth answer |
| `context_nonllm` | `reference_contexts` | share of rows carrying gold passages |
| `generation_reference` | `ground_truth_answer` | share of rows carrying a ground-truth answer |
| `custom` | `metadata.expected_behavior` or `metadata.keypoints_covered` | share of rows carrying custom metadata |

`eval_core.coverage.preview_coverage(rows)` is a pure function over row dicts. Warnings say how
many rows lack expected sources, lack a ground-truth answer, lack reference contexts, and how many
rows use turns (the warning text still says final answer only, although multi-turn scoring also
emits conversation metrics). The Offline Evaluation page fetches it when the dataset, profile or
kind changes and renders Core and Strategy coverage lines
(`<n>/<total> sources · <n>/<total> reference contexts · <n>/<total> answers`) and warning alerts
under the dataset-kind radios. If a pipeline/profile/source change leaves the selected kind without
a dataset on either side while the other kind has datasets, the page automatically switches to the
available kind (single-turn preferred); if neither kind is available the radios stay disabled.
Nothing is blocked: the preview only states what the dataset can score.

## 10. Aggregate math

`aggregate_run_metrics` reads only completed rows: each numeric key gets `mean_<key>` over the
rows carrying it. When more than one row carries the key it also gets `stderr_<key>` and
`ci95_low_<key>` / `ci95_high_<key>` (mean ± 1.96 × standard error); a key ending `_ms` also gets
`p50_<key>` / `p95_<key>`. `coverage[stage][key]` counts the rows behind each mean — a mean of 2
and a mean of 40 must not read the same — and `skipped[stage]` is the union of skip reasons.
A metric can have both a mean and a skip reason when some rows scored and some lacked the input;
the UI shows `Partial · <reason>` beside `n/total` coverage and reserves **Not scored** for no
value.
`judge_failures` counts skipped reasons starting with `judge_` and `judge_error_rate` divides
those by failed plus scored judge metrics (from `JUDGE_METRIC_KEYS`), so a run with half its judge
grading missing cannot look clean. `categories` repeats the shape per `metadata.question_type`
(falling back to `category`) with its own coverage and `item_count`; a row with neither is left
out. `scopes` repeats the shape per `benchmark_scope` (`core` / `strategy`) for paired runs, with
the same stage means, `coverage`, `skipped` and `item_count`. The result also carries `item_count`
and the run `config` (including resolved judge/rerank models and any `*_model_replaced`).

The Offline Evaluation KPI grid hides `stderr_*`, `ci95_*` and BLEU/ROUGE/chrF from the card
list: it prints the 95 % interval under a mean and keeps the string-overlap proxies in the stored
block and run detail. A run with judge failures shows the failure count and error rate beside the
KPI header.

The selected-run overview also renders a **Strategy checks** panel with the strategy-appropriate
checks for the run's `rag_strategy` (`abstention_rate`, reasoning grader/grounding/revision,
adaptive route/rounds/subqueries, structured SQL/result/table/column, image-vision visual citations).
Values and explicit skips appear side by side; legacy runs that predate a check show `Not scored`
with reason `not_recorded` (`not recorded in this run`) rather than hiding it. Run detail's Full
metrics details shows strategy metrics by default; the Core/Strategy profile table and the
Leaderboard comparison include them by default too.

`diagnosis` is rebuilt at read time from the row metrics: triad means, `stage_counts`,
`dominant_stage`, a sentence summary, `scored_items` / `unscored_items`. Stages: `healthy`,
`retrieval`, `rerank`, `generation_grounding`, `generation_relevance`, `unknown`; `PASS_MARK`
is 0.7 and rerank is blamed only when `mrr_after + 0.05 < mrr_before_at_k`. A row with no
score is `unknown`, never a pass.

## 11. Multi-turn replay

`_run_conversation` generates one session id, loads memory before each user turn, calls
`pipeline.chat`, appends the user/assistant pair to memory and records the transcript; it
clears the session in `finally` (a failed clear expires on TTL). The single-turn metrics score
the last turn (`question` equals the last user turn), and `generated_turns` holds the transcript
the page pairs with `metadata.expected_turns` by index. When turns were generated, the judge
also scores `conversation_completeness`, `conversation_relevancy` and `knowledge_retention` over
that transcript and merges them into the generation block. The Redis path is the production one.

## 12. Synthetic generation

`POST /synthetic-datasets/profiles/{id}/versions` stores a `VersionCreate` (`model`, `kinds`,
`single`, `multi`) and enqueues one job per kind (timeout 7200 s). `KindConfig`: `rows` (7),
`turns` (2), `chunks_per_context` (4), `max_goldens_per_context` (2), `filtration` (`enabled`,
`threshold` 0.5, `max_retries` 3), `evolutions`, `num_evolutions` (1), `styling`,
`conversational_styling`.

`synthesis.py` drives `deepeval.synthesizer.Synthesizer` through `LiteLlmModel` (the proxy,
not a provider SDK). Contexts are chunk groups that keep their page numbers; `file_key` becomes
`expected_sources`: one `{name: <basename>, page: <p>}` entry when the slice's chunks all come
from one page, otherwise `{name: <basename>}`, and the group's texts become `reference_contexts`
(the version-items API exposes the canonical `reference_contexts`; the frontend row drawer falls
back to `metadata.source_contexts` for legacy rows). The worker drops low-information chunks,
groups contexts, isolates files with a seeded order, and calls `_effective_per_context` when the
available context groups would cap output below the requested target: the request per context is
raised to `ceil(needed / group_count)` while the saved config is unchanged. Structured RAG result
chunks carry no document page (`chunk_type="structured"`); source matching ignores the page
requirement for those chunks when the name matches.
Evolutions: `reasoning`, `multicontext`, `concretizing`, `constrained`, `comparative`,
`hypothetical`, `in_breadth`; the RAG-safe default is `multicontext`, `concretizing`,
`constrained`, `comparative`.

Single-turn rows use `golden.input` / `golden.expected_output`; multi-turn rows call
`generate_conversational_goldens_from_contexts`, then `_split_turns` asks for ordered Q/A pairs
and a malformed split is skipped and counted. Metadata: `source: "synthetic"`, `model`,
`evolutions`, `context_quality`, `synthetic_input_quality`, `source_contexts`,
`synthetic_profile_id`, `synthetic_version_id`; multi adds `scenario`, `expected_outcome`,
`expected_turns`. Progress goes to `version.progress` per context group.

**Regeneration is copy-on-write.** `POST /synthetic-datasets/versions/{id}/datasets/{kind}/regenerate`
creates a new dataset row named `<profile> v<n> · <kind> · regen <UTC stamp>`, links it to the
version, and releases the previous dataset (`version_id = NULL`). The previous rows and every
evaluation run that scored them survive; the worker still runs `clear_dataset_items` on the new
empty target before generating, so a redelivered job cannot duplicate rows. Structured profiles
require at least one structured source file (`NO_STRUCTURED_FILES` guard at profile create/update
and in the worker); the structured preset does not fabricate expected SQL/result metadata.

## 13. Dataset Validator

Conversations come from `conversation_turns`, filled by the OTel Collector (`routes/otlp.py`);
the client sends only a session id and the labels, never question text.
`POST /api/dataset-validator/profiles/{id}/rows` takes `{kind, rows: [FeedbackRow]}` with
`session_id`, `graded_turn` (multi-turn, 1-based, >= 2), `ground_truth_answer`,
`expected_sources`, `question_type`, `expected_behavior` (`answer_from_corpus` |
`refuse_or_abstain`).

**Profile and pipeline scope.** A Core profile covers all pipelines belonging to its Knowledge
Product; `_profile_pipeline_slugs` loads `GET /api/pipelines` from the ingestion client, filters by
`knowledge_product_id` (including the embedded `knowledge_product.id` fallback), and de-duplicates
slugs. A strategy profile covers only its linked `pipeline_slug`; a missing link is
`409 PROFILE_NOT_LINKED`. Ingestion failures are `503 INGESTION_SERVICE_UNAVAILABLE` or
`502 INGESTION_SERVICE_ERROR`. The UI's Synthetic/Manual source tab filters both the Core profile
and the strategy profiles; multiple strategy profiles may share one pipeline. Conversation list,
conversation detail, and append resolve against this allowed-slug set; the list returns each
session's `pipeline_slug` and Core transcripts resolve across all allowed pipelines. Conversation
detail requires `kind` (`single_turn|multi_turn`; missing answers 422) and computes `added` only
against the target kind's active-version dataset; a missing target dataset is `added: false`. The
UI always renders both kind tabs, lets an active version with zero datasets enter the editor, and
creates the missing kind's dataset on the first valid append.

`build_item`: a single-turn row needs exactly one stored turn; multi-turn needs at least two
and replays the first `k` user turns (`k = graded_turn or len(turns)`); `answer_from_corpus`
needs a non-empty answer; `refuse_or_abstain` keeps no answer or sources. Metadata records
`expected_behavior`, `source: "dataset_feedback"`, trace ids, `trace_mode`, `added_at`,
`source_pipeline_slug` when present, and the question type. Skips: `conversation_not_found`,
`already_added`, `wrong_kind`, `answer_required`, `invalid_row`. The dataset is created on first
add, then rewritten to MinIO as one JSONL file.

After `build_item`, `append_rows` enriches each row from the graded turn's stored trace
(`ChatRepository.get_trace_for_message`): `reference_contexts` gets the `content` of up to 20
reranked passages, and each `expected_sources` entry gets `page` from the first traced chunk whose
basename matches (`metadata.page_index + 1`). A missing or unreadable trace leaves the row as
built.

**Preview, edit and delete scope.**
`GET/PATCH/DELETE /api/dataset-profiles/{profile_id}/datasets/{dataset_id}` accepts a legacy
Fabric profile id when `golden_datasets.profile_id` matches; otherwise it looks up the
synthetic/manual profile by path id and requires `dataset.version_id` to belong to one of its
versions. Row edits rewrite the canonical JSONL object at the profile/version key. This works when
`fabric_profile_id` is null. Deleting a version-scoped dataset removes its object and refreshes
the owning version's `row_count_single` / `row_count_multi` for that kind. The Dataset Validator
row editor also exposes optional strategy check metadata (`expected_route`,
`expected_subqueries`, `expected_sql`, `expected_result`, `expected_tables`, `expected_columns`),
scoped to the row's `target_strategy`/`rag_strategy` or all fields for a Core row; blank fields are
omitted and remain explicit `no_expected_*` skips.

## 14. Online chat metrics

After a completed turn the route enqueues `compute_chat_metrics` when `ragas_enabled and
chat_metrics_async`. The task reads the trace's chunk lists and runs:

- Retrieval: RAGAS `context_precision` / `context_recall` on pre-rerank chunks, answer as
  reference. Reranker: `kendall_tau`, plus `mrr` / `ndcg` against a Jaccard overlap guess.
  Generation: `faithfulness` and `answer_relevancy` on post-rerank chunks.

`flatten_chat_metrics` writes `chat_message_metrics` (`context_precision`, `context_recall`,
`faithfulness`, `answer_relevancy`, `kendall_tau`, `mrr`, `ndcg`) and keeps the nested result
in `raw_ragas`. Read paths: `GET /chat/messages/{id}/metrics`, `GET /chat/stats?limit=N`.

## 15. Current limits

- `image_vision` skips LLM/non-LLM context metrics and `context_relevance`/`response_groundedness` (`image_evidence_not_in_text_context`); reference/custom and visual citation metrics still score. Its run uses `generation_model` as the vision model, resolves `knowledge_product.image_embedding_model` for retrieval and pins pipeline `model_settings`.
- Strategy extension metrics are always reported for the active strategy; they score when their optional metadata fields are present and otherwise record explicit `no_expected_*` skips (never zero). Gold SQL is compared as text/result data and is not executed; `execution_accuracy` compares returned rows with `expected_result`.
- Multi-turn rows replay every user turn; the last answer plus conversation-level metrics are scored. Conversation-level metrics require generated turns and are skipped on single-turn rows.
- Offline evaluation applies the pipeline's retrieval strategy, stores, models, session memory and active prompt template (pinned on the run); it does not apply the pipeline's guardrails config. Guardrails are measured live or by Guard Evaluation.
- `rag_mode`, `self_corrective_max_loops` and `router_enabled` remain in `EvalRunConfig` but are not `PipelineConfig` fields, so they have no effect.
- A multi-turn run needs an enabled Redis destination on the Knowledge Product; without one it runs stateless.
- Synthetic rows do not emit `question_type` or `category` in `_base_metadata`, so the per-category aggregate is empty unless `additional_metadata` supplies a label.
- Uploaded re-upload of the same kind inside a version deletes the previous dataset and its runs; synthetic Regenerate is copy-on-write, but uploaded history requires creating a new version.
- `eval_row_concurrency` defaults to 4; the judge client is scoped to each row's event loop, so rows do not share one httpx pool across loops. Lower it to 1 for a proxy that cannot hold concurrent judge prompts.

## Recreate checklist

- [ ] Implement the contract (including the `reference_contexts` column, migration 017 and legacy `reference_context` mirror/splitting), aliases, metadata folding, mixed-kind rejection and JSONL output.
- [ ] Create the dataset, profile and version tables with `version_id` linkage; accept all six sources; implement copy-on-write synthetic regeneration and validator trace enrichment.
- [ ] Implement run creation, LiteLLM model-role resolution, coverage preview, enqueue and the polling response.
- [ ] Implement the worker row loop with per-row saves, sampling and `ThreadPoolExecutor` (default concurrency 4).
- [ ] Implement every metric in section 8 (including judge-free `nonllm_context_*`, conversation, reasoning, deep-diagnostic and strategy extension metrics) with its input requirement and skip reason; record `judge_timeout`/`judge_error`.
- [ ] Compute `mean_*` with `stderr_*`/`ci95_*`, `p50_*`, `p95_*`, coverage, skipped, `judge_failures`/`judge_error_rate`, categories, `scopes` and the diagnosis block.
- [ ] Implement multi-turn replay with conversation metrics, the DeepEval synthesizer, the validator builder and the online metrics.
