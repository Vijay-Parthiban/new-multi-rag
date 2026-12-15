# Provenance — offline-eval-dataset-coverage-brief.md

Produced 2026-12-01, re-verified 2026-12-01 after the guard-evaluation merge. Every claim traces to
a code anchor or a public page below.

## How the evidence was gathered

| Step | Action | Used for |
|---|---|---|
| Read the schema | `read` on `dataset_schema.py:1-200, 260-330, 360-500` | field rules, aliases, reference_context |
| Read the scorer | `read` on `runner.py:120-260` | metric gates, skip reasons, multi-turn replay |
| Read source matching | `read` on `source_match.py:1-90` | name normalisation, `_p<page>` split |
| Read the synthesizer | `read` on `synthesis.py:160-190, 330-400`; `grep` for `file_key` | synthetic row shape |
| Read the write path | `read` on `tasks.py:460-580` | JSONL file, storage key, DB rows |
| Read the run request | `grep` on `evaluate.py` | `sample_size` default, dataset kind |
| Read custom metrics | `read` on `custom_metrics.py:134-155` | metadata-driven checks |
| Web | RAGAS context recall page, RAGAS testset generation page, DeepEval synthesizer page | [W1]-[W3] |

## Claim → evidence

| Claim | Evidence | Type |
|---|---|---|
| Retrieval and rerank metrics need `expected_sources` | `runner.py:186-189` (`no_expected_sources`) | code |
| Judge retrieval and generation metrics need a reference answer | `runner.py:190-192` (`no_reference`), `181-206` | code |
| A metric with no input is absent with a reason, never zero | `runner.py:184-196, 224-228` | code |
| Context precision/recall/entity recall skip when no contexts | `runner.py:193-195` | code |
| The CSV `reference_context` column becomes `metadata.reference_context` | `dataset_schema.py:294, 486-488` | code |
| Nothing reads `metadata.reference_context` at scoring time | `grep -rn reference_context libs apps` returns only `dataset_schema.py` and one comment in `dataset_profiles.py` | code |
| RAGAS LLM context recall uses `reference` as a proxy; non-LLM uses `reference_contexts` | [W1] | web |
| The judge call receives retrieved contexts plus `ground_truth` | `runner.py:198-206` | code |
| Faithfulness/answer relevancy are in the triad, not gated by a reference | `runner.py:198-206`, `ragas_client.py:542-581` | code |
| Custom checks read `expected_behavior` and `keypoints_covered` | `custom_metrics.py:143-153` | code |
| A multi-turn row replays user turns and scores the last answer | `runner.py:75-81, 120-124, 252` | code |
| `generated_turns` is stored for audit, not scored | `runner.py:49, 252` | code |
| A synthetic row's `expected_sources` is one file key | `synthesis.py:359, 387` | code |
| `file_key` falls back to the chunk's `source_locator` | `synthesis.py:169` | code |
| The synthetic row keeps the gold passages as `source_contexts` | `synthesis.py:331-352` | code |
| Synthetic quality scores are stored but never filtered | `synthesis.py:336-352`; no threshold read in `runner.py` | code |
| Gold sources are matched by basename and optional `_p<page>` | `source_match.py:15-24, 40-70` | code |
| The synthetic store writes canonical JSONL and one DB row per item | `tasks.py:550-580`; `dataset_items_to_jsonl` | code |
| `sample_size` defaults to None, so a run covers the whole dataset | `evaluate.py:66-69` | code |
| A generated RAGAS testset carries question, reference and reference contexts | [W2] | web |
| DeepEval goldens carry `context` and `expected_output`, not `actual_output`; synthetic data should be inspected | [W3] | web |
| DeepEval multi-turn goldens do not generate turns | [W3] | web |

## Re-verification (2026-12-01)

| Run | Command | Result |
|---|---|---|
| Skip gates still present | `rg no_expected_sources\|no_reference\|no_contexts runner.py` | lines 187, 190, 193 |
| `reference_context` still unread | `rg reference_context libs apps` | only `dataset_schema.py` plus one comment in `dataset_profiles.py` |
| Synthetic gold is still one file key | `rg '"expected_sources"' synthesis.py` | lines 359 and 387, `[group.file_key]` |
| Multi-turn still scores the final result only | `rg generated_turns\|_run_conversation runner.py` | replay at 75-81, score at 132, transcript stored at 49/252 |

## Measured evidence (2026-12-01)

| Claim | Evidence |
|---|---|
| A synthetic single-turn run scores retrieval | `evaluation_runs` row `1d078261-27a6-490c-a190-c0357013d310`, `aggregate_metrics.retrieval.mean_hit_at_1 = 1.0`, coverage counts 3 |
| An uploaded CSV with no gold sources scores no retrieval metric | run on `Résumé manual set v1 · single-turn`: every retrieval key in `retrieval_metrics.skipped` reads `no_expected_sources`; the item's `expected_sources` is `[]` |
| Uploaded multi-turn rows score no retrieval block | latest completed run on `Résumé manual set v1 · multi-turn` has no retrieval keys in its aggregate |
| Coverage counts numeric keys per metric, so latency appears beside skipped metrics | `evaluation_repository.aggregate_run_metrics` collects keys with `isinstance(v, (int, float))` and counts them per key |
| The non-LLM pair scores in a live run | `evaluation_runs` `ccd28989-1bea-4339-b092-fceb6da3d190`, `aggregate_metrics.retrieval.mean_nonllm_context_recall = 0.0`, `mean_nonllm_context_precision = 0.0`, `coverage.retrieval.nonllm_context_recall = 2`; both `evaluation_run_items` rows carry `nonllm_context_recall`/`nonllm_context_precision` and no `skipped` entry |
| The zero is a retrieval miss, not a metric defect | the same two lists through `calculate_nonllm_context_async` score 0.0/0.0; replacing the retrieved list with the gold passages scores 1.0/1.0 |
| The coverage endpoint reports the new field | `GET /evaluate/datasets/a888476c…/coverage` on the 2-row coverage-check set returns `rows_with_reference_contexts = 2`, `predicted.context_nonllm = full`, no warnings |

## Not verified by execution

- No uploaded CSV with `source_doc_id` was run in this session. Its retrieval coverage is stated
  from `source_match.py` and `runner.py`, not from a fresh run.
- No synthetic dataset version was regenerated here. The synthetic evidence comes from runs
  already stored in the deployment; the row shape is read from the writer that produced them.
- The line anchors are from the working tree on 2026-12-01 and may move after edits.

## External sources

| Id | URL | Claim |
|---|---|---|
| W1 | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall | LLM context recall uses the reference answer; non-LLM uses reference contexts |
| W2 | https://docs.ragas.io/en/stable/getstarted/rag_testset_generation/ | A generated testset row carries the question, reference and reference contexts |
| W3 | https://deepeval.com/docs/golden-synthesizer | Goldens carry context and expected output; synthetic data needs inspection; multi-turn turns are not generated |
