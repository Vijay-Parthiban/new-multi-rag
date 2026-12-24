from rag_core.assistant import strategies_for_product
from rag_core.structured import _extract_sql


def test_extract_sql_accepts_fenced_read_only_select() -> None:
    raw = "```sql\nSELECT region, SUM(revenue_usd) FROM orders GROUP BY region;\n```"
    assert _extract_sql(raw) == "SELECT region, SUM(revenue_usd) FROM orders GROUP BY region"


def test_extract_sql_rejects_mutation_and_multiple_statements() -> None:
    assert _extract_sql("DELETE FROM orders") is None
    assert _extract_sql("SELECT 1; DROP TABLE orders") is None


def test_relational_only_product_offers_structured_not_agentic_patterns() -> None:
    destinations = [{"destination_type": "relational_pgvector", "enabled": True, "config": {}}]
    strategies = strategies_for_product(destinations)
    assert "structured" in strategies
    assert "adaptive" not in strategies
    assert "vector" not in strategies
