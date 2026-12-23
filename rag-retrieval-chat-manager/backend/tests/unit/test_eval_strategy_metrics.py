"""Strategy-specific evaluation metrics and pipeline-derived run configuration."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from eval_core.runner import GoldenItem, GoldenItemEvaluator, _strategy_metrics
from rag_api.routes.evaluate import _retrieval_mode_for_pipeline
from rag_shared.config import Settings
from rag_shared.types import KpStores, RerankedChunk, RetrievedChunk


def _chunk(locator: str, chunk_index: int = 0) -> RetrievedChunk:
    return RetrievedChunk(
        id=f"{locator}-{chunk_index}",
        content=f"content from {locator}",
        source_type="file_ingest",
        source_id="s",
        source_locator=locator,
        chunk_index=chunk_index,
        chunk_type="text",
        retrieval_score=0.9,
        metadata={"page_index": 0},
    )


def _reranked(chunk: RetrievedChunk, score: float = 0.8) -> RerankedChunk:
    return RerankedChunk(**{**chunk.model_dump(), "rerank_score": score})


def test_strategy_metrics_self_reflective_counts_keep_and_revision():
    scores, skipped = _strategy_metrics(
        strategy="self_rag",
        route="normal",
        pre_grade_count=3,
        final_count=1,
        grader_scored=True,
        grounding_verdict=False,
        revised=True,
    )
    assert scores["abstention_rate"] == 0.0
    assert scores["grader_keep_rate"] == pytest.approx(1 / 3)
    assert scores["grader_reject_rate"] == pytest.approx(2 / 3)
    assert scores["grounding_rate"] == 0.0
    assert scores["revision_rate"] == 1.0
    assert skipped == {}


def test_strategy_metrics_corrective_abstention_marks_route_and_skips_grounding():
    scores, skipped = _strategy_metrics(
        strategy="corrective",
        route="abstained",
        pre_grade_count=2,
        final_count=0,
        grader_scored=True,
        grounding_verdict=None,
        revised=False,
    )
    assert scores["abstention_rate"] == 1.0
    assert scores["grader_keep_rate"] == 0.0
    assert scores["grader_reject_rate"] == 1.0
    assert skipped == {
        "grounding_rate": "not_self_reflective",
        "revision_rate": "not_self_reflective",
    }


def test_strategy_metrics_plain_retrieval_has_abstention_rate_and_skips_grader():
    scores, skipped = _strategy_metrics(
        strategy="vector",
        route="normal",
        pre_grade_count=2,
        final_count=2,
        grader_scored=None,
        grounding_verdict=None,
        revised=False,
    )
    assert scores == {"abstention_rate": 0.0}
    assert skipped["grader_keep_rate"] == "not_reasoning_strategy"
    assert skipped["grounding_rate"] == "not_reasoning_strategy"


def test_evaluator_uses_pre_grade_chunks_for_rerank_and_records_reasoning_latency(
    monkeypatch,
):
    captured = {}

    def fake_row_metrics(*args, **kwargs):
        captured.update(kwargs)
        return {}, {}, {}, {}

    monkeypatch.setattr("eval_core.runner.compute_row_metrics", fake_row_metrics)
    relevant = _chunk("a.pdf")
    irrelevant = _chunk("b.pdf")
    pre_grade = [_reranked(relevant), _reranked(irrelevant)]
    final = [_reranked(irrelevant)]
    result = SimpleNamespace(
        answer="Paris.",
        retrieved_chunks=[relevant, irrelevant],
        reranked_chunks=final,
        pre_grade_chunks=pre_grade,
        strategy="self_rag",
        route="normal",
        grader_scored=True,
        grounding_verdict=False,
        revised=True,
        effective_query=None,
        latency_ms={
            "retrieve": 10,
            "rerank": 20,
            "generate": 30,
            "grade": 40,
            "grounding": 50,
            "revise": 60,
            "total": 210,
        },
    )
    item = GoldenItem(
        question="Where is Paris?",
        ground_truth_answer="In France.",
        expected_sources=[{"name": "a.pdf", "page": 1}],
        reference_contexts=["Paris is the capital of France."],
        metadata={},
    )

    out = GoldenItemEvaluator(Settings(ragas_enabled=False))._score(
        result, item, [1, 5], None
    )

    # The final context list has dropped a.pdf; rerank metrics must still see it
    # from the pre-grade list.
    assert out.rerank_metrics["mrr_after"] == 1.0
    assert captured["contexts"] == ["content from b.pdf"]
    assert out.generation_metrics["route"] == "normal"
    assert out.generation_metrics["grader_keep_rate"] == 0.5
    assert out.generation_metrics["grader_reject_rate"] == 0.5
    assert out.generation_metrics["grounding_rate"] == 0.0
    assert out.generation_metrics["revision_rate"] == 1.0
    assert out.generation_metrics["grade_ms"] == 40
    assert out.generation_metrics["grounding_ms"] == 50
    assert out.generation_metrics["revise_ms"] == 60
    assert out.generation_metrics["total_ms"] == 210


def test_pipeline_retrieval_mode_matches_strategy_and_stores():
    both = KpStores(qdrant_collection="q", opensearch_index="o")
    lexical_only = KpStores(opensearch_index="o")
    assert _retrieval_mode_for_pipeline("lexical", both) == "sparse"
    assert _retrieval_mode_for_pipeline("hybrid", both) == "hybrid"
    assert _retrieval_mode_for_pipeline("self_rag", both) == "hybrid"
    assert _retrieval_mode_for_pipeline("corrective", lexical_only) == "sparse"
    assert _retrieval_mode_for_pipeline("adaptive", both) == "hybrid"
    assert _retrieval_mode_for_pipeline("vector", both) == "dense"
