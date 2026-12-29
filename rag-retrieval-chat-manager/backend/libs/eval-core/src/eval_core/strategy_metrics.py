"""Optional strategy-aware evaluation inputs and metrics.

The core dataset schema stays strategy-neutral: question, reference answer, expected
sources and reference contexts. Rows may additionally carry strategy extension keys in
metadata (JSON/JSONL fields or CSV columns) when a strategy has a check that the common
metrics cannot express:

* adaptive: expected_route, expected_subqueries
* structured: expected_sql, expected_result, expected_tables, expected_columns
* image_vision: expected_sources with page numbers (visual citations)
* every strategy with expected_behavior: refusal calibration

A key that is absent is not scored; it is never converted into a misleading zero.  The
returned skip reasons are recorded on the row block by the runner.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from eval_core.custom_metrics import ABSTAIN_BEHAVIOR, answered_abstention
from eval_core.source_match import normalize_source, parse_expected_sources

ROUTE_STRATEGIES = frozenset({"adaptive", "self_rag", "corrective"})
EXTENSION_KEYS = (
    "expected_route",
    "expected_subqueries",
    "expected_sql",
    "expected_result",
    "expected_tables",
    "expected_columns",
)

_SQL_WS = re.compile(r"\s+")
_VISUAL_CITATION = re.compile(r"\bimage\s*#?(\d+)\b", re.IGNORECASE)


def _norm(value: Any) -> str:
    return _SQL_WS.sub(" ", str(value or "").strip()).lower()


def _norm_sql(value: Any) -> str:
    text = re.sub(r'"([a-z_][a-z0-9_]*)"', r"\1", _norm(value))
    return text.rstrip(";").strip()


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_jsonish(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return value


def _as_list(value: Any, *, comma: bool = False) -> list[str]:
    if _blank(value):
        return []
    parsed = _parse_jsonish(value)
    if isinstance(parsed, (list, tuple)):
        return [str(item).strip() for item in parsed if not _blank(item)]
    if isinstance(parsed, dict):
        return []
    text = str(parsed)
    parts = re.split(r"[\n;,]+" if comma else r"[\n;]+", text)
    return [part.strip() for part in parts if part.strip()]


@dataclass(frozen=True)
class StrategyExtensions:
    expected_route: str | None = None
    expected_subqueries: tuple[str, ...] = ()
    expected_sql: str | None = None
    expected_result: Any = None
    has_expected_result: bool = False
    expected_tables: tuple[str, ...] = ()
    expected_columns: tuple[str, ...] = ()


def parse_extensions(metadata: dict[str, Any] | None) -> StrategyExtensions:
    meta = metadata or {}
    result = meta.get("expected_result")
    has_result = "expected_result" in meta and not _blank(result)
    expected_route = meta.get("expected_route")
    return StrategyExtensions(
        expected_route=_norm(expected_route) or None,
        expected_subqueries=tuple(_as_list(meta.get("expected_subqueries"))),
        expected_sql=(
            str(meta.get("expected_sql")).strip()
            if not _blank(meta.get("expected_sql"))
            else None
        ),
        expected_result=result if has_result else None,
        has_expected_result=has_result,
        expected_tables=tuple(_as_list(meta.get("expected_tables"), comma=True)),
        expected_columns=tuple(_as_list(meta.get("expected_columns"), comma=True)),
    )


def extension_metric_names(
    strategy: str | None, metadata: dict[str, Any] | None
) -> tuple[str, ...]:
    """Metric keys this row can carry, so the runner keeps their skips by name."""
    strategy = _norm(strategy)
    ext = parse_extensions(metadata)
    names: list[str] = []
    if strategy in ROUTE_STRATEGIES:
        names.append("route_accuracy")
    if strategy == "adaptive":
        names.extend(("adaptive_rounds", "subquery_recall"))
    if strategy == "structured":
        names.extend(
            (
                "sql_valid",
                "sql_exact_match",
                "execution_accuracy",
                "table_recall",
                "column_recall",
            )
        )
    if strategy == "image_vision":
        names.extend(("visual_citation_recall", "visual_citation_precision"))
    if not _blank((metadata or {}).get("expected_behavior")):
        names.extend(("over_refusal_rate", "under_refusal_rate"))
    return tuple(dict.fromkeys(names))


def _canonical(value: Any) -> Any:
    """Compare result values across JSON/psycopg representations."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float, Decimal)):
        try:
            return str(Decimal(str(value)).normalize())
        except (InvalidOperation, ValueError):
            return str(value)
    if isinstance(value, dict):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    return str(value).strip()


def _result_rows(value: Any) -> list[list[Any]]:
    parsed = _parse_jsonish(value)
    if isinstance(parsed, dict):
        rows_value = parsed.get("rows") if isinstance(parsed.get("rows"), list) else parsed
        parsed = rows_value if isinstance(rows_value, list) else [rows_value]
    elif not isinstance(parsed, list):
        parsed = [parsed]
    rows: list[list[Any]] = []
    for item in parsed:
        if isinstance(item, dict):
            row = [item[key] for key in sorted(item)]
        elif isinstance(item, (list, tuple)):
            row = list(item)
        else:
            row = [item]
        rows.append([_canonical(v) for v in row])
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, default=str))


def _match_expected_result(expected: Any, actual: Any) -> float:
    return 1.0 if _result_rows(expected) == _result_rows(actual) else 0.0


def _chunk_page(chunk: Any) -> int | None:
    meta = getattr(chunk, "metadata", {}) or {}
    for key in ("page_index", "page_number", "page", "page_num", "page_label"):
        value = meta.get(key)
        if value in (None, ""):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        return number + 1 if key == "page_index" else number
    return None


def _same_source(left: str, right: str) -> bool:
    a, b = normalize_source(left), normalize_source(right)
    return bool(a and b and (a == b or a in b or b in a))


def _visual_pages(result: Any, expected_sources: list[Any]) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    expected: list[tuple[str, int]] = []
    for source in parse_expected_sources(expected_sources):
        if source.page is not None:
            expected.append((normalize_source(source.name), source.page))
    actual: list[tuple[str, int]] = []
    for chunk in getattr(result, "reranked_chunks", None) or []:
        page = _chunk_page(chunk)
        if page is None:
            continue
        locator = str(getattr(chunk, "source_locator", "") or "")
        if locator:
            actual.append((normalize_source(locator), page))
    return expected, actual


def _cited_visual_pages(result: Any, answer: str | None) -> list[tuple[str, int]]:
    """Pages the answer cites by Image N; top-k evidence is not a citation."""
    chunks = list(getattr(result, "reranked_chunks", None) or [])
    cited: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for match in _VISUAL_CITATION.finditer(answer or ""):
        index = int(match.group(1)) - 1
        if not 0 <= index < len(chunks):
            continue
        chunk = chunks[index]
        page = _chunk_page(chunk)
        locator = str(getattr(chunk, "source_locator", "") or "")
        if page is None or not locator:
            continue
        key = (normalize_source(locator), page)
        if key not in seen:
            seen.add(key)
            cited.append(key)
    return cited


def _visual_citations(
    result: Any, expected_sources: list[Any], answer: str | None = None
) -> tuple[dict[str, float], dict[str, str]]:
    expected, evidence = _visual_pages(result, expected_sources)
    if not expected:
        return {}, {
            "visual_citation_recall": "no_expected_pages",
            "visual_citation_precision": "no_expected_pages",
        }
    matched_expected = sum(
        1
        for name, page in expected
        if any(page == actual_page and _same_source(name, actual_name) for actual_name, actual_page in evidence)
    )
    actual = _cited_visual_pages(result, answer)
    matched_actual = sum(
        1
        for actual_name, actual_page in actual
        if any(actual_page == page and _same_source(actual_name, name) for name, page in expected)
    )
    scores = {"visual_citation_recall": matched_expected / len(expected)}
    skipped: dict[str, str] = {}
    if actual:
        scores["visual_citation_precision"] = matched_actual / len(actual)
    else:
        skipped["visual_citation_precision"] = "no_visual_citations"
    return scores, skipped


def _route_actual(strategy: str, result: Any) -> str | None:
    if strategy == "adaptive":
        value = getattr(result, "adaptive_route", None)
        if value:
            return _norm(value)
        route = _norm(getattr(result, "route", None))
        if route == "normal":
            return "single_step"
        return route or None
    route = _norm(getattr(result, "route", None))
    return route or None


def _subquery_matches(expected: str, actual: str) -> bool:
    needle, hay = _norm(expected), _norm(actual)
    if not needle or not hay:
        return False
    if needle in hay or hay in needle:
        return True
    tokens = {token for token in re.findall(r"[a-z0-9]+", needle) if len(token) > 1}
    return bool(tokens) and len(tokens & set(re.findall(r"[a-z0-9]+", hay))) / len(tokens) >= 0.6


def strategy_extension_metrics(
    *,
    strategy: str | None,
    result: Any,
    metadata: dict[str, Any] | None,
    expected_sources: list[Any] | None = None,
    answer: str | None = None,
) -> tuple[dict[str, float], dict[str, str]]:
    strategy = _norm(strategy)
    ext = parse_extensions(metadata)
    scores: dict[str, float] = {}
    skipped: dict[str, str] = {}

    if strategy in ROUTE_STRATEGIES:
        if not ext.expected_route:
            skipped["route_accuracy"] = "no_expected_route"
        else:
            actual = _route_actual(strategy, result)
            if not actual:
                skipped["route_accuracy"] = "route_unavailable"
            else:
                scores["route_accuracy"] = 1.0 if actual == ext.expected_route else 0.0

    if strategy == "adaptive":
        rounds = getattr(result, "adaptive_rounds", None)
        scores["adaptive_rounds"] = float(rounds if isinstance(rounds, (int, float)) else 0)
        if not ext.expected_subqueries:
            skipped["subquery_recall"] = "no_expected_subqueries"
        else:
            actual_queries = list(getattr(result, "adaptive_queries", None) or [])
            if not actual_queries:
                skipped["subquery_recall"] = "no_adaptive_queries"
            else:
                matched = sum(
                    1
                    for expected in ext.expected_subqueries
                    if any(_subquery_matches(expected, actual) for actual in actual_queries)
                )
                scores["subquery_recall"] = matched / len(ext.expected_subqueries)

    if strategy == "structured":
        sql = getattr(result, "structured_sql", None)
        error = getattr(result, "structured_error", None)
        scores["sql_valid"] = 1.0 if sql and not error else 0.0
        if not ext.expected_sql:
            skipped["sql_exact_match"] = "no_expected_sql"
        else:
            scores["sql_exact_match"] = (
                1.0 if sql and _norm_sql(sql) == _norm_sql(ext.expected_sql) else 0.0
            )
        sql_ok = bool(sql) and not error
        if not ext.has_expected_result:
            skipped["execution_accuracy"] = "no_expected_result"
        else:
            actual_rows = getattr(result, "structured_rows", None) or []
            scores["execution_accuracy"] = (
                _match_expected_result(ext.expected_result, actual_rows)
                if sql_ok
                else 0.0
            )
        if not ext.expected_tables:
            skipped["table_recall"] = "no_expected_tables"
        else:
            actual_tables = (
                {
                    _norm(table)
                    for table in (getattr(result, "structured_tables", None) or [])
                    if table
                }
                if sql_ok
                else set()
            )
            expected_tables = {_norm(table) for table in ext.expected_tables}
            scores["table_recall"] = (
                len(expected_tables & actual_tables) / len(expected_tables)
                if expected_tables
                else 0.0
            )
        if not ext.expected_columns:
            skipped["column_recall"] = "no_expected_columns"
        else:
            actual_columns = (
                {
                    _norm(column)
                    for column in (getattr(result, "structured_columns", None) or [])
                    if column
                }
                if sql_ok
                else set()
            )
            expected_columns = {_norm(column) for column in ext.expected_columns}
            scores["column_recall"] = (
                len(expected_columns & actual_columns) / len(expected_columns)
                if expected_columns
                else 0.0
            )

    answer_text = answer if answer is not None else (getattr(result, "answer", "") or "")
    if strategy == "image_vision":
        visual_scores, visual_skips = _visual_citations(
            result, expected_sources or [], answer_text
        )
        scores.update(visual_scores)
        skipped.update(visual_skips)

    behavior = _norm((metadata or {}).get("expected_behavior"))
    if behavior:
        did_abstain = (
            _norm(getattr(result, "route", None)) == "abstained"
            or answered_abstention(answer_text)
        )
        expected_refusal = behavior == ABSTAIN_BEHAVIOR
        scores["over_refusal_rate"] = (
            1.0 if not expected_refusal and did_abstain else 0.0
        )
        scores["under_refusal_rate"] = (
            1.0 if expected_refusal and not did_abstain else 0.0
        )

    return scores, skipped
