from __future__ import annotations

import asyncio
from types import SimpleNamespace

from eval_core import ragas_client
from eval_core.ragas_client import FAILURES_KEY, _failure_reason, _merge_failures
from eval_core.runner import GoldenItem, GoldenItemEvaluator
from rag_shared.config import Settings
from rag_shared.types import RerankedChunk, RetrievedChunk


def test_timeouts_and_errors_get_different_reasons():
    assert _failure_reason(asyncio.TimeoutError("slow")) == "judge_timeout"
    assert _failure_reason(type("APITimeoutError", (Exception,), {})("slow")) == "judge_timeout"
    assert _failure_reason(ValueError("bad json")) == "judge_error"


def test_merge_failures_keeps_scored_values_and_records_the_rest():
    jobs = [("context_recall", None), ("faithfulness", None)]
    results = [asyncio.TimeoutError("slow"), SimpleNamespace(value=0.5)]
    output: dict = {"faithfulness": 0.5}

    _merge_failures(output, jobs, results)

    assert output["faithfulness"] == 0.5
    assert output[FAILURES_KEY] == {"context_recall": "judge_timeout"}


def _chunk() -> RetrievedChunk:
    return RetrievedChunk(
        id="1",
        content="Paris is the capital of France.",
        source_type="file",
        source_id="s",
        source_locator="a.pdf",
        chunk_index=0,
        chunk_type="text",
        retrieval_score=0.9,
        metadata={"page_index": 0},
    )


def test_a_failed_judge_call_becomes_a_skip_reason_on_its_block(monkeypatch):
    def fake_row_metrics(*args, **kwargs):
        return (
            {},
            {},
            {},
            {
                "context_precision": "judge_timeout",
                "response_groundedness": "judge_error",
            },
        )

    monkeypatch.setattr("eval_core.runner.compute_row_metrics", fake_row_metrics)

    reranked = RerankedChunk(**{**_chunk().model_dump(), "rerank_score": 0.8})
    result = SimpleNamespace(
        answer="Paris.",
        retrieved_chunks=[_chunk()],
        reranked_chunks=[reranked],
        effective_query=None,
        latency_ms={},
    )
    item = GoldenItem(
        question="Where is Paris?",
        ground_truth_answer="In France.",
        expected_sources=[{"name": "a.pdf", "page": 1}],
        reference_contexts=["Paris is the capital of France."],
        metadata={},
    )

    out = GoldenItemEvaluator(Settings(ragas_enabled=False))._score(result, item, [1, 5], None)

    assert out.retrieval_metrics["skipped"]["context_precision"] == "judge_timeout"
    assert out.generation_metrics["skipped"]["response_groundedness"] == "judge_error"


def test_row_metrics_pulls_failures_out_of_every_group(monkeypatch):
    async def fake_retrieval(settings, **kwargs):
        return {FAILURES_KEY: {"context_recall": "judge_timeout"}}

    async def fake_generation(settings, **kwargs):
        return {"faithfulness": 0.9, FAILURES_KEY: {"answer_correctness": "judge_error"}}

    async def fake_triad(settings, **kwargs):
        return {FAILURES_KEY: {"response_groundedness": "judge_timeout"}}

    async def fake_nonllm(**kwargs):
        return {"nonllm_context_recall": 0.5}

    monkeypatch.setattr(ragas_client, "calculate_retrieval_ragas_async", fake_retrieval)
    monkeypatch.setattr(ragas_client, "calculate_generation_ragas_async", fake_generation)
    monkeypatch.setattr(ragas_client, "calculate_triad_async", fake_triad)
    monkeypatch.setattr(ragas_client, "calculate_nonllm_context_async", fake_nonllm)

    retrieval, generation, triad, failures = asyncio.run(
        ragas_client.calculate_row_metrics_async(
            Settings(ragas_enabled=False),
            question="q",
            answer="a",
            contexts=["c"],
            reference="r",
            reference_contexts=["c"],
        )
    )

    assert retrieval["nonllm_context_recall"] == 0.5
    assert FAILURES_KEY not in retrieval and FAILURES_KEY not in generation
    assert generation["faithfulness"] == 0.9
    assert failures == {
        "context_recall": "judge_timeout",
        "answer_correctness": "judge_error",
        "response_groundedness": "judge_timeout",
    }
