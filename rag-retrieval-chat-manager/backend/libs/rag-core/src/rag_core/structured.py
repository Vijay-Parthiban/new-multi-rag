"""Structured RAG: schema inspection, read-only text-to-SQL, and result rows."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import psycopg
from functools import lru_cache

from openai import OpenAI
from rag_shared.config import Settings
from rag_shared.types import RerankedChunk
from shared_contracts.storage import STRUCTURED_META_TABLE

logger = logging.getLogger(__name__)

_IDENT_RE = re.compile(r"^[a-zA-Z0-9_]+$")
_META_TABLE = STRUCTURED_META_TABLE
_FORBIDDEN_SQL = re.compile(
    r"(?i)\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|merge|call|do)\b"
)
_SQL_START = re.compile(r"(?is)\b(select|with)\b")


@dataclass
class StructuredResult:
    chunks: list[RerankedChunk] = field(default_factory=list)
    sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    used_tables: list[str] = field(default_factory=list)
    latency_ms: dict[str, int] = field(default_factory=dict)
    error: str | None = None


def _safe_ident(name: str | None) -> str | None:
    if name and _IDENT_RE.fullmatch(name):
        return name
    return None


def _connect(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(settings.ingestion_database_url, connect_timeout=10)


def _table_metadata(conn: psycopg.Connection, schema: str) -> dict[str, str]:
    out: dict[str, str] = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema=%s AND table_name=%s",
            (schema, _META_TABLE),
        )
        if cur.fetchone():
            cur.execute(
                f'SELECT table_name, file_key FROM "{schema}"."{_META_TABLE}" ORDER BY table_name'
            )
            for table_name, file_key in cur.fetchall():
                safe = _safe_ident(str(table_name))
                if safe and safe not in {"chunks", _META_TABLE}:
                    out[safe] = str(file_key or "")
    if out:
        return out
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name",
            (schema,),
        )
        for (table_name,) in cur.fetchall():
            safe = _safe_ident(str(table_name))
            if safe and safe not in {"chunks", _META_TABLE}:
                out[safe] = ""
    return out


def _schema_description(
    conn: psycopg.Connection,
    schema: str,
    tables: dict[str, str],
) -> tuple[str, list[str]]:
    blocks: list[str] = []
    names = list(tables)
    for table in names[:30]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                (schema, table),
            )
            cols = [(str(c), str(t)) for c, t in cur.fetchall()]
            if not cols:
                continue
            blocks.append(f'Table "{schema}"."{table}" ({", ".join(f"{c} {t}" for c, t in cols)})')
            try:
                cur.execute(f'SELECT * FROM "{schema}"."{table}" LIMIT 3')
                col_names = [d.name for d in cur.description or []]
                sample_rows = [
                    {name: str(value)[:160] for name, value in zip(col_names, row)}
                    for row in cur.fetchall()
                ]
                for sample in sample_rows:
                    blocks.append(f"  sample: {json.dumps(sample, default=str)}")
            except Exception as exc:  # noqa: BLE001 - schema context is best effort
                logger.warning("structured_sample_failed table=%s error=%s", table, exc)
    return "\n".join(blocks), names


def _sql_prompt(query: str, schema: str, description: str) -> list[dict[str, str]]:
    system = (
        "You write safe PostgreSQL SELECT queries for a read-only analytics database. "
        "Use only the tables and columns in the provided schema. "
        "Return exactly one SQL query and no explanation. "
        "Never use INSERT, UPDATE, DELETE, DDL, COPY, or multiple statements. "
        "Always constrain row counts with LIMIT when appropriate."
    )
    user = (
        f"Schema: {schema}\n\n{description}\n\n"
        f"Question: {query}\n\nSQL:"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _extract_sql(raw: str) -> str | None:
    text = (raw or "").strip()
    fences = re.findall(r"```(?:sql)?\s*(.*?)```", text, flags=re.I | re.S)
    if fences:
        text = fences[0].strip()
    match = _SQL_START.search(text)
    if not match:
        return None
    text = text[match.start():].strip()
    text = text.split("\n\n", 1)[0].strip()
    if text.endswith(";"):
        text = text[:-1].strip()
    if ";" in text:
        return None
    if _FORBIDDEN_SQL.search(text):
        return None
    return text


def _run_read_only(settings: Settings, schema: str, sql: str) -> tuple[list[str], list[dict[str, Any]]]:
    with _connect(settings) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = 8000")
            cur.execute(f'SET LOCAL search_path TO "{schema}", public')
            cur.execute(sql)
            columns = [desc.name for desc in (cur.description or [])]
            rows = cur.fetchmany(100)
    return columns, [dict(zip(columns, row)) for row in rows]


@lru_cache(maxsize=16)
def _openai_client_for(base_url: str, api_key: str, client_cls: object) -> OpenAI:
    return client_cls(base_url=base_url, api_key=api_key)


def _openai_client(base_url: str, api_key: str) -> OpenAI:
    return _openai_client_for(base_url, api_key, OpenAI)


def answer_structured(
    settings: Settings,
    *,
    query: str,
    schema: str,
    model: str | None = None,
    source_id: str | None = None,
) -> StructuredResult:
    """Inspect the product's structured tables, generate SQL, and execute it read-only."""
    started = time.perf_counter()
    latency: dict[str, int] = {}
    safe_schema = _safe_ident(schema)
    if not safe_schema:
        return StructuredResult(error="Structured RAG needs a valid PostgreSQL schema.")
    try:
        conn = _connect(settings)
    except Exception as exc:  # noqa: BLE001
        return StructuredResult(error=f"Structured store unavailable: {exc}")
    try:
        tables = _table_metadata(conn, safe_schema)
        if not tables:
            return StructuredResult(
                error="No structured tables are indexed for this Knowledge Product."
            )
        description, table_names = _schema_description(conn, safe_schema, tables)
    finally:
        conn.close()
    if not description:
        return StructuredResult(error="The structured tables have no readable columns.")

    t0 = time.perf_counter()
    try:
        response = _openai_client(
            settings.litellm_base_url, settings.openai_api_key
        ).chat.completions.create(
            model=model or settings.chat_model,
            messages=_sql_prompt(query, safe_schema, description),
            max_tokens=16384,
            temperature=0.0,
        )
        raw_sql = (response.choices[0].message.content or "").strip()
    except Exception as exc:  # noqa: BLE001
        return StructuredResult(error=f"SQL generation failed: {exc}")
    latency["structured_sql_generate"] = int((time.perf_counter() - t0) * 1000)
    sql = _extract_sql(raw_sql)
    if not sql:
        return StructuredResult(
            sql=raw_sql[:500],
            tables=table_names,
            latency_ms=latency,
            error="The model did not return a safe read-only SELECT query.",
        )

    t0 = time.perf_counter()
    try:
        columns, rows = _run_read_only(settings, safe_schema, sql)
    except Exception as exc:  # noqa: BLE001
        latency["structured_query"] = int((time.perf_counter() - t0) * 1000)
        return StructuredResult(
            sql=sql,
            tables=table_names,
            latency_ms=latency,
            error=f"SQL execution failed: {exc}",
        )
    latency["structured_query"] = int((time.perf_counter() - t0) * 1000)
    latency["structured_total"] = int((time.perf_counter() - started) * 1000)

    used = [name for name in table_names if re.search(rf"\b{re.escape(name)}\b", sql)] or table_names
    source_locators = list(dict.fromkeys(tables.get(name) or f"{safe_schema}.{name}" for name in used))
    source_locator = ", ".join(source_locators[:4]) or "structured"
    rows_preview = rows[:50]
    content = (
        f"Structured query result from {', '.join(used[:8])}.\n"
        f"SQL:\n{sql}\n\n"
        f"Columns: {', '.join(columns)}\n"
        f"Rows ({len(rows_preview)} shown):\n"
        f"{json.dumps(rows_preview, default=str, ensure_ascii=False)}"
    )
    chunk = RerankedChunk(
        id="structured-query-result",
        content=content[:30000],
        source_type="file_ingest",
        source_id=source_id or "structured",
        source_locator=source_locator,
        chunk_index=0,
        chunk_type="structured",
        title=", ".join(used[:4]) or "structured",
        retrieval_score=1.0,
        rerank_score=1.0,
        metadata={"schema": safe_schema, "tables": used, "sql": sql},
    )
    return StructuredResult(
        chunks=[chunk],
        sql=sql,
        rows=rows,
        columns=columns,
        tables=table_names,
        used_tables=used[:8],
        latency_ms=latency,
    )
