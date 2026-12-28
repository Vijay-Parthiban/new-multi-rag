from types import SimpleNamespace
from unittest.mock import patch

from rag_core.assistant import strategies_for_product
from rag_core.pipeline import RAGPipeline
from rag_core.schemas import PipelineConfig
from rag_core.structured import StructuredResult, _extract_sql
from rag_shared.config import Settings
from rag_shared.types import KpStores, KpStrategy, RerankedChunk


def test_extract_sql_accepts_fenced_read_only_select() -> None:
    raw = "```sql\nSELECT region, SUM(revenue_usd) FROM orders GROUP BY region;\n```"
    assert _extract_sql(raw) == "SELECT region, SUM(revenue_usd) FROM orders GROUP BY region"


def test_extract_sql_rejects_mutation_and_multiple_statements() -> None:
    assert _extract_sql("DELETE FROM orders") is None
    assert _extract_sql("SELECT 1; DROP TABLE orders") is None


def test_structured_chat_result_exposes_sql_rows_columns_and_tables() -> None:
    chunk = RerankedChunk(
        id="result-1",
        content="region=EU total=100",
        source_type="structured",
        source_id="orders",
        source_locator="orders",
        chunk_index=0,
        chunk_type="text",
        retrieval_score=1.0,
        rerank_score=1.0,
    )
    generator = SimpleNamespace(
        generate=lambda *_, **__: SimpleNamespace(
            answer="EU total is 100.",
            text_answer="EU total is 100.",
            vision_answer=None,
            text_chunk_count=1,
            image_chunk_count=0,
            latency_ms={"generate_total": 2},
        )
    )
    pipeline = RAGPipeline(Settings(), generator=generator)
    with patch(
        "rag_core.pipeline.answer_structured",
        return_value=StructuredResult(
            chunks=[chunk],
            sql="SELECT region, SUM(revenue_usd) AS total FROM orders GROUP BY region",
            rows=[{"region": "EU", "total": 100}],
            columns=["region", "total"],
            tables=["orders"],
            used_tables=["orders"],
            latency_ms={"structured_execute": 3},
        ),
    ):
        result = pipeline.chat(
            "Revenue by region",
            config=PipelineConfig(
                strategy=KpStrategy.STRUCTURED,
                stores=KpStores(pg_schema="public"),
            ),
        )

    assert result.route == "structured"
    assert result.structured_sql == (
        "SELECT region, SUM(revenue_usd) AS total FROM orders GROUP BY region"
    )
    assert result.structured_rows == [{"region": "EU", "total": 100}]
    assert result.structured_columns == ["region", "total"]
    assert result.structured_tables == ["orders"]
    assert result.structured_error is None


def test_relational_only_product_offers_structured_not_agentic_patterns() -> None:
    destinations = [{"destination_type": "relational_pgvector", "enabled": True, "config": {}}]
    strategies = strategies_for_product(destinations)
    assert "structured" in strategies
    assert "adaptive" not in strategies
    assert "vector" not in strategies
