from __future__ import annotations

from eval_core.runner import LLM_CONTEXT_METRICS, NONLLM_CONTEXT_METRICS, _skip_reasons

RETRIEVAL = ["mrr"]
RERANK = ["ndcg"]
GENERATION = ["bleu"]


def _reasons(*, expected=True, reference="a", reference_contexts=(), contexts=(), refusal=False):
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
