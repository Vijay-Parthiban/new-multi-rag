# Offline Evaluation: what Uploaded and Synthetic datasets can and cannot score

Answer to the question: yes, both dataset sources run, and no, neither gives complete coverage
today. Three gaps decide the answer, all verifiable in the scorer: the gold context column is
stored but never scored, a synthetic row names one source file and no page, and a multi-turn row
is graded on its last answer only.

**Re-verified 2026-12-01** against the current tree: `runner.py` still gates on
`no_expected_sources` / `no_reference` / `no_contexts`; `reference_context` still has no reader
outside the parser; `synthesis.py` still writes `expected_sources: [group.file_key]` with no page;
`_run_conversation` still scores only the final result. The design set records the same state in
`design/10-evaluation-spec.md`.

## What the evaluator needs, per metric family

| Metric family | Needs | Where it comes from |
|---|---|---|
| Retrieval formula metrics (`precision/recall/hit/ndcg_at_k`, `mrr`, `map`) | `expected_sources` | dataset row |
| Rerank metrics (`ndcg*`, `mrr_before/after`) | `expected_sources` | dataset row |
| Context precision / recall / entity recall (LLM judge) | retrieved contexts + `ground_truth_answer` | run + dataset row |
| Faithfulness, answer relevancy (triad) | question + answer + retrieved contexts | run |
| Answer correctness, semantic similarity, factual correctness, BLEU/ROUGE/chrF | `ground_truth_answer` | dataset row |
| Custom checks (`behavior_match`, `keypoint_coverage`) | `metadata.expected_behavior`, `metadata.keypoints_covered` | dataset row |
| Multi-turn | `turns` replayed through the pipeline; the last answer is scored | dataset row |
| Latency | pipeline timings | run |

A metric with a missing input is written into its block's `skipped` map with a reason
(`no_expected_sources`, `no_reference`, `no_contexts`), never as a zero
(`runner.py:184-196`). The aggregate carries coverage per stage, so the page can say how many rows
each score used.

## Coverage matrix

| Metric family | Synthetic single-turn | Synthetic multi-turn | Uploaded, question + answer only | Uploaded, with sources and gold context |
|---|---|---|---|---|
| Retrieval / rerank | Partial: one gold file, no page | Partial: same | Not scored | Full, when `source_doc_id` is filled |
| Context precision / recall / entity recall | Full | Last turn only | Full | Full |
| Faithfulness / answer relevancy | Full | Last turn only | Full | Full |
| Correctness / similarity / BLEU / chrF | Full | Last turn only | Full | Full |
| Custom checks | Only when metadata carries the keys | Same | Only when the columns exist | Same |
| Multi-turn replay | n/a | Full replay, final answer scored | n/a | n/a |
| Latency | Full | Full | Full | Full |

"Partial" for retrieval is structural, not a bug: a synthetic row's `expected_sources` is
`[group.file_key]`, the file the context came from (`synthesis.py:359, 387`). At k=10 with ten
retrieved passages, `precision@10` counts every other relevant file as a miss because the row
names one. Recall of that one file is correct.

## Measured in the running deployment (2026-12-01)

| Dataset source | Run | Retrieval coverage | Result |
|---|---|---|---|
| Synthetic single-turn (`Résumé synthetic smoke v6 · single`, 3 rows) | completed | 3 rows per retrieval metric | `hit_at_1 = 1.0`, `map = 0.736`, generation block populated |
| Uploaded CSV (`Résumé manual set v1 · single-turn`, 1 row) | completed | 0 rows: every retrieval metric `no_expected_sources` | Only the judge and latency blocks scored; the row's `expected_sources` is `[]` |
| Uploaded multi-turn (`Résumé manual set v1 · multi-turn`, 4 rows) | completed | none | No retrieval keys; the final answer is scored |

The uploaded CSV shows the failure mode in the wild: a file that looks complete, whose gold
sources were never filled, produces a run with no retrieval or rerank score at all. The aggregate
still reports `retrieve_ms` coverage, because latency is a numeric key in the same block; per-metric
coverage separates the two.

### After the gold-passage change (2026-12-09)

`GET /evaluate/datasets/a888476c…/coverage` on the 2-row *Coverage check 2026-12-01* set (each row
has `{name: "resume3.pdf", page: 1}` and one or two gold passages) returned
`rows_with_expected_sources = 2`, `rows_with_reference_contexts = 2`, `predicted = {retrieval:
full, rerank: full, context_llm: full, context_nonllm: full, generation_reference: full, custom:
none}`, no warnings.

Run `ccd28989-1bea-4339-b092-fceb6da3d190` on that set (`pipeline_slug: resume-q-a`,
`rerank_enabled: false`, `sample_size: 2`, `seed: 7`) completed 2/2 rows. The retrieval block now
carries `mean_nonllm_context_recall = 0.0` and `mean_nonllm_context_precision = 0.0` at
`coverage.retrieval = 2` for each, and neither item has a context skip. The zeros are a retrieval
miss, not a metric failure: the gold awards passage is absent from the 20 returned passages, and the
same pair scores 1.0/1.0 when the gold passages are used as the retrieved list.

On the uploaded *Résumé manual set v1 · single-turn* set (1 row, no sources, no gold passages) the
same endpoint returns `predicted = {retrieval: none, rerank: none, context_nonllm: none,
context_llm: full, generation_reference: full, custom: none}` with the no-sources and
no-reference-contexts warnings; the page renders both under the kind radios.

## The three gaps, with evidence

1. **`reference_context` is never scored.** A CSV's `context`/`reference_contexts` column is
   normalised into `metadata.reference_context` (`dataset_schema.py:294, 486-488`), and nothing
   reads that key afterwards. Every judge metric is built from the retrieved contexts and the
   reference *answer* (`runner.py:181-206`). RAGAS itself supports both: LLM context recall uses
   `reference` as a proxy, while `NonLLMContextRecall` compares `retrieved_contexts` with
   `reference_contexts`. The platform only ever exercises the first.
2. **Synthetic rows carry one file and no page.** `expected_sources: [group.file_key]`, where
   `file_key` falls back to the chunk's `source_locator` (`synthesis.py:169, 359`). The chunk
   payload holds `page_index`, but the row does not. The synthetic metadata does keep the gold
   texts (`source_contexts`), but the scorer reads `metadata.reference_context` only — not this
   key — so the passages that generated the question are unused at scoring time.
3. **Multi-turn is a replay, not a conversation metric.** The evaluator replays the user turns
   through the pipeline, keeps the transcript, and scores the last answer with the single-turn
   metrics (`runner.py:75-81, 120-124`). There is no topic-adherence, turn-consistency or
   per-turn score, which is what RAGAS's multi-turn metrics are for. A dataset of conversations
   therefore reports the same metric set as a dataset of last questions.

Two smaller gaps:

- **Low-quality synthetic rows are not filtered.** DeepEval scores each golden's context and
  input quality and the platform stores both in metadata (`synthesis.py:336-352`), but no run
  filters or reports rows below a threshold. DeepEval's own guidance says synthetic data should
  be inspected and edited.
- **Confidence intervals are absent.** Coverage per stage is reported, standard errors are not.
  With three rows and one judge, a 0.1 difference is noise.

## What this means in practice

- Synthetic single-turn datasets are the right input for generation and judge coverage today:
  question, reference answer and retrieved contexts are all present.
- Uploaded datasets are the only source that can give full retrieval coverage, and only when the
  file carries `source_doc_id`. A CSV with `question,ground_truth_answer` looks valid and silently
  loses every retrieval and rerank metric; the page shows it as "Not scored", not as zeros.
- Neither source gives a conversational signal for multi-turn datasets, and neither uses the gold
  passages a CSV or the synthesizer already carries.

## Recommended changes, in order

1. Feed `metadata.reference_context` into the judge path as `reference_contexts`, and add the
   non-LLM context precision/recall pair that consumes it. This turns the gold-context column and
   the synthesizer's own contexts into real scores.
2. Write page-level synthetic sources: `{name: basename(file_key), page: page_index + 1}`, taken
   from the group's first chunk. This makes `_p<page>` matching (`source_match.py:44-58`) work for
   synthetic rows.
3. Keep the group's files as a list rather than one, so `precision@k` stops penalising other
   files that are equally relevant.
4. Add a multi-turn metric block: per-turn faithfulness, or RAGAS `MultiTurnSample` metrics, and
   show it as its own stage.
5. Filter synthetic rows below `synthetic_input_quality < 0.5` at import, or report the count.
6. Document the required CSV columns per metric family on the Uploaded Datasets page.

## Sources

- RAGAS, Context Recall: the LLM metric uses `reference` as a proxy for reference contexts, the
  non-LLM metric compares against `reference_contexts`.
  https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall
- RAGAS, Testset generation for RAG: a generated sample carries a question, a reference answer and
  the reference contexts from the corpus.
  https://docs.ragas.io/en/stable/getstarted/rag_testset_generation/
- DeepEval, Golden Synthesizer: goldens carry `context` and `expected_output`, no `actual_output`,
  multi-turn goldens do not generate turns, and synthetic data should be inspected.
  https://deepeval.com/docs/golden-synthesizer
- Code anchors: `libs/eval-core/src/eval_core/runner.py` (scoring gates, multi-turn replay),
  `dataset_schema.py` (normalisation), `source_match.py` (gold source matching),
  `synthesis.py` (synthetic row shape).
