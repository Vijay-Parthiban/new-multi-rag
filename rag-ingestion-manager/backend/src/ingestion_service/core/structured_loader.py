"""Load structured files into the Knowledge Product's relational schema.

CSV, Excel, Parquet, JSON and XML become real tables; a ``.sql`` script runs
against the same schema. The tables sit beside the regular ``chunks`` table, so
the Structured RAG strategy can inspect their schemas and run read-only SQL.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine
from shared_contracts.storage import STRUCTURED_META_TABLE

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".csv", ".xlsx", ".xls", ".parquet", ".json", ".xml", ".sql"}
_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
_META_TABLE = STRUCTURED_META_TABLE


def is_structured_file(file_key: str) -> bool:
    return Path(file_key).suffix.lower() in SUPPORTED_SUFFIXES


def _pg_url(settings: Any) -> str:
    url = str(settings.database_url or "")
    return url.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgres://", "postgresql://"
    )


def _identifier(value: str, fallback: str = "table") -> str:
    clean = _IDENT_RE.sub("_", str(value or "")).strip("_").lower()
    clean = re.sub(r"_+", "_", clean)
    if not clean:
        clean = fallback
    if clean[0].isdigit():
        clean = f"t_{clean}"
    return clean[:48]


def _table_name(file_key: str, sheet: str | None = None) -> str:
    stem = _identifier(Path(file_key).stem, "structured")
    suffix = f"_{_identifier(sheet)}" if sheet else ""
    name = f"{stem}{suffix}"[:54]
    if name in {"chunks", _META_TABLE}:
        name = f"st_{name}"
    return name


def _sanitize_columns(columns: list[Any]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for raw in columns:
        base = _identifier(str(raw), "column")
        count = seen.get(base, 0)
        seen[base] = count + 1
        out.append(base if count == 0 else f"{base}_{count + 1}")
    return out


def _json_frames(path: Path) -> list[tuple[str | None, pd.DataFrame]]:
    payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    if isinstance(payload, list):
        return [(None, pd.json_normalize(payload))]
    if isinstance(payload, dict):
        frames: list[tuple[str | None, pd.DataFrame]] = []
        for key, value in payload.items():
            if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
                frames.append((_identifier(key, "records"), pd.json_normalize(value)))
        if frames:
            return frames
        return [(None, pd.json_normalize([payload]))]
    return [(None, pd.DataFrame({"value": [payload]}))]


def _flatten_xml(elem: ET.Element, prefix: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {}
    for key, value in elem.attrib.items():
        row[_identifier(f"{prefix}{key}")] = value
    text = (elem.text or "").strip()
    children = list(elem)
    if text and not children:
        row[_identifier(prefix.rstrip("_") or "value")] = text
    for child in children:
        tag = _identifier(child.tag)
        key = f"{prefix}{tag}"
        grand = list(child)
        if grand:
            row.update(_flatten_xml(child, f"{key}_"))
        else:
            value = (child.text or "").strip()
            if child.attrib:
                for akey, avalue in child.attrib.items():
                    row[_identifier(f"{key}_{akey}")] = avalue
            if key in row:
                existing = row[key]
                row[key] = (
                    f"{existing}, {value}" if existing and value else existing or value
                )
            else:
                row[key] = value
    return row


def _xml_frame(path: Path) -> pd.DataFrame:
    root = ET.parse(path).getroot()
    rows = [_flatten_xml(child) for child in list(root)]
    if not rows:
        rows = [_flatten_xml(root, "root_") or {"value": (root.text or "").strip()}]
    return pd.DataFrame(rows)


def _frames(path: Path, suffix: str) -> list[tuple[str | None, pd.DataFrame]]:
    if suffix == ".csv":
        return [(None, pd.read_csv(path))]
    if suffix == ".parquet":
        return [(None, pd.read_parquet(path))]
    if suffix in {".xlsx", ".xls"}:
        sheets = pd.read_excel(path, sheet_name=None)
        return [(str(name), frame) for name, frame in sheets.items()]
    if suffix == ".json":
        return _json_frames(path)
    if suffix == ".xml":
        return [(None, _xml_frame(path))]
    return []


def _connect(settings: Any):
    import psycopg2

    return psycopg2.connect(_pg_url(settings))


def _ensure_meta(cur, schema: str) -> str:
    meta = f'"{schema}"."{_META_TABLE}"'
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {meta} (
            id SERIAL PRIMARY KEY,
            table_name TEXT NOT NULL,
            file_key TEXT NOT NULL,
            source_id TEXT,
            format TEXT,
            row_count INT DEFAULT 0,
            loaded_at TIMESTAMPTZ DEFAULT NOW()
        )
        """
    )
    return meta


def purge_structured_file(dest_config: dict[str, Any], file_key: str, source_id: str | None = None) -> int:
    """Drop the structured tables this file wrote and remove their metadata rows."""
    settings = _settings()
    schema = _schema_name(dest_config)
    dropped = 0
    try:
        conn = _connect(settings)
    except Exception as exc:
        logger.warning("structured_purge_connect_failed file=%s error=%s", file_key, exc)
        return 0
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                meta = _ensure_meta(cur, schema)
                if source_id:
                    cur.execute(
                        f"SELECT table_name FROM {meta} WHERE file_key = %s AND source_id = %s",
                        (file_key, source_id),
                    )
                else:
                    cur.execute(f"SELECT table_name FROM {meta} WHERE file_key = %s", (file_key,))
                for (table_name,) in cur.fetchall():
                    safe = _identifier(table_name)
                    if safe not in {"chunks", _META_TABLE}:
                        cur.execute(f'DROP TABLE IF EXISTS "{schema}"."{safe}" CASCADE')
                        dropped += 1
                if source_id:
                    cur.execute(
                        f"DELETE FROM {meta} WHERE file_key = %s AND source_id = %s",
                        (file_key, source_id),
                    )
                else:
                    cur.execute(f"DELETE FROM {meta} WHERE file_key = %s", (file_key,))
    except Exception as exc:
        logger.warning("structured_purge_failed file=%s error=%s", file_key, exc)
    finally:
        conn.close()
    return dropped


def load_structured_file(
    dest_config: dict[str, Any],
    file_key: str,
    path: Path,
    source_id: str,
) -> list[str]:
    """Load one structured file into the destination schema. Returns table names."""
    settings = _settings()
    schema = _schema_name(dest_config)
    suffix = Path(file_key).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        return []

    purge_structured_file(dest_config, file_key, source_id)
    conn = _connect(settings)
    tables: list[str] = []
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                _ensure_meta(cur, schema)
        if suffix == ".sql":
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}", public')
                cur.execute(path.read_text(encoding="utf-8", errors="replace"))
                sql_tables = re.findall(
                    r"(?i)\bCREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+([\"\w.]+)",
                    path.read_text(encoding="utf-8", errors="replace"),
                )
            tables = []
            with conn.cursor() as cur:
                for raw in sql_tables:
                    name = raw.split(".")[-1].strip('"')
                    safe = _identifier(name)
                    cur.execute(
                        "SELECT 1 FROM information_schema.tables WHERE table_schema=%s AND table_name=%s",
                        (schema, safe),
                    )
                    if cur.fetchone():
                        cur.execute(f'SELECT COUNT(*) FROM "{schema}"."{safe}"')
                        count = int(cur.fetchone()[0])
                        tables.append(safe)
                        cur.execute(
                            f"INSERT INTO \"{schema}\".\"{_META_TABLE}\" "
                            "(table_name, file_key, source_id, format, row_count) "
                            "VALUES (%s, %s, %s, %s, %s)",
                            (safe, file_key, source_id, suffix.lstrip("."), count),
                        )
            conn.commit()
            logger.info("structured_sql_loaded schema=%s file=%s tables=%s", schema, file_key, tables)
            return tables

        frames = _frames(path, suffix)
        if not frames:
            return []
        engine = create_engine(_pg_url(settings))
        try:
            with engine.begin() as sql_conn:
                for sheet, frame in frames:
                    if frame is None or frame.empty:
                        continue
                    frame = frame.copy()
                    frame.columns = _sanitize_columns(list(frame.columns))
                    frame = frame.where(pd.notnull(frame), None)
                    name = _table_name(file_key, sheet)
                    frame.to_sql(name, sql_conn, schema=schema, if_exists="replace", index=False)
                    cur = conn.cursor()
                    cur.execute(
                        f"INSERT INTO \"{schema}\".\"{_META_TABLE}\" "
                        "(table_name, file_key, source_id, format, row_count) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (name, file_key, source_id, suffix.lstrip("."), len(frame)),
                    )
                    conn.commit()
                    tables.append(name)
        finally:
            engine.dispose()
        logger.info(
            "structured_tables_loaded schema=%s file=%s format=%s tables=%s",
            schema,
            file_key,
            suffix,
            tables,
        )
        return tables
    finally:
        conn.close()


def _settings() -> Any:
    from src.shared.config.settings import get_settings

    return get_settings()


def _schema_name(dest_config: dict[str, Any]) -> str:
    raw = str(dest_config.get("schema_name") or "public").strip().lower()
    if raw == "public" or not re.fullmatch(r"[a-zA-Z0-9_]+", raw):
        return "public"
    return raw
