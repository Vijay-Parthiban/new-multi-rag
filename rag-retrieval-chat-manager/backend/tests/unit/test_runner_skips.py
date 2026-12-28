from __future__ import annotations

from eval_core.runner import (
    LLM_CONTEXT_METRICS,
    NONLLM_CONTEXT_METRICS,
    _skip_reasons,
    _tier_skip_reasons,
)

RETRIEVAL = ["mrr"]
RERANK = ["ndcg"]
GENERATION = ["bleu"]


def _reasons(
    *,
    expected=True,
    reference="a",
    reference_contexts=(),
    contexts=(),
    refusal=False,
    generation_context=(),
    retrieval_skip_reason=None,
):
    return _skip_reasons(
        expected=expected,
        refusal=refusal,
        reference=reference,
        reference_contexts=list(reference_contexts),
        contexts=list(contexts),
        retrieval=RETRIEVAL,
        rerank=RERANK,
        context=list(LLM_CONTEXT_METRICS),
        nonllm=list(NONLLM_CONTEXT_METRICS),
        generation=GENERATION,
        generation_context=list(generation_context),
        retrieval_skip_reason=retrieval_skip_reason,
    )


def test_no_expected_sources_records_the_retrieval_and_rerank_names():
    reasons = _reasons(expected=False, reference_contexts=["p"], contexts=["p"])

    assert reasons == {"mrr": "no_expected_sources", "ndcg": "no_expected_sources"}


def test_no_reference_contexts_records_only_the_nonllm_pair():
    reasons = _reasons(reference_contexts=[], contexts=["p"])

    assert reasons == {
        "nonllm_context_recall": "no_reference_contexts",
        "nonllm_context_precision": "no_reference_contexts",
    }


def test_no_contexts_records_every_context_metric():
    reasons = _reasons(reference_contexts=["p"], contexts=[])

    assert set(reasons) == set(LLM_CONTEXT_METRICS) | set(NONLLM_CONTEXT_METRICS)
    assert set(reasons.values()) == {"no_contexts"}


def test_a_row_with_every_input_skips_nothing():
    assert _reasons(reference_contexts=["p"], contexts=["p"]) == {}


def test_a_refusal_row_scores_no_context_metric():
    reasons = _reasons(reference_contexts=["p"], contexts=["p"], refusal=True)

    assert set(reasons) == set(LLM_CONTEXT_METRICS) | set(NONLLM_CONTEXT_METRICS)
    assert set(reasons.values()) == {"refusal_row"}


def test_no_contexts_skips_context_dependent_generation_metrics():
    reasons = _reasons(
        reference_contexts=["p"],
        contexts=[],
        generation_context=["faithfulness", "context_relevance", "response_groundedness"],
    )

    assert reasons["faithfulness"] == "no_contexts"
    assert reasons["context_relevance"] == "no_contexts"
    assert reasons["response_groundedness"] == "no_contexts"
    assert "answer_correctness" not in reasons


def test_inapplicable_row_records_retrieval_judge_skip_reason():
    reasons = _reasons(
        reference_contexts=["p"],
        contexts=["p"],
        retrieval_skip_reason="unanswerable_category",
    )
    assert reasons == {key: "unanswerable_category" for key in LLM_CONTEXT_METRICS}


def test_fast_tier_records_judge_metrics_as_tier_skipped():
    reasons = _tier_skip_reasons(
        judge_enabled=False,
        retrieval=["context_precision", "context_recall"],
        generation=["answer_correctness", "bleu"],
        generation_context=["faithfulness", "context_relevance"],
        triad=["context_relevance", "answer_relevancy"],
        conversation=["conversation_completeness"],
    )

    assert reasons["context_precision"] == "tier_fast"
    assert reasons["answer_correctness"] == "tier_fast"
    assert reasons["faithfulness"] == "tier_fast"
    assert reasons["answer_relevancy"] == "tier_fast"
    assert reasons["conversation_completeness"] == "tier_fast"
    assert "nonllm_context_recall" not in reasons


def test_disabled_ragas_records_ragas_disabled_skip_reason():
    assert _tier_skip_reasons(
        judge_enabled=True,
        ragas_enabled=False,
        retrieval=["context_precision"],
        generation=["answer_correctness"],
        generation_context=["faithfulness"],
        triad=["answer_relevancy"],
        conversation=["conversation_completeness"],
    ) == {
        "context_precision": "ragas_disabled",
        "answer_correctness": "ragas_disabled",
        "faithfulness": "ragas_disabled",
        "answer_relevancy": "ragas_disabled",
        "conversation_completeness": "ragas_disabled",
    }


def test_fast_tier_keeps_deterministic_metrics_available():
    assert _tier_skip_reasons(
        judge_enabled=True,
        retrieval=["context_precision"],
        generation=["answer_correctness"],
        generation_context=["faithfulness"],
        triad=["answer_relevancy"],
        conversation=[],
    ) == {}
