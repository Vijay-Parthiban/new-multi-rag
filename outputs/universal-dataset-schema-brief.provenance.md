# Provenance — universal-dataset-schema-brief.md

Produced 2026-12-01. The schema proposal is a design decision; every requirement it maps to is
traced to code or a public page below.

## How the evidence was gathered

| Step | Action | Used for |
|---|---|---|
| Read the schema | `read` on `libs/eval-core/src/eval_core/dataset_schema.py` | field set, aliases, `reference_context` handling |
| Read the scorer | `read` on `runner.py:120-260` | skip gates, judge inputs, multi-turn replay |
| Read the judge | `grep`/`read` on `ragas_client.py:184-360` | which RAGAS metrics run and their inputs |
| Read the producers | `read` on `synthesis.py:330-400`, `dataset_validator.py:140-200`, `uploaded_datasets.py` | what each writer emits today |
| Read the aggregate | `read` on `evaluation_repository.aggregate_run_metrics` | per-metric coverage semantics |
| Web | RAGAS eval sample, RAGAS context recall, RAGAS testset generation, DeepEval synthesizer | framework field sets |

## Claim → evidence

| Claim | Evidence | Type |
|---|---|---|
| Retrieval and rerank metrics need `expected_sources` | `runner.py` skip map `no_expected_sources` | code |
| LLM context metrics need a reference answer and contexts | `runner.py` skips `no_reference`, `no_contexts`; `calculate_retrieval_ragas_async` takes `reference` | code |
| Faithfulness and answer relevancy need no reference | `calculate_generation_ragas_async` inputs; triad call in `runner.py` | code |
| Reference-based generation metrics need `ground_truth_answer` | same skip map | code |
| Custom metrics read `metadata.expected_behavior` and `metadata.keypoints_covered` | `custom_metrics.py:134-155` | code |
| The CSV `context` column becomes `metadata.reference_context` | `dataset_schema.py:294, 486-488` | code |
| Nothing reads `reference_context` at scoring time | repo-wide grep: only `dataset_schema.py` and a comment in `dataset_profiles.py` | code |
| The synthetic writer emits one source file and no page | `synthesis.py:359, 387` `expected_sources: [group.file_key]`; `file_key` from `synthesis.py:169` | code |
| The synthetic writer stores the gold passages as `source_contexts` | `synthesis.py:331-352` | code |
| The validator writes question, answer, sources, turns and metadata, with no reference contexts and no page | `dataset_validator.py:140-200` | code |
| The canonical JSONL writer omits any context field | `dataset_items_to_jsonl` writes question, answer, sources, metadata, turns | code |
| Coverage counts numeric values per metric | `evaluation_repository.aggregate_run_metrics` | code |
| RAGAS `SingleTurnSample` holds user_input, retrieved_contexts, response, reference; `MultiTurnSample` holds a message list | [W1] | web |
| RAGAS non-LLM context recall compares retrieved contexts with `reference_contexts`; the LLM variant uses `reference` | [W2] | web |
| DeepEval goldens carry `context` and `expected_output` | [W3] | web |
| A generated RAGAS testset row carries question, reference and reference contexts | [W4] | web |

## External sources

| Id | URL | Claim |
|---|---|---|
| W1 | https://docs.ragas.io/en/stable/concepts/components/eval_sample | SingleTurnSample and MultiTurnSample fields |
| W2 | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall | Reference proxy versus reference-context comparison |
| W3 | https://deepeval.com/docs/golden-synthesizer | Golden fields: context, expected output |
| W4 | https://docs.ragas.io/en/stable/getstarted/rag_testset_generation/ | Testset row fields |

## Not verified by execution

- The schema v2 was not implemented in this session. Every "coverage under v2" cell is a design
  consequence of the mapped fields, not a measured run.
- The RAGAS 0.4 `metrics.collections` package exposes the LLM context metrics the code imports; the
  docs show the non-LLM variants under the legacy `ragas.metrics` API. Whether a collections
  equivalent exists in the installed version was not checked, so the brief leaves the
  implementation choice (RAGAS class or local overlap) open.
- The claim that a validator run can supply reference contexts assumes it stores the passages it
  fetched for the graded turn; the current writer does not, so this is part of the proposed change.

## Decisions taken (not web claims)

1. Keep `reference_contexts` in the row metadata (JSONB) rather than add a column; the accessor
   hides storage, and no query filters on it today.
2. Keep the LLM context metrics and add the non-LLM family beside them; they answer different
   questions and the second is cheap.
3. Treat missing optional fields as warnings plus predicted coverage, never as import errors, to
   keep partial datasets usable.
