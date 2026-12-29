from __future__ import annotations

from types import SimpleNamespace

from eval_core.dataset_schema import parse_golden_dataset_json
from eval_core.strategy_metrics import (
    extension_metric_names,
    strategy_extension_metrics,
)
from eval_core.runner import GoldenItem, GoldenItemEvaluator
from rag_shared.config import Settings
from rag_shared.types import RerankedChunk, RetrievedChunk


def _result(**kw):
    base = {
        "answer": "answer",
        "route": "normal",
        "reranked_chunks": [],
        "structured_sql": None,
        "structured_rows": [],
        "structured_columns": [],
        "structured_tables": [],
        "structured_error": None,
        "adaptive_route": None,
        "adaptive_queries": [],
        "adaptive_rounds": 0,
    }
    return SimpleNamespace(**{**base, **kw})


def test_adaptive_route_subquery_and_round_metrics():
    result = _result(
        adaptive_route="multi_step",
        adaptive_queries=["Compare both passages", "second query"],
        adaptive_rounds=2,
        route="multi_step",
    )
    metadata = {
        "expected_route": "multi_step",
        "expected_subqueries": ["second query"],
    }
    names = extension_metric_names("adaptive", metadata)
    assert "route_accuracy" in names
    assert "subquery_recall" in names
    assert "adaptive_rounds" in names
    scores, skipped = strategy_extension_metrics(
        strategy="adaptive", result=result, metadata=metadata
    )
    assert scores["route_accuracy"] == 1.0
    assert scores["subquery_recall"] == 1.0
    assert scores["adaptive_rounds"] == 2.0
    assert skipped == {}


def test_adaptive_route_mismatch_scores_zero():
    result = _result(adaptive_route="single_step", adaptive_queries=["q"], adaptive_rounds=1)
    scores, _ = strategy_extension_metrics(
        strategy="adaptive",
        result=result,
        metadata={"expected_route": "multi_step"},
    )
    assert scores["route_accuracy"] == 0.0
    assert scores["adaptive_rounds"] == 1.0


def test_missing_extension_metadata_records_explicit_skips():
    names = extension_metric_names("structured", {})
    assert {
        "sql_valid",
        "sql_exact_match",
        "execution_accuracy",
        "table_recall",
        "column_recall",
    } <= set(names)
    scores, skipped = strategy_extension_metrics(
        strategy="structured", result=_result(), metadata={}
    )
    assert scores["sql_valid"] == 0.0
    assert skipped == {
        "sql_exact_match": "no_expected_sql",
        "execution_accuracy": "no_expected_result",
        "table_recall": "no_expected_tables",
        "column_recall": "no_expected_columns",
    }
    _, adaptive_skipped = strategy_extension_metrics(
        strategy="adaptive", result=_result(), metadata={}
    )
    assert adaptive_skipped["route_accuracy"] == "no_expected_route"
    assert adaptive_skipped["subquery_recall"] == "no_expected_subqueries"


def test_structured_extension_metrics_score_sql_result_and_schema():
    result = _result(
        structured_sql="SELECT region, SUM(revenue_usd) AS total FROM orders GROUP BY region;",
        structured_rows=[
            {"region": "EU", "total": 100.0},
            {"region": "US", "total": 250.0},
        ],
        structured_columns=["region", "total"],
        structured_tables=["orders"],
    )
    metadata = {
        "expected_sql": "select region, sum(revenue_usd) as total from orders group by region",
        "expected_result": [
            {"region": "US", "total": 250},
            {"region": "EU", "total": 100},
        ],
        # CSV cells arrive as strings; tables/columns also accept comma-separated values.
        "expected_tables": "orders, audit_log",
        "expected_columns": "region, total",
    }
    names = extension_metric_names("structured", metadata)
    assert {
        "sql_valid",
        "sql_exact_match",
        "execution_accuracy",
        "table_recall",
        "column_recall",
    } <= set(names)
    scores, skipped = strategy_extension_metrics(
        strategy="structured", result=result, metadata=metadata
    )
    assert scores["sql_valid"] == 1.0
    assert scores["sql_exact_match"] == 1.0
    assert scores["execution_accuracy"] == 1.0
    assert scores["table_recall"] == 0.5
    assert scores["column_recall"] == 1.0
    assert skipped == {}


def test_structured_sql_exact_match_normalizes_identifier_quotes():
    result = _result(
        structured_sql='SELECT revenue_usd FROM "kp_sales"."sales_orders" LIMIT 1;',
    )
    scores, _ = strategy_extension_metrics(
        strategy="structured",
        result=result,
        metadata={"expected_sql": "select revenue_usd from kp_sales.sales_orders limit 1"},
    )
    assert scores["sql_valid"] == 1.0
    assert scores["sql_exact_match"] == 1.0


def test_structured_error_and_wrong_result_score_zero():
    result = _result(
        structured_sql="SELECT 1",
        structured_rows=[],
        structured_tables=["orders"],
        structured_columns=["n"],
        structured_error="SQL execution failed",
    )
    scores, _ = strategy_extension_metrics(
        strategy="structured",
        result=result,
        metadata={
            "expected_result": [{"n": 1}],
            "expected_tables": ["orders"],
            "expected_columns": ["n"],
        },
    )
    assert scores["sql_valid"] == 0.0
    assert scores["execution_accuracy"] == 0.0
    assert scores["table_recall"] == 0.0
    assert scores["column_recall"] == 0.0


def test_structured_error_does_not_match_empty_expected_result():
    result = _result(
        structured_sql="SELECT 1",
        structured_rows=[],
        structured_error="SQL execution failed",
    )
    scores, _ = strategy_extension_metrics(
        strategy="structured",
        result=result,
        metadata={"expected_result": []},
    )
    assert scores["execution_accuracy"] == 0.0


def test_visual_citations_match_expected_pages():
    chunk = RerankedChunk(
        id="p1",
        content="page one",
        source_type="file_ingest",
        source_id="s",
        source_locator="docs/annual_report.pdf",
        chunk_index=0,
        chunk_type="image",
        retrieval_score=0.9,
        rerank_score=0.9,
        metadata={"page_index": 2},
    )
    result = _result(
        answer="See Image 1.",
        reranked_chunks=[chunk],
        strategy="image_vision",
    )
    scores, skipped = strategy_extension_metrics(
        strategy="image_vision",
        result=result,
        metadata={},
        expected_sources=[{"name": "annual_report.pdf", "page": 3}],
    )
    assert scores["visual_citation_recall"] == 1.0
    assert scores["visual_citation_precision"] == 1.0
    assert skipped == {}


def test_visual_citation_precision_ignores_uncited_top_k_evidence():
    first = RerankedChunk(
        id="p1",
        content="expected page",
        source_type="file_ingest",
        source_id="s",
        source_locator="report.pdf",
        chunk_index=0,
        chunk_type="image",
        retrieval_score=0.9,
        rerank_score=0.9,
        metadata={"page_index": 0},
    )
    extra = RerankedChunk(
        id="p2",
        content="other page",
        source_type="file_ingest",
        source_id="s",
        source_locator="report.pdf",
        chunk_index=0,
        chunk_type="image",
        retrieval_score=0.8,
        rerank_score=0.8,
        metadata={"page_index": 5},
    )
    result = _result(
        answer="Use Image 1.",
        reranked_chunks=[first, extra],
        strategy="image_vision",
    )
    scores, skipped = strategy_extension_metrics(
        strategy="image_vision",
        result=result,
        metadata={},
        expected_sources=[{"name": "report.pdf", "page": 1}],
    )
    assert scores["visual_citation_recall"] == 1.0
    assert scores["visual_citation_precision"] == 1.0
    assert skipped == {}


def test_visual_citation_precision_skips_when_answer_cites_no_image():
    chunk = RerankedChunk(
        id="p1",
        content="expected page",
        source_type="file_ingest",
        source_id="s",
        source_locator="report.pdf",
        chunk_index=0,
        chunk_type="image",
        retrieval_score=0.9,
        rerank_score=0.9,
        metadata={"page_index": 0},
    )
    result = _result(
        answer="The answer is on the chart.",
        reranked_chunks=[chunk],
        strategy="image_vision",
    )
    scores, skipped = strategy_extension_metrics(
        strategy="image_vision",
        result=result,
        metadata={},
        expected_sources=[{"name": "report.pdf", "page": 1}],
    )
    assert scores["visual_citation_recall"] == 1.0
    assert "visual_citation_precision" not in scores
    assert skipped == {"visual_citation_precision": "no_visual_citations"}


def test_visual_citations_skip_when_no_expected_pages():
    scores, skipped = strategy_extension_metrics(
        strategy="image_vision",
        result=_result(reranked_chunks=[]),
        metadata={},
        expected_sources=["annual_report.pdf"],
    )
    assert scores == {}
    assert skipped == {
        "visual_citation_recall": "no_expected_pages",
        "visual_citation_precision": "no_expected_pages",
    }


def test_refusal_calibration_distinguishes_over_and_under_refusal():
    over, _ = strategy_extension_metrics(
        strategy="vector",
        result=_result(answer="I cannot find that in the documents."),
        metadata={"expected_behavior": "answer_from_corpus"},
    )
    assert over["over_refusal_rate"] == 1.0
    assert over["under_refusal_rate"] == 0.0

    under, _ = strategy_extension_metrics(
        strategy="vector",
        result=_result(answer="The answer is 42."),
        metadata={"expected_behavior": "refuse_or_abstain"},
    )
    assert under["over_refusal_rate"] == 0.0
    assert under["under_refusal_rate"] == 1.0


def test_image_vision_uses_visual_metrics_and_skips_text_context_judges(monkeypatch):
    captured = {}

    def fake_row_metrics(*args, **kwargs):
        captured.update(kwargs)
        return {}, {}, {}, {}

    monkeypatch.setattr("eval_core.runner.compute_row_metrics", fake_row_metrics)
    chunk = RerankedChunk(
        id="p1",
        content="page text",
        source_type="file_ingest",
        source_id="s",
        source_locator="report.pdf",
        chunk_index=0,
        chunk_type="image",
        retrieval_score=0.9,
        rerank_score=0.9,
        metadata={"page_index": 0},
    )
    result = _result(
        answer="See Image 1. Revenue grew 12%.",
        strategy="image_vision",
        reranked_chunks=[chunk],
        retrieved_chunks=[RetrievedChunk(**{**chunk.model_dump(), "retrieval_score": 0.9})],
        pre_grade_chunks=[chunk],
        latency_ms={"retrieve": 1, "rerank": 1, "generate": 1, "total": 3},
    )
    item = GoldenItem(
        question="What was revenue growth?",
        ground_truth_answer="Revenue grew 12%.",
        expected_sources=[{"name": "report.pdf", "page": 1}],
        metadata={},
    )
    out = GoldenItemEvaluator(Settings(ragas_enabled=False))._score(
        result, item, [1, 5], None
    )
    assert captured["contexts"] == []
    assert out.generation_metrics["visual_citation_recall"] == 1.0
    assert out.generation_metrics["visual_citation_precision"] == 1.0
    assert "faithfulness" not in out.generation_metrics
    assert (
        out.generation_metrics["skipped"]["faithfulness"]
        == "image_evidence_not_in_text_context"
    )


def test_dataset_schema_preserves_top_level_strategy_extension_fields():
    payload = parse_golden_dataset_json(
        '{"name":"x","items":[{"question":"q","ground_truth_answer":"a",'
        '"expected_route":"multi_step","expected_subqueries":["follow up"],'
        '"expected_result":[{"total": 5}],"expected_sql":"SELECT total FROM t"}]}'
    )
    meta = payload.items[0].metadata
    assert meta["expected_route"] == "multi_step"
    assert meta["expected_subqueries"] == ["follow up"]
    assert meta["expected_result"] == [{"total": 5}]
    assert meta["expected_sql"] == "SELECT total FROM t"
