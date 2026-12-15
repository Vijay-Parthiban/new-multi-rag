# One dataset schema for every producer: complete offline-evaluation coverage

## The question

Can synthetic, uploaded and validator-produced datasets share one schema that gives the Offline
Evaluation complete coverage, instead of coverage depending on which feature produced the file?

Yes. Coverage is a function of three fields, not of the producer: a gold answer, gold passages, and
gold sources. A single canonical row that always carries all three, and a producer that fills them,
makes coverage identical across sources. The schema already exists in the code; what is missing is
the gold-passage field in the scorer and the producers that never fill it.

## What the evaluator actually needs

From `eval_core/runner.py` and the metric implementations:

| Metric family | Required fields | Current gate |
|---|---|---|
| Retrieval formula metrics (`precision/recall/hit/ndcg_at_k`, `mrr`, `map`) | `expected_sources` | `no_expected_sources` skip |
| Rerank metrics (`ndcg*`, `mrr_before/after`) | `expected_sources` | same skip |
| Context precision / recall / entity recall (LLM judge) | retrieved contexts + `ground_truth_answer` | `no_reference`, `no_contexts` skips |
| Faithfulness, answer relevancy | question + generated answer + retrieved contexts | none; always scores when the turn ran |
| Answer correctness, semantic similarity, factual correctness, BLEU/ROUGE/chrF | `ground_truth_answer` | `no_reference` skip |
| Custom `behavior_match`, `keypoint_coverage` | `metadata.expected_behavior`, `metadata.keypoints_covered` | key absent when the input is missing |
| Multi-turn replay | `turns` (+ a reference answer for the final turn) | row skipped without a user turn |

RAGAS itself separates the two context families: the LLM context recall uses the reference *answer*
as a proxy, while the non-LLM variants compare retrieved passages with `reference_contexts`
(see Sources). The platform wires only the first family, which is why a gold-passage column is
stored and then ignored.

## What the frameworks expect

| Framework | A row carries | Observation |
|---|---|---|
| RAGAS `SingleTurnSample` | `user_input`, `retrieved_contexts`, `response`, `reference`, optional rubric | Retrieved contexts live at evaluation time; the dataset only holds the question and the reference |
| RAGAS `MultiTurnSample` | `user_input` as a message list, `reference` | A conversation, not a flat QA pair |
| DeepEval `Golden` / synthesizer | `input`, `expected_output`, `context` (the gold passages), `additional_metadata` | The synthesizer emits `context` and `expected_output`, no `actual_output` |
| DeepEval `LLMTestCase` | `input`, `actual_output`, `expected_output`, `context`, `retrieval_context` | Runtime shape: retrieved and gold contexts are separate fields |
| CSV / JSONL interchange | column names per producer | The reason every tool invents aliases |

The convergent shape is: **question, reference answer, gold passages, gold sources, conversation,
metadata**. RAGAS's non-LLM metrics and DeepEval's context fields both need the gold passages;
BeIR/qrels-style retrieval evaluation needs the gold sources. The union is what the platform should
store.

## Proposed universal schema (v2)

One row, one JSON object, one JSONL line:

```json
{
  "question": "Which university did Vijay attend?",
  "ground_truth_answer": "Panimalar Engineering College.",
  "reference_contexts": [
    "Vijay Parthiban — B.Tech, Artificial Intelligence and Data Science, Panimalar Engineering College, 2020-24."
  ],
  "expected_sources": [{"name": "Resume.pdf", "page": 1}],
  "turns": null,
  "metadata": {"evolutions": ["concretizing"], "difficulty": "easy"}
}
```

| Field | Type | Required | Rule |
|---|---|---|---|
| `question` | string | yes | Non-blank. On a multi-turn row, the last user turn. |
| `ground_truth_answer` | string or null | recommended | Enables every reference-based judge metric. |
| `reference_contexts` | list of strings | recommended | Gold passages. Enables non-LLM context precision/recall and gives the judge a gold context. |
| `expected_sources` | list of `{name, page?}` | recommended | Enables retrieval and rerank metrics. Empty means those metrics are skipped. |
| `turns` | list of `{role, content}` or null | multi-turn only | At least one user turn; a dataset holds one kind. |
| `metadata` | object | optional | Custom metrics and per-category grouping. |

Compatibility rules, all implemented at the import boundary:

1. Accept the aliases already in `dataset_schema.py` (`user_input`, `input`, `query`, `reference`,
   `expected_output`, `context`, `reference_contexts`, `conversation`, `messages`).
2. Accept a single `reference_context` string and split it on blank lines into `reference_contexts`.
3. Keep the legacy `metadata.reference_context` readable; write the new key beside it for one
   release.
4. Never reject a row for a missing optional field; record the consequence as a predicted-coverage
   warning.

## Coverage under v2

| Metric family | Uploaded | Synthetic | Validator | Golden files |
|---|---|---|---|---|
| Retrieval / rerank | Full when `expected_sources` is filled; the importer warns when it is empty | Full, once sources carry file and page | Full, from the validated sources | Full |
| LLM context metrics | Full | Full | Full | Full |
| Non-LLM context metrics | Full, once `reference_contexts` is scored | Full, from the synthesized `context` | Full if the validator stores the passages it validated against | Full |
| Faithfulness / relevancy | Full | Full | Full | Full |
| Reference-based generation metrics | Full | Full | Full | Full |
| Custom checks | When the columns exist | When the metadata is written | When the validator records them | When present |
| Multi-turn | Final answer only until a conversational metric exists | Same | Same | Same |

## Producer changes

1. **Uploaded datasets** (`uploaded_datasets.py`, `dataset_schema.py`): map `context` /
   `reference_context` / `reference_contexts` to a first-class `reference_contexts` list; keep the
   row's source aliases; return a validation report with warnings per row.
2. **Synthetic datasets** (`synthesis.py`): write `reference_contexts` from the group's texts,
   `expected_sources` as `[{name: basename(file_key), page: first_page_index + 1}]`, and allow a
   group to name several files. The data already exists in `source_contexts` and the chunk payload;
   only the writer's projection changes.
3. **Dataset validator** (`dataset_validator.py`): write the passages the validated turn retrieved
   as `reference_contexts`, and the sources as `{name, page}`.
4. **Bundled golden files**: add `reference_contexts` where the corpus text is known.

## Evaluator changes

1. `GuardrailsEvalItem`-style typed access: add `reference_contexts` to `GoldenDatasetItemPayload`
   and `GoldenItem`, reading from the field or metadata.
2. `runner._score`: pass `reference_contexts` to a new non-LLM context block
   (`NonLLMContextRecall`, `NonLLMContextPrecisionWithReference`, or a local token-overlap
   equivalent), with its own skip reason `no_reference_contexts`.
3. Keep the LLM context metrics on the reference answer; do not replace them. The two families
   measure different things and both are cheap by comparison with the judge.
4. Coverage: add `no_reference_contexts` to the skip map; the aggregate already unions skip reasons
   per stage.

## Validation contract

At import, compute and return a report:

| Check | Level | Message |
|---|---|---|
| No question | error | Row rejected |
| No reference answer | warning | Reference-based judge metrics will be skipped |
| No expected sources | warning | Retrieval and rerank will be skipped |
| No reference contexts | warning | Non-LLM context metrics will be skipped |
| Mixed single and multi-turn | error | The dataset kind must be one |

The same report can be rendered before a run as "predicted coverage", so a run's missing metrics are
explained before it starts rather than after.

## Migration and back-compat

- No schema migration is required if `reference_contexts` lives in the row metadata, which is JSONB.
  A typed accessor hides the storage detail.
- Existing uploaded datasets keep `metadata.reference_context`; the accessor reads both keys.
- Existing synthetic versions keep one source file and no page; their runs stay partial until the
  version is regenerated or re-projected. A small conversion script can rewrite stored rows.

## Implementation order

1. Schema accessor + import warnings (no behaviour change).
2. Non-LLM context block in the scorer + skip reason + tests.
3. Synthetic writer: reference contexts, page-level sources, multiple files.
4. Validator writer: reference contexts and page-level sources.
5. Predicted-coverage report on the import and run pages.
6. Re-run one synthetic and one uploaded dataset; compare coverage with the matrix above.

## What this does not fix

- Judge variance on small row counts; confidence intervals remain absent.
- Multi-turn conversational quality: the row still ends with the last answer scored, so a
  conversation metric block is a separate change.
- Rerank: the metric family is ready, the model is end of life.
- A dataset whose gold source names do not match the retriever's locators still scores zero
  retrieval; the warning can detect emptiness, not a mismatch. A dry-run check against one query
  would.

## Sources

- RAGAS evaluation sample (`SingleTurnSample`, `MultiTurnSample`): the reference, retrieved
  contexts and conversation fields.
  https://docs.ragas.io/en/stable/concepts/components/eval_sample
- RAGAS context recall: the LLM metric uses `reference` as a proxy, the non-LLM metric compares
  against `reference_contexts`.
  https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall
- DeepEval Golden Synthesizer: goldens carry `context` and `expected_output`; synthetic data should
  be inspected.
  https://deepeval.com/docs/golden-synthesizer
- RAGAS testset generation: a generated sample carries a question, a reference answer and the
  reference contexts.
  https://docs.ragas.io/en/stable/getstarted/rag_testset_generation/
- Code anchors: `dataset_schema.py` (aliases, normalisation), `synthesis.py` (row projection),
  `runner.py` (skip gates), `evaluation_repository.aggregate_run_metrics` (per-metric coverage).
