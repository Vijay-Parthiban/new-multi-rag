# 13 — Offline Evaluation

**Sidebar label:** Offline Evaluation · **Routes:** `/golden-evaluations`, `/golden-evaluations/runs/:runId`
**Components:** `frontend/src/pages/GoldenEvaluationsPage.tsx`, `EvalRunDetailPage.tsx`

## 1. Purpose and route

The page benchmarks **one pipeline configuration** against both the Knowledge Product's **Core**
profile and the **strategy** profile linked to that pipeline. The operator picks a pipeline, a
dataset kind, and how many rows to sample, then starts one paired run. Each run scores the same
sampled count from each profile, records aggregate and per-question scores split into
**retrieval**, **reranking** and **generation**, and reports the same metrics grouped under
`core` and `strategy` scopes with a RAG-triad stage diagnosis.

Datasets are authored elsewhere: the Synthetic and Uploaded Datasets pages own profiles and
versions. After selecting a pipeline configuration, the page knows that pipeline's Knowledge
Product and shows that Knowledge Product's **Core profile** for the selected source tab plus every
**strategy profile** of that source whose `pipeline_slug` matches the selected pipeline. Multiple
strategy profiles may be linked to the same pipeline and all appear. The `Synthetic profiles` /
`Manual profiles` toggle at the top of the Dataset profile section filters **both** the Core profile
card and the strategy-profile cards: Synthetic shows Synthetic Core + Synthetic strategy profiles,
Manual shows Manual Core + Manual strategy profiles. Profiles from another Knowledge Product never
appear. If the selected source has no profiles for the selected pipeline's Knowledge Product while
the other source has profiles (for example Valero has Manual profiles only), the page switches to
that available source automatically.

The operator selects one Core profile and one linked strategy profile; both must have the chosen
dataset kind (single-turn or multi-turn). If a pipeline, profile or source change leaves the chosen
kind unavailable on either side while the other kind is available, the page automatically switches
to the available kind (single-turn preferred); if neither kind is available both radios stay
disabled. A single **Run evaluation** click creates one run
configured with `paired_dataset_id` (the Core dataset) on the strategy dataset. **Rows to test**
is the requested per-profile count: the page clamps it to the smaller available dataset,
`effectiveRows = min(Rows to test, strategy rows available, Core rows available)`, displays
`effectiveRows` Core + `effectiveRows` strategy (`2 × effectiveRows` total), and sends that clamped
value as `sample_size`; the worker samples it from each paired dataset. Changing dataset
kind or profile does not rewrite completed runs: single-turn and multi-turn runs stay separate runs
with their own `primary_dataset_name` / `paired_dataset_name`, rows and metrics. The page uses the
newest dataset of the chosen kind in the active version for both profiles.

`AppLayout.tsx` mounts `GoldenEvaluationsPage` for `path === "/golden-evaluations"` and
`EvalRunDetailPage` for `/golden-evaluations/runs/<id>`; the detail match is tested before the exact
match so both do not switch on. Requests go to `RAG_API_URL` (port `8001`). The header `Archived`
link opens `/archived/offline-evaluation`, where synthetic/manual profiles archived with a deleted
Knowledge Product can be inspected and permanently deleted.

## 2. UI layout and sections

```
+------------------------------------------------------------------------------------------------+
| Offline Evaluation                                                                             |
| "Pick a pipeline configuration, run a random sample of the evaluation set, read the scores"     |
+-----------------------------------------------------+------------------------------------------+
| Dataset profiles (filtered to the pipeline + source)| Run                                       |
|  Synthetic / Manual source toggle                   | Pipeline configuration                    |
|  Core profile card for the active source (selected) |                                           |
|  Strategy profile cards (source filter + pipeline)  |  name · strategy · product                 |
|  Paired run summary (Core + Strategy)               |  strategy + strategy settings, chat model  |
|  (*) Only Single turn  n Core + n strategy rows     |  sampling, prompt template, guardrails     |
|  ( ) Only Multi-Turn   not uploaded for both        |  product, modality, Memory, chunking       |
|  Coverage for Core and Strategy profiles            |  truthful retrieval path + relevant stores |
|                                                     |  Rows to test [ 3 ] (clamped per profile)  |
|                                                     |  Evaluation tier [ Standard — core metrics ] |
|                                                     |  Parallel rows [ 4 ]                       |
|                                                     |  LLM-as-a-judge [ Service default ]        |
|                                                     |  [gate banner when one applies]            |
|                                                     |  [Run evaluation on N Core + N strategy]  |
+-----------------------------------------------------+------------------------------------------+
| Runs — all runs for the selected pipeline (10 per page, server-side skip/limit)               |
| Run | Status | Progress | Dataset | Created | Config                                           |
+------------------------------------------------------------------------------------------------+
| Overall KPIs: headline KPI scorecard with per-metric row coverage + stage tabs                 |
|   Retrieval / Reranker / Generation, list or bar toggle, skipped metrics listed                |
| Strategy checks: strategy-specific metrics, values/skips for this run, legacy "not recorded"    |
| Metrics by benchmark profile: Core vs Strategy comparison per stage (headline + strategy metrics)|
| RAG TRIAD: context relevance, groundedness, answer relevance + reading sentence + stage chips    |
| [Open full metrics details] -> /golden-evaluations/runs/<id>                                    |
|   Tabs: Metrics (all groups, scope/stage/search, diagnostics toggle) and Question rows         |
+------------------------------------------------------------------------------------------------+
```

The run detail page carries the run configuration and timing, the same headline scorecard and triad
panel, and two tabs. **Metrics** lists every metric grouped by stage with a scope filter
(All/Strategy/Core), stage filter, search, and a diagnostics toggle that shows latency, CI,
provenance and skip reasons; **Question rows** has one expandable row per question with its
Core/Strategy scope badge, three triad scores, stage badge with reason, generated answer beside the
expected answer, and both chunk lists (retrieved and reranked). A checkbox filters to the rows with
a problem. The detail page polls every 5 s while the
run is live; the list page polls every 2.5 s. Both stop on `completed` or `failed`. The Runs panel
is scoped to the selected pipeline configuration, not to the selected dataset: it lists every run
created with that `pipeline_slug` across its single-turn, multi-turn, Core and strategy datasets,
with a Dataset column showing the primary and paired names. Single-turn and multi-turn runs are
separate rows/runs with their own dataset names; they are never merged. Changing
dataset/profile/kind does not change the run list; changing pipeline does. Run rows carry
`benchmark_scope: "core"` or `"strategy"`.

One gate freezes the run button with an `alert alert-warn`:

| Gate | Condition | Copy summary |
|---|---|---|
| Memory | multi-turn dataset and the pipeline has no session memory | Enable a Redis destination on its Knowledge Product, or pick a single-turn dataset |

Every assistant strategy is selectable and accepted by the run route, including `image_vision` and
`structured`. `image_vision` scores reference/custom metrics and visual citation metrics against
`expected_sources` pages; LLM and non-LLM context metrics plus `context_relevance` and
`response_groundedness` are skipped with `image_evidence_not_in_text_context` rather than scoring
page text as evidence. Its RAG triad therefore shows Answer relevance only; the two text-context
metrics read `not scored`, the badge reads `TEXT-CONTEXT SKIPPED: n`, and the summary states that
this is expected for `image_vision` rather than a run error. Intentional skips (page-image
evidence, missing contexts, refusal rows) are diagnosed as `not_applicable`, not `unknown`.

The run panel's **Strategy** row shows the pipeline strategy; **Strategy settings** appears for
`self_rag`/`corrective` (relevance threshold, max revisions) and `adaptive` (rounds, direct answer,
router). The **Retrieval** line is truthful to the branch: `structured` reads
`structured SQL over <schema>.<table>`, while retrieval strategies show their dense/sparse/hybrid
path with chunk count, rerank switch, reranker model and top count; when reranking is off it reads
"rerank off, all of them reach the prompt". Only the stores the strategy uses are listed (dense +
image embedding model for vector/image-vision; lexical for lexical; relational for structured;
both for hybrid and reasoning patterns). The **Memory** row reads `enabled · <n> s TTL` or
`none · <reason>`.

The Run panel also offers optional run-level overrides for retrieval count, rerank top K, rerank
on/off and prompt template. Leaving them blank uses the selected pipeline. Using identical
overrides across pipelines is the supported way to compare strategies without editing every
pipeline record. A pipeline with a guardrails config shows a notice that Offline Evaluation does
not apply guardrails; guardrail behavior lives in Guard Evaluation.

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
| `GET` | `/evaluate/pipelines/{pipeline_slug}/runs` | All runs made on one pipeline across its datasets |
| `GET` | `/evaluate/datasets/{dataset_id}/runs` | Runs of one dataset (including paired Core datasets; API callers) |
| `GET` | `/evaluate/datasets/{dataset_id}/coverage` | What the dataset's rows can score, before a run |
| `GET` | `/evaluate/runs/{run_id}/compare?against={baseline_id}` | Paired per-metric comparison with the baseline run on the same dataset |
| `GET` | `/evaluate/leaderboard?kind={single_turn|multi_turn}&pipeline_slugs={slug}&...` | Runs for one dataset kind across a Knowledge Product's RAG pipelines |
| `GET` | `/evaluate/leaderboard/compare?run_id={id}&against={baseline_id}` | Cross-pipeline comparison: aggregate metrics plus paired stats on shared dataset rows |

`POST /evaluate/runs` body: `{dataset_id, config}`. The page sends `pipeline_slug`, `sample_size`
(the clamped `effectiveRows` per profile), optional `seed`, `evaluation_tier` (`standard`, `fast`,
or `deep`), `row_concurrency`, `deep_judge_metrics`, `judge_model`, `paired_dataset_id` (Core
dataset) on the strategy dataset, and only the optional explicit overrides the operator chose
(`retrieve_limit`, `top_k`, `rerank_enabled`, `prompt_template_id`). The route resolves strategy,
stores, retrieval settings, models, session memory and active prompt from the pipeline slug
server-side. A blank seed draws a fresh random sample; a fixed seed reproduces the same rows for
baseline comparisons. `standard` runs the complete core metric suite, `fast` runs only
deterministic and lexical checks and records each skipped LLM metric with reason `tier_fast`, and
`deep` adds the heavy optional judge metrics (context entity recall, context utilization, noise
sensitivity) on top of standard.

## 4. Backend behaviour

**Run creation.** The route is `async def` and does five things before it enqueues:

1. Resolves the selected pipeline through `pipeline_slug` and uses its `rag_strategy`, store names,
   `retrieve_limit`, `rerank_enabled`, `rerank_model`, `top_k`, Knowledge Product embedding model,
   `model_settings`, session memory and active prompt template as the run defaults. Explicit
   request fields are run-level overrides. `retrieval_mode` is derived from the strategy and stores
   (`lexical` → `sparse`, both stores for hybrid/patterns → `hybrid`, etc.). For `image_vision`,
   the embedding model is the Knowledge Product's `image_embedding_model` (falling back to
   `text_embedding_model`), matching a live assistant turn.
2. Accepts every assistant strategy, including `image_vision`; resolves the pipeline's stores,
   retrieval settings and pair as above. The pipeline's `model_settings` are pinned into the run
   config so offline sampling (temperature, top_p, top_k, max_tokens) matches live turns.
3. Resolves the session-memory handle from `pipeline_slug`: `_resolve_assistant` returns
   `pipeline["_session_memory"]`, and the `(prefix, ttl)` tuple is written into the stored config.
   The Redis namespace never reaches the browser.
4. Resolves the judge and reranker against LiteLLM's own catalog (`GET /v1/model/info`): a name the
   proxy does not serve for that role is replaced by the live fallback, and the replaced name is
   stored on the run (`judge_model_replaced`, `rerank_model_replaced`). The judge, `ragas_enabled`
   and reranker that actually ran are pinned into the stored config, so a run can be read after the
   deployment changes. Defaults: judge/chat `og-muse-ember-1.1`, reranker
   `nvidia-nemotron-3.5-rerank-8b`, retrieval embeddings `nvidia-embed-nemo3.5-1B-multimodal`.
   RAGAS judge embeddings (`answer_relevancy`, `semantic_similarity`, `answer_correctness`) use
   `RAGAS_EMBEDDING_MODEL`, default `collab-embeddinggemma-2`.
5. Stores the run `queued` and enqueues `eval_worker.tasks.run_evaluation` on the RQ `eval` queue
   (default timeout 3600 s).

The route also resolves the selected pipeline's active prompt template (`_resolved_prompt_for`) and
pins its id, name, version number, commit SHA and rendered `system_prompt` into the run config. It
pins the resolved `generation_model`, the `deep_judge_metrics` switch and
`judge_same_as_generator` for the page's self-preference warning when the effective judge model
equals the pipeline's chat model.

**Worker.** `run_evaluation(run_id)` marks the run `running`, rebuilds a `PipelineConfig` from the
stored config including `strategy`, `stores`, `system_prompt` and `model_settings`, reads the items of the primary
strategy dataset and, when `config.paired_dataset_id` is set, the items of the paired Core dataset
as well. Each sampled row carries its source dataset id and `benchmark_scope` (`strategy` or
`core`); both datasets use the same `sample_size` and seed rule. The worker builds one
`SessionMemory` for the run when a prefix is present and calls
`evaluate_item(..., session_memory=...)` per row. Each row gets its own `PipelineConfig` copy with
empty history, so multi-turn replay cannot leak a previous row's conversation into another row,
and the run's pinned `ragas_enabled`, `evaluation_tier` and `deep_judge_metrics` values apply even if the
worker's deployment setting changed. Rows are scored concurrently in a thread pool: the run's
`row_concurrency` (default 4) controls how many rows are in flight at once, and each row's event
loop owns its judge client. In `fast` tier the worker skips every LLM-judge metric and records the
skip reason `tier_fast`, leaving retrieval, reranking, non-LLM context and lexical generation checks
complete. `items_total` is the sum of both profiles' sampled rows.
It aggregates each row into the overall metrics and into `aggregate_metrics.scopes[core|strategy]`,
then marks the run `completed`. A per-item exception is stored on that item as `failed` and the
loop continues; an unhandled error marks the run `failed`.

**A row runs the real pipeline.** `evaluate_item` calls **`RAGPipeline.chat`**, the path a live turn
takes. That is what makes `self_rag`, `corrective` and `adaptive` measurable: their grading,
revision and routing live in the pipeline. A multi-turn row replays its user turns through the
pipeline's own Redis memory, one `chat` call per turn, and clears the session in a `finally`.

| Strategy behaviour | Effect on a row |
|---|---|
| `self_rag` | Drops passages below `relevance_threshold` (default 0.5); an ungrounded answer is rewritten once |
| `corrective` | Drops the same; with nothing left it answers `NO_RELEVANT_PASSAGES_ANSWER` and returns no chunks |
| `adaptive` | Routes `no_retrieval` (direct answer), `single_step`, or `multi_step` iterative retrieval |
| `structured` | Generates and executes one read-only SQL query; returns one `chunk_type="structured"` result chunk |
| `image_vision` | Sends page images to the vision model; uses the image embedding model for retrieval |
| any mode | Rerank cuts to `effective_top_k()`: `top_k` when reranking is on, `retrieve_limit` when off |

A corrective abstention stores the strategy metrics (`abstention_rate`, grader keep/reject), its
`route`, and any custom metrics the row carries; Ragas context metrics are skipped because there
are no contexts. That is a correct reading of a refusal, not a failed row.

**Run statuses** are `queued`, `running`, `completed`, `failed`; **item statuses** are `pending`,
`completed`, `failed`. For a paired run `items_total` is the strategy dataset size plus the Core
dataset size; for a single-dataset run it is the dataset size. `items_completed` / `items_failed`
count run items, and a failed item never increments `items_completed`. A failed run stores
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
| `nonllm_context_recall` | share of the row's `reference_contexts` whose best retrieved passage similarity is above 0.5 (local `rapidfuzz` Levenshtein) |
| `nonllm_context_precision` | average precision over retrieved passages whose best reference passage similarity is at least 0.5 |
| `effective_query` | the standalone question a session turn was rewritten into; stored only when it changed |

With no expected sources the block is **empty**, not zero. Source matching is name-substring after
normalisation (URL `netloc + path`, otherwise basename), with an optional exact page comparison
(`metadata.page_index + 1`). A source is `{name}` or `{name, page}`: a page-less source matches any
page of that file, a paged source only that page. Structured RAG result chunks carry no document
page (`chunk_type="structured"`); when a synthetic row attaches page 1 to `sales_orders.csv`, the
structured chunk matches by source name because its evidence is a SQL row set, not a page.

The two `nonllm_*` keys score the dataset side of the retrieval block: they compare the retrieved
passages with the row's own gold passages (`reference_contexts`) and need no judge, so they run even
when `ragas_enabled` is false. They land in the retrieval block, are skipped with
`no_reference_contexts` on a row that carries none, and are skipped with `no_contexts` when the run
returned no passages.

### 5.2 Reranking

`compute_rerank_metrics(before, after, expected_sources, k_values)` returns `kendall_tau`,
`mrr_before`, `mrr_after`, `mrr`, `mrr_delta`, `mrr_before_at_k` (the retriever's MRR cut to the
reranker's depth, the only same-depth pair), `ndcg` (k = 5) and `ndcg_at_k` for each other k.
For `self_rag` and `corrective`, `after` is the chunk list **before** the relevance grader drops
passages, so rerank metrics measure the reranker rather than conflating it with reasoning-pattern
grading.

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
| `conversation_completeness`, `conversation_relevancy`, `knowledge_retention` | generated multi-turn transcript | multi-turn rows; one structured judge call grades all three |
| `context_utilization` | answer, post-rerank contexts | `deep_judge_metrics` on and contexts |
| `noise_sensitivity_relevant`, `noise_sensitivity_irrelevant` | answer, reference, contexts | `deep_judge_metrics` on, reference and contexts |

The RAG triad (`context_relevance`, `response_groundedness`, `answer_relevancy`) is merged into the
same `generation_metrics` block. `context_relevance` reads the question and the retrieved contexts;
`response_groundedness` reads the answer against its evidence. `answer_relevancy` reads only the
question and answer, so it scores even when a row returned no passages; reference-based generation
metrics likewise run without contexts. `faithfulness`, `context_relevance` and
`response_groundedness` are recorded as `no_contexts` on a contextless row. A skipped metric is
removed from the numeric block, not merely labelled, so a refusal row cannot leak context scores
into its means. For a multi-turn row the judge reads the rewritten `effective_query` when the
pipeline produced one, instead of a context-free follow-up sentence.

`factual_correctness` uses RAGAS `FactualCorrectness` claim-level NLI in both directions
(answer claims against the reference and reference claims against the answer). A terse
`ground_truth_answer` can score `0` when the generated answer adds true contextual detail (chart
title, report name, entity attribution) absent from the reference; a generated answer that omits
details present in an expanded reference lowers recall instead. Write complete factual ground-truth
answers; model output wording can still vary between runs and change this strict claim score.

Custom metrics, computed in-process with no judge and no `ragas_enabled`:

| Key | Definition |
|---|---|
 | `behavior_match` | 1.0 when the answer matches `metadata.expected_behavior` (`refuse_or_abstain` wants an abstention; every other value wants a real answer) |
 | `keypoint_coverage` | fraction of `metadata.keypoints_covered` values present in the answer; absent, not zero, when the row's keypoints are bare tags |
| `abstention_rate` | 1.0 when the row took the reasoning pattern's `abstained` route, otherwise 0.0 |
| `route_accuracy` | 1.0 when `adaptive_route` / `route` matches `metadata.expected_route`: `adaptive` expects `no_retrieval`/`single_step`/`multi_step` (or the `route` fallback), `self_rag`/`corrective` expect `normal`/`abstained` |
| `adaptive_rounds` | retrieval rounds actually run (`adaptive`) |
| `subquery_recall` | share of `metadata.expected_subqueries` matched by generated `adaptive_queries` |
| `sql_valid` | 1.0 when the structured path returned SQL without an execution error |
| `sql_exact_match` | normalised SQL equality against `metadata.expected_sql` |
| `execution_accuracy` | order-insensitive result-set equality against `metadata.expected_result` |
| `table_recall`, `column_recall` | share of `metadata.expected_tables` / `metadata.expected_columns` present in the structured result |
| `visual_citation_recall`, `visual_citation_precision` | page-aware source scores for `image_vision`: recall checks expected pages in the reranked visual evidence; precision checks pages cited as `Image N` in the answer against `expected_sources` |
| `over_refusal_rate`, `under_refusal_rate` | abstained when the row expects an answer / answered when it expects `refuse_or_abstain` (`metadata.expected_behavior`) |
 | `grader_keep_rate` | share of pre-grade passages kept by the relevance grader (`self_rag` / `corrective` only) |
 | `grader_reject_rate` | share of pre-grade passages rejected by the relevance grader |
 | `grounding_rate` | 1.0 when the self-reflective grounding verdict is GROUNDED, 0.0 when UNGROUNDED |
 | `revision_rate` | 1.0 when the self-reflective answer was revised once, otherwise 0.0 |

The per-row `route` string (`normal` / `abstained`) is stored beside these metrics and feeds the
OTel trace; the aggregate keeps the numeric `abstention_rate`.

Optional strategy extension fields live in row `metadata`; top-level JSON/JSONL keys with these
names fold into `metadata` on import, and CSV columns arrive as strings. Absent expected fields are
recorded as explicit skips, never zeroed: `no_expected_route`, `no_expected_subqueries`,
`no_expected_sql`, `no_expected_result`, `no_expected_tables`, `no_expected_columns`. A
strategy-neutral Core dataset therefore keeps scoring the unified core metrics while the strategy
panel still says which check could not run.
`ChatResult` carries the extra execution fields (`adaptive_route`, `adaptive_queries`,
`adaptive_rounds`, `structured_sql`, `structured_rows`, `structured_columns`, `structured_tables`,
`structured_error`) per row for these metrics and diagnostics.

Stage timings are copied from the pipeline: `retrieve_ms` in retrieval, `rerank_ms` in reranking,
`generate_ms`, `grade_ms`, `grounding_ms`, `revise_ms` and `total_ms` in generation. `total_ms`
includes all reasoning-pattern stages. Provider usage is copied too when reported:
`prompt_tokens`, `completion_tokens` and `total_tokens` land in the generation block and feed the
run aggregate and trace metadata. The deep diagnostics (`ContextUtilization`, `NoiseSensitivity`)
are off unless `deep_judge_metrics` is checked or pinned on the run config; they are claim-heavy
judge calls kept for deliberate audits.

### 5.4 Skip reasons and coverage

A metric that cannot run is recorded by name with a reason in the block's `skipped` map, so it is
absent from the means instead of averaging in as a zero:

| Reason | Applies to | When |
|---|---|---|
| `no_expected_sources` | every retrieval and rerank metric | the row has no expected sources |
| `no_reference` | every judge retrieval and judge generation metric | the row has no ground-truth answer |
| `no_reference_contexts` | `nonllm_context_recall`, `nonllm_context_precision` | the row carries no gold passages |
| `no_contexts` | every passage-reading metric: LLM/non-LLM context precision/recall, `faithfulness`, `context_relevance`, `response_groundedness` | the run produced no reranked passages |
| `refusal_row` | those same passage-reading metrics | `metadata.expected_behavior` is `refuse_or_abstain`, so the row aims at no passage |
 | `judge_timeout` | the metric whose judge call timed out | the proxy or upstream did not answer before the client gave up |
 | `judge_error` | the metric whose judge call raised | an invalid or failed judge response (schema, transport, parse) |
 | `not_reasoning_strategy` | grader/grounding/revision strategy metrics | a plain retrieval strategy does not grade passages |
 | `not_self_reflective` | grounding/revision metrics | a corrective strategy does not check or revise grounding |
 | `grader_fail_open` | grader keep/reject metrics | the relevance grader failed open and kept every passage |
 | `grader_unavailable` | grader keep/reject metrics | the relevance grader produced no verdict |
 | `grounding_unavailable` | grounding/revision metrics | the self-reflective check did not produce a verdict |
| `image_evidence_not_in_text_context` | LLM and non-LLM context metrics plus `context_relevance` and `response_groundedness` on `image_vision` | visual answers have no text passages; reference, custom and visual citation metrics still run |
| `route_unavailable` | `route_accuracy` | the pipeline did not expose an adaptive or route result |
| `no_adaptive_queries` | `subquery_recall` | adaptive ran no subqueries |
| `no_expected_route` | `route_accuracy` | row metadata has no `expected_route` |
| `no_expected_subqueries` | `subquery_recall` | row metadata has no `expected_subqueries` |
| `no_expected_sql` | `sql_exact_match` | row metadata has no `expected_sql` |
| `no_expected_result` | `execution_accuracy` | row metadata has no `expected_result` |
| `no_expected_tables` | `table_recall` | row metadata has no `expected_tables` |
| `no_expected_columns` | `column_recall` | row metadata has no `expected_columns` |
| `no_expected_pages` | `visual_citation_recall`, `visual_citation_precision` | expected sources carry no page number |
| `no_visual_citations` | `visual_citation_precision` | the answer cites no `Image N` reference |
| `incorrect_label` | LLM context precision/recall | the row is labelled `incorrect` |
| `unanswerable_category` | LLM context precision/recall | the row category is `out_of_corpus` or `unanswerable` |
| `ragas_disabled` | every RAGAS judge metric | the run has `ragas_enabled=false` outside the fast tier |

A judge failure is recorded, not hidden: the metric is absent from the mean **and** its name
carries `judge_timeout`/`judge_error`, so the run shows the measurement gap. The aggregate adds
`judge_failures` (count) and `judge_error_rate` (failures over failed plus scored judge metrics).

**Coverage preview.** `GET /evaluate/datasets/{dataset_id}/coverage` reads the dataset's rows and
returns counts (`rows_with_ground_truth`, `rows_with_expected_sources`,
`rows_with_reference_contexts`, `rows_with_turns`), a predicted status (`full` / `partial` / `none`)
for each scoreable family (`retrieval`, `rerank`, `context_llm`, `context_nonllm`,
`generation_reference`, `custom`), and warnings. The page fetches it when the dataset, profile or
kind changes and renders `Core profile coverage` and `Strategy profile coverage` lines under the
kind radios with `<n>/<total> sources · <n>/<total> reference contexts · <n>/<total> answers` plus
an `alert alert-warn` per warning (for example a multi-turn row warning or
`2 of 2 rows have no reference contexts: non-LLM context metrics will be skipped for those rows.`).
A dataset that cannot score retrieval or context metrics therefore says so before a run starts.
Nothing is blocked: the preview only states what the rows carry. It lives in
`eval_core/coverage.py::preview_coverage`, a pure function over row dicts.

The aggregate groups each stage's mean, and when the key ends in `_ms` also `p50_<key>` and
`p95_<key>`. With more than one row it also carries `stderr_<key>` and `ci95_low_<key>` /
`ci95_high_<key>`, so a mean over three rows reads as an estimate rather than a fact. It carries a
`coverage` block per stage: the number of rows each metric could score. A partial metric can have
both a mean and a skip reason from rows that lacked the input; the UI labels that cell
**`Partial · <reason>`** beside its `n/total` coverage and reserves **Not scored** for no value.
The page prints the interval under the mean and hides `stderr_`/`ci95_` from the card grid.

**Strategy checks in the UI.** The selected-run overview renders a dedicated **Strategy checks**
panel containing every strategy metric appropriate to the run's strategy: `abstention_rate`,
grader keep/reject, grounding/revision, plus `route_accuracy` and `subquery_recall` for adaptive /
reasoning, `sql_valid`, `sql_exact_match`, `execution_accuracy`, `table_recall`, `column_recall`
for structured, and visual citation metrics for image vision. Values with coverage are shown
beside skips. Legacy runs that predate a check show **Not scored · not recorded in this run**
(`not_recorded`) instead of hiding the row. Run detail's Full metrics details shows the same
strategy metrics by default (without enabling the diagnostics checkbox); the Core/Strategy
profile table and the Leaderboard comparison include strategy metrics by default as well.

`aggregate_run_metrics` returns:

```
{
  "retrieval":  { "mean_mrr", "mean_map", "mean_precision_at_5", ...,
                  "mean_nonllm_context_recall", "mean_nonllm_context_precision",
                  "stderr_mrr", "ci95_low_mrr", "ci95_high_mrr",
                  "p50_retrieve_ms", ... },
  "reranker":   { "mean_mrr_before", "mean_mrr_after", "mean_mrr_delta", "mean_kendall_tau",
                  "mean_ndcg", ..., "p50_rerank_ms", ... },
  "generation": { "mean_faithfulness", "mean_answer_relevancy", "mean_answer_correctness",
                  "mean_context_relevance", "mean_response_groundedness", "mean_bleu", ...,
                  "p50_generate_ms", "p95_total_ms", ... },
  "coverage":   { "retrieval": { "mrr": n, ... }, "reranker": {...}, "generation": {...} },
  "categories": { "<question_type>": { <same blocks>, "coverage", "item_count" } },
  "skipped":    { "<metric>": "<reason>" },
  "judge_failures": n,
  "judge_error_rate": 0.0-1.0 | null,
  "item_count": n,
  "config":     { ... }
}
```

BLEU, ROUGE and chrF stay in the stored generation block but are hidden from the headline KPI grid:
they are string-overlap proxies, not a quality signal for a RAG answer.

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

### 5.6 Paired run comparison

`GET /evaluate/runs/{run_id}/compare?against={baseline_id}` pairs the two runs' completed rows by
dataset item id and, for every numeric metric present in both runs, reports the candidate-minus-
baseline mean delta, a paired bootstrap 95% CI and a two-sided sign-flip p-value from
`eval_core.statistics.compare_run_blocks`. Runs from different datasets are rejected with
`422 DIFFERENT_DATASET`; unmatched rows and non-numeric entries are ignored, so a comparison never
invents a delta. The page shows the paired line beside the unpaired aggregate delta when a baseline
is chosen, and the optional sample seed makes the sampled row set reproducible for that comparison.

### 5.7 Knowledge Product leaderboard

`/leaderboard` is the separate **RAG Performance Leaderboard** page. Pick a Knowledge Product, then
choose single-turn or multi-turn runs. The page fetches every run for that product's linked
pipelines and dataset kind through `GET /evaluate/leaderboard` and sorts best-to-worst by default.
Each row shows the pipeline, strategy, dataset, overall/stage quality scores, total latency, status
and creation time; selecting two runs loads `GET /evaluate/leaderboard/compare`.

Quality scores are client-computed from the stored aggregates: each stage averages its scored
headline quality metrics, excluding latency, token counts and signed MRR gain; overall averages the
available stage scores. The comparison panel shows aggregate deltas for Overall, Core profile and
Strategy profile scopes, and paired bootstrap statistics over dataset row IDs shared by both runs
(useful when two strategy pipelines share the same Core profile dataset). Unlike the same-dataset
compare endpoint, cross-pipeline comparison allows different strategy datasets of the same kind.

## 6. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `golden_datasets`, `golden_dataset_items` | yes | no (authored on the dataset pages) |
| `dataset_profiles` and versions (profile link, active version) | yes | no |
| `evaluation_runs`, `evaluation_run_items` | yes | yes |
| `pipelines`, Knowledge Products, stores | yes | no |
| Redis session keys | replay and append during a multi-turn run | cleared in `finally` |

Run config defaults: `k_values` `[1, 3, 5, 10]`, `sample_size` null (1–500), `seed` null,
`evaluation_tier` `standard`, `row_concurrency` 4, `deep_judge_metrics` false, `rag_mode` `normal`,
`self_corrective_max_loops` 3, `router_enabled` false. A paired run also stores
`paired_dataset_id` (the Core dataset); both datasets are listed by
`GET /evaluate/datasets/{id}/runs`. The route pins the selected pipeline's prompt template id, name,
version, commit and rendered `system_prompt` into the stored config.

## 7. Limits and notes

- `image_vision` rows skip LLM/non-LLM context metrics plus `context_relevance` and
  `response_groundedness` (`image_evidence_not_in_text_context`); reference generation, custom
  checks and visual citation metrics still score. Strategy extension metrics are always reported:
  they score when the optional metadata fields exist, otherwise they appear as explicit
  `no_expected_*` skips. Gold SQL is compared as text/result data and is not executed against the
  product database.
- A multi-turn dataset needs an enabled Redis destination on the pipeline's Knowledge Product. A slug
  that resolves to a product without one runs stateless, whatever the dataset kind.
- Judge output budget is 35000 tokens (`JUDGE_MAX_TOKENS`). A failed judge call is recorded as
  `judge_timeout`/`judge_error` instead of disappearing without a reason; very long strategy
  answers can still exhaust a reasoning judge's output budget, so read `skipped` on those rows.
- `rag_mode`, `self_corrective_max_loops` and `router_enabled` remain in the run config but are not
  `PipelineConfig` fields, so they have no effect.
- Offline runs share the `eval` queue with per-message chat metrics on one worker; a backlog of
  `compute_chat_metrics` jobs delays them.
- A worker started before a change to `eval_core` keeps the old code; restart it after such a change.
- `eval_row_concurrency` defaults to **4**. Each row's event loop owns its own `AsyncOpenAI`
  judge client and closes it when the loop ends, so concurrent worker threads no longer share one
  httpx pool across loops. A run-level `row_concurrency` overrides it; lower it to `1` or `2` for a
  rate-limited judge endpoint.
- `evaluation_tier` is `standard` by default. `fast` skips all LLM-judge calls (triad, faithfulness,
  answer correctness, factual correctness, context precision/recall, bleu/rouge/chrF) and marks them
  `tier_fast`; use it for quick retrieval/regression checks. `deep` turns on the optional heavy
  judge metrics on top of standard. `standard` and `deep` can still record `judge_error` or
  `judge_timeout` skips per row, which the coverage column makes visible instead of hiding.
- The worker's stdout pipe can stall a run: one worker blocked after writing the last log line of a
  row. Run the worker under a supervisor that drains output to a file (or `> worker.log 2>&1`), not a
  terminal that may stop reading.
- `ragas_context_entity_recall_enabled` defaults to **false**: the LLM `context_entity_recall` is
  omitted unless enabled (it was slow and could exhaust a reasoning judge's budget). The judge-free
  `nonllm_context_recall` / `nonllm_context_precision` pair scores the row's `reference_contexts`
  and runs with the judge off.
- `factual_correctness` is strict claim-level NLI over the answer and `ground_truth_answer`, not a
  semantic tolerance check; keep ground truth as a complete factual answer and do not treat a `0`
  as a failed judge when the verdicts parsed and `judge_failures` is `0`.
- Offline runs use the pipeline's retrieval strategy, stores, models (including
  `image_embedding_model` for `image_vision` and `model_settings` sampling), session memory and
  active prompt template. They still **do not apply the pipeline's guardrails config**: guardrail
  behaviour is measured live or by Guard Evaluation; create a dataset case and run Guard
  Evaluation for safety. When comparing strategies, use the Optional fair-comparison overrides
  (retrieval count, rerank top K/on-off, prompt template) and a judge model different from the
  pipeline's generator where possible.
- `deep_judge_metrics` is off by default; context utilization and noise sensitivity add several
  judge calls per row and are meant for targeted audits. When the effective judge model equals
  the pipeline's chat model, the page warns about self-preference bias; prefer a separate judge for
  release comparisons.
- A blank **Sample seed** draws a new random row sample on every run; setting the same seed
  reproduces the sample for paired baseline comparisons.
- The page's **Rows to test** starts at **3** for every profile (the value is not stored on the
  dataset); a dataset smaller than the requested count is scored whole. For paired runs the page
  computes `effectiveRows = min(Rows to test, strategy rows, Core rows)`, displays that count for
  each profile (`effectiveRows` Core + `effectiveRows` strategy = `2 × effectiveRows` total), and
  sends `sample_size = effectiveRows`; the worker samples that count from each dataset.
- Both a Core profile and a pipeline-linked strategy profile with an active dataset of the chosen
  kind are required to start a paired run; the page disables the button and names the missing side
  otherwise. The source toggle filters both sides, and each run belongs to either single-turn or
  multi-turn; runs from the two kinds remain separate in the pipeline-scoped Runs table.
- Synthetic rows do not emit `question_type` or `category` metadata, so the per-category aggregate
  is empty unless `additional_metadata` supplies one. Synthetic rows emit `expected_behavior`, not
  SQL/route/subquery ground truth; optional strategy checks stay explicit skips until the Dataset
  Validator row editor (or upload) supplies them.
