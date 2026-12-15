from __future__ import annotations

import asyncio

from eval_core.ragas_client import calculate_nonllm_context_async


def test_one_of_two_reference_passages_retrieved_scores_half_recall():
    scores = asyncio.run(
        calculate_nonllm_context_async(
            question="Where is the Eiffel Tower?",
            contexts=["Paris is the capital of France."],
            reference_contexts=[
                "Paris is the capital of France.",
                "The Eiffel Tower is in Paris.",
            ],
        )
    )

    assert set(scores) == {"nonllm_context_recall", "nonllm_context_precision"}
    assert 0.45 <= scores["nonllm_context_recall"] <= 0.55
    assert scores["nonllm_context_precision"] >= 0.99


def test_missing_contexts_or_references_produce_no_scores():
    assert (
        asyncio.run(
            calculate_nonllm_context_async(question="q", contexts=[], reference_contexts=["a"])
        )
        == {}
    )
    assert (
        asyncio.run(
            calculate_nonllm_context_async(question="q", contexts=["a"], reference_contexts=[])
        )
        == {}
    )
