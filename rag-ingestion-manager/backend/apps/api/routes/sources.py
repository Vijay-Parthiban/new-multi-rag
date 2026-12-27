"""Sources API — CRUD for external data sources backed by Airbyte/Pathway connectors.

Each source is a MinIO bucket that can have multiple Airbyte connectors feeding into it.
Two monitoring modes at two points:
  - Connectors → Source: how connectors sync into the bucket (per-connector)
  - Source → Pipeline: how bucket changes trigger pipeline re-indexing (per-link or source default)
"""

import asyncio
import logging
import os
import shutil
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Query, Response
logger = logging.getLogger(__name__)
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.file_manager.core.errors import ConflictError, NotFoundError, ValidationError
from src.file_manager.utils.paths import sanitize_directory_name, sanitize_file_name, storage_root
from src.shared.db.session import get_db
from src.shared.storage import ensure_bucket
from src.shared.db.models import (
    Source,
    SourceConnector,
    SourceMonitorMode,
    SourceScrapeFile,
    Pipeline,
    PipelineSource,
    KnowledgeProductSource,
)
from src.shared.config.settings import get_settings
from src.ingestion_service.core.pathway_sync import register_source_poller, stop_source_poller
router = APIRouter(prefix="/api/sources", tags=["sources"])
settings = get_settings()

# Apache NiFi connector catalog. Only these connectors have a NiFi sync path that
# lands objects in the source MinIO bucket.
CONNECTOR_OPTIONS = [
    {"id": "google_drive", "label": "Google Drive", "description": "Sync documents and folders from Google Drive"},
    {"id": "s3", "label": "Amazon S3", "description": "Sync objects from an Amazon S3 bucket"},
    {"id": "azure_blob", "label": "Azure Blob Storage", "description": "Sync blobs from an Azure storage container"},
]

VALID_CONNECTOR_IDS = {c["id"] for c in CONNECTOR_OPTIONS}


# ── Pydantic request models ──────────────────────────────────────────────


class ConnectorCreateRequest(BaseModel):
    connector_type: str = Field(min_length=1, max_length=64)
    config: dict = Field(default_factory=dict)
    monitor_mode: Literal["live", "scheduled"] = "live"
    sync_interval_minutes: int | None = Field(default=None, ge=1)
    sync_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    enabled: bool = True


class ConnectorUpdateRequest(BaseModel):
    config: dict | None = None
    monitor_mode: Literal["live", "scheduled"] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=1)
    sync_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    enabled: bool | None = None


class SourceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    source_type: Literal["minio", "minio_manual", "local_filesystem"] | str | None = Field(default="minio")
    # Legacy single-connector fields (backward compat)
    connector_type: str | None = Field(default=None, max_length=64)
    config: dict = Field(default_factory=dict)
    # Multi-connector: initial connectors to add
    connectors: list[ConnectorCreateRequest] = Field(default_factory=list)
    # Source-level monitoring defaults
    connector_monitor_mode: Literal["live", "scheduled"] = "live"
    connector_sync_interval_minutes: int | None = Field(default=None, ge=1)
    connector_sync_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    pipeline_monitor_mode: Literal["live", "scheduled"] = "live"
    pipeline_sync_interval_minutes: int | None = Field(default=None, ge=1)
    # Legacy compat
    monitor_mode: Literal["live", "scheduled"] = "live"
    sync_interval_minutes: int | None = Field(default=None, ge=1)


class SourceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    config: dict | None = None
    connector_monitor_mode: Literal["live", "scheduled"] | None = None
    connector_sync_interval_minutes: int | None = Field(default=None, ge=1)
    connector_sync_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    pipeline_monitor_mode: Literal["live", "scheduled"] | None = None
    pipeline_sync_interval_minutes: int | None = Field(default=None, ge=1)
    enabled: bool | None = None
    # Per-source webscraping. `webscrape_max_depth` 0 means the linked page only.
    webscrape_enabled: bool | None = None
    webscrape_max_depth: int | None = Field(default=None, ge=0, le=5)
    webscrape_max_pages: int | None = Field(default=None, ge=1, le=500)
    # Legacy compat
    monitor_mode: Literal["live", "scheduled"] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=1)


class LinkPipelineRequest(BaseModel):
    monitor_mode: Literal["live", "scheduled"] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=1)


# ── Serialization helpers ─────────────────────────────────────────────────


_REDACTED = "***REDACTED***"
_SECRET_CONFIG_KEYS = {
    "private_key",
    "client_secret",
    "password",
    "secret",
    "api_key",
    "secret_access_key",
    "access_token",
    "refresh_token",
    "token",
}


def _redact_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                _REDACTED
                if str(key).lower() in _SECRET_CONFIG_KEYS and isinstance(item, str)
                else _redact_secrets(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_secrets(item) for item in value]
    return value


def _preserve_redacted_secrets(incoming: Any, existing: Any) -> Any:
    """Keep stored secrets when an edit sends back the redacted API response."""
    if isinstance(incoming, dict) and isinstance(existing, dict):
        preserved: dict[str, Any] = {}
        for key, item in incoming.items():
            previous = existing.get(key)
            if item == _REDACTED:
                preserved[key] = previous if previous is not None else item
            else:
                preserved[key] = _preserve_redacted_secrets(item, previous)
        return preserved
    if isinstance(incoming, list) and isinstance(existing, list):
        return [
            _preserve_redacted_secrets(item, existing[index] if index < len(existing) else None)
            for index, item in enumerate(incoming)
        ]
    return incoming


def _connector_to_dict(c: SourceConnector) -> dict:
    return {
        "id": str(c.id),
        "source_id": str(c.source_id),
        "connector_type": c.connector_type,
        "config": _redact_secrets(c.config or {}),
        "monitor_mode": c.monitor_mode.value if c.monitor_mode else "live",
        "sync_interval_minutes": c.sync_interval_minutes,
        "sync_interval_seconds": getattr(c, "sync_interval_seconds", None),
        "enabled": c.enabled,
        "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
        "status": c.status,
        "error_message": c.error_message,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _force_rmtree(path: Path) -> None:
    """Recursively delete a directory on Windows/POSIX, handling read-only files."""
    if not path.exists():
        return
    def _on_error(func, path_str, exc_info):
        try:
            os.chmod(path_str, stat.S_IWRITE)
            func(path_str)
        except Exception as exc:
            logger.warning("force_rmtree_error path=%s error=%s", path_str, exc)
    shutil.rmtree(path, onerror=_on_error)


def _is_local_source(s: Source) -> bool:
    if s.connector_type == "local_filesystem":
        return True
    if (s.config or {}).get("source_type") == "local_filesystem":
        return True
    if (s.config or {}).get("folder_name"):
        return True
    if s.minio_bucket and (s.minio_bucket.startswith("local-") or "local" in s.minio_bucket):
        return True
    return False


def _is_manual_minio_source(s: Source) -> bool:
    if s.connector_type in ("manual_upload", "minio_manual"):
        return True
    if (s.config or {}).get("source_type") == "minio_manual":
        return True
    if (s.config or {}).get("mode") == "manual_upload":
        return True
    return False

async def _cleanup_orphaned_local_sources(db: AsyncSession) -> None:
    """Purge local_sources folders on disk that no longer have a corresponding active DB source."""
    try:
        local_root = storage_root() / "local_sources"
        if not local_root.exists():
            return
        result = await db.execute(select(Source))
        sources = result.scalars().all()
        active_folders = set()
        for s in sources:
            if _is_local_source(s):
                fn = (s.config or {}).get("folder_name") or (s.minio_bucket.replace("local-", "") if s.minio_bucket else None)
                if fn:
                    active_folders.add(fn)
        def _scan_and_remove():
            for child in local_root.iterdir():
                if child.is_dir() and child.name not in active_folders:
                    logger.info("Removing orphaned local source directory: %s", child)
                    _force_rmtree(child)
        await asyncio.to_thread(_scan_and_remove)
    except Exception as exc:
        logger.warning("Failed running orphaned local sources cleanup: %s", exc)

def _trigger_sync_in_background(source: Source) -> None:
    async def _runner():
        from src.shared.db.session import AsyncSessionLocal
        from src.ingestion_service.core.pathway_sync import _trigger_pipeline_syncs
        try:
            async with AsyncSessionLocal() as db_session:
                db_source = await db_session.get(Source, source.id)
                if db_source:
                    await _trigger_pipeline_syncs(db_session, db_source)
        except Exception as exc:
            logger.error("Background sync trigger failed for source %s: %s", source.id, exc)
    asyncio.create_task(_runner())


def _scan_webscrape_in_background(source_id) -> None:
    """Detect the webscrape manifests of one source without blocking the request."""
    async def _runner():
        from src.ingestion_service.core.webscrape import scan_source_manifests_by_id
        try:
            await scan_source_manifests_by_id(source_id)
        except Exception as exc:
            logger.error("Background webscrape scan failed for source %s: %s", source_id, exc)
    asyncio.create_task(_runner())


async def _source_to_dict(s: Source) -> dict:
    try:
        pipelines = s.pipelines or []
    except Exception:
        pipelines = []
    try:
        connectors = s.connectors or []
    except Exception:
        connectors = []

    is_local = _is_local_source(s)
    is_manual = _is_manual_minio_source(s)
    source_type = "local_filesystem" if is_local else ("minio_manual" if is_manual else "minio")

    return {
        "id": str(s.id),
        "name": s.name,
        "source_type": source_type,
        "is_manual": is_manual,
        "is_local": is_local,
        "local_path": (s.config or {}).get("local_path") if is_local else None,
        "connector_type": s.connector_type,
        "config": _redact_secrets(s.config or {}),
        "connector_monitor_mode": s.connector_monitor_mode.value if s.connector_monitor_mode else "live",
        "connector_sync_interval_minutes": s.connector_sync_interval_minutes,
        "connector_sync_interval_seconds": getattr(s, "connector_sync_interval_seconds", None),
        "pipeline_monitor_mode": s.pipeline_monitor_mode.value if s.pipeline_monitor_mode else "live",
        "pipeline_sync_interval_minutes": s.pipeline_sync_interval_minutes,
        "minio_bucket": s.minio_bucket,
        "sync_interval_minutes": s.sync_interval_minutes,
        "enabled": s.enabled,
        "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
        "status": s.status,
        "total_files": getattr(s, "total_files", 0) or 0,
        "total_size_bytes": getattr(s, "total_size_bytes", 0) or 0,
        "webscrape_enabled": bool(getattr(s, "webscrape_enabled", False)),
        "webscrape_max_depth": int(getattr(s, "webscrape_max_depth", 0) or 0),
        "webscrape_max_pages": int(getattr(s, "webscrape_max_pages", 50) or 50),
        "error_message": s.error_message,
        "pipeline_ids": [str(ps.pipeline_id) for ps in pipelines],
        "pipeline_links": [
            {
                "pipeline_id": str(ps.pipeline_id),
                "monitor_mode": ps.monitor_mode.value if ps.monitor_mode else None,
                "sync_interval_minutes": ps.sync_interval_minutes,
            }
            for ps in pipelines
        ],
        "connectors": [_connector_to_dict(c) for c in connectors],
        "connector_count": len(connectors),
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
    }

def _make_bucket_name(source_id: str, name: str) -> str:
    """Generate a deterministic MinIO bucket name for a source."""
    safe_name = name.lower().replace(" ", "-").replace("_", "-")
    short_id = source_id[:8]
    return f"{settings.minio_bucket_prefix}-{safe_name}-{short_id}"


# ── Connector catalog ────────────────────────────────────────────────────


@router.get("/connectors", status_code=200)
async def list_connectors():
    """Return the Apache NiFi connector catalog."""
    return {"connectors": CONNECTOR_OPTIONS}


# ── Source CRUD ───────────────────────────────────────────────────────────


@router.get("", status_code=200)
async def list_sources(db: Annotated[AsyncSession, Depends(get_db)]):
    await _cleanup_orphaned_local_sources(db)
    result = await db.execute(
        select(Source)
        .options(selectinload(Source.pipelines), selectinload(Source.connectors))
        .order_by(Source.created_at.desc())
    )
    sources = result.scalars().all()
    return [await _source_to_dict(s) for s in sources]
@router.post("", status_code=201)
async def create_source(
    body: SourceCreateRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Create a new NiFi connector source or MinIO manual upload source."""
    is_manual = body.source_type == "minio_manual" or body.connector_type in ("manual_upload", "minio_manual")

    # Check name uniqueness
    existing = await db.execute(select(Source).where(Source.name == body.name.strip()))
    if existing.scalar_one_or_none():
        raise ConflictError("SOURCE_EXISTS", f"A source named '{body.name}' already exists.")

    source_id = uuid.uuid4()

    if is_manual:
        bucket = _make_bucket_name(str(source_id), body.name.strip())
        config = body.config or {}
        config["source_type"] = "minio_manual"
        config["mode"] = "manual_upload"

        source = Source(
            id=source_id,
            name=body.name.strip(),
            connector_type="manual_upload",
            config=config,
            connector_monitor_mode=SourceMonitorMode(body.connector_monitor_mode),
            connector_sync_interval_minutes=body.connector_sync_interval_minutes,
            connector_sync_interval_seconds=body.connector_sync_interval_seconds,
            pipeline_monitor_mode=SourceMonitorMode(body.pipeline_monitor_mode),
            pipeline_sync_interval_minutes=body.pipeline_sync_interval_minutes,
            minio_bucket=bucket,
            status="synced",
            sync_interval_minutes=body.sync_interval_minutes,
        )
        db.add(source)
        await db.commit()
        await ensure_bucket(bucket)
        res = await db.execute(
            select(Source)
            .options(selectinload(Source.pipelines), selectinload(Source.connectors))
            .where(Source.id == source_id)
        )
        refreshed_source = res.scalar_one()
        return await _source_to_dict(refreshed_source)

    # MinIO / Multi-connector source path
    connector_requests: list[ConnectorCreateRequest] = []
    if body.connectors:
        connector_requests = body.connectors
    elif body.connector_type and body.connector_type not in ("minio", "local_filesystem"):
        connector_requests = [
            ConnectorCreateRequest(
                connector_type=body.connector_type,
                config=body.config,
                monitor_mode=body.monitor_mode,
                sync_interval_minutes=body.sync_interval_minutes,
                sync_interval_seconds=body.connector_sync_interval_seconds,
            )
        ]

    for cr in connector_requests:
        if cr.connector_type not in VALID_CONNECTOR_IDS:
            raise ValidationError(
                "INVALID_CONNECTOR",
                f"Unknown connector type '{cr.connector_type}'. "
                f"Valid options: {sorted(VALID_CONNECTOR_IDS)}",
            )

    bucket = _make_bucket_name(str(source_id), body.name.strip())

    source = Source(
        id=source_id,
        name=body.name.strip(),
        connector_type=body.connector_type,
        config=body.config,
        connector_monitor_mode=SourceMonitorMode(body.connector_monitor_mode),
        connector_sync_interval_minutes=body.connector_sync_interval_minutes,
        connector_sync_interval_seconds=body.connector_sync_interval_seconds,
        pipeline_monitor_mode=SourceMonitorMode(body.pipeline_monitor_mode),
        pipeline_sync_interval_minutes=body.pipeline_sync_interval_minutes,
        minio_bucket=bucket,
        sync_interval_minutes=body.sync_interval_minutes,
    )
    db.add(source)

    for cr in connector_requests:
        connector = SourceConnector(
            source_id=source_id,
            connector_type=cr.connector_type,
            config=cr.config,
            monitor_mode=SourceMonitorMode(cr.monitor_mode),
            sync_interval_minutes=cr.sync_interval_minutes,
            sync_interval_seconds=cr.sync_interval_seconds,
            enabled=cr.enabled,
        )
        db.add(connector)

    await db.commit()
    source = await db.get(Source, source.id)

    await ensure_bucket(bucket)

    result = await db.execute(
        select(Source)
        .options(selectinload(Source.pipelines), selectinload(Source.connectors))
        .where(Source.id == source.id)
    )
    refreshed_source = result.scalar_one()
    await register_source_poller(refreshed_source.id)
    return await _source_to_dict(refreshed_source)


@router.get("/{source_id}", status_code=200)
async def get_source(source_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(Source)
        .options(selectinload(Source.pipelines), selectinload(Source.connectors))
        .where(Source.id == source_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")
    return await _source_to_dict(source)

@router.patch("/{source_id}", status_code=200)
async def update_source(
    source_id: uuid.UUID,
    body: SourceUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    if body.name is not None:
        existing = await db.execute(
            select(Source).where(Source.name == body.name.strip(), Source.id != source_id)
        )
        if existing.scalar_one_or_none():
            raise ConflictError("NAME_IN_USE", "Another source already uses this name.")
        source.name = body.name.strip()
    if body.config is not None:
        source.config = _preserve_redacted_secrets(body.config, source.config or {})

    old_pipeline_mode = source.pipeline_monitor_mode

    # Handle legacy monitor_mode field
    if body.monitor_mode is not None and body.connector_monitor_mode is None:
        body.connector_monitor_mode = body.monitor_mode
    if body.sync_interval_minutes is not None and body.connector_sync_interval_minutes is None:
        body.connector_sync_interval_minutes = body.sync_interval_minutes

    if body.connector_monitor_mode is not None:
        source.connector_monitor_mode = SourceMonitorMode(body.connector_monitor_mode)
    if body.connector_sync_interval_minutes is not None:
        source.connector_sync_interval_minutes = body.connector_sync_interval_minutes
    if body.connector_sync_interval_seconds is not None:
        source.connector_sync_interval_seconds = body.connector_sync_interval_seconds
    if body.pipeline_monitor_mode is not None:
        source.pipeline_monitor_mode = SourceMonitorMode(body.pipeline_monitor_mode)
    if body.pipeline_sync_interval_minutes is not None:
        source.pipeline_sync_interval_minutes = body.pipeline_sync_interval_minutes
    if body.enabled is not None:
        source.enabled = body.enabled
    if body.webscrape_max_depth is not None:
        source.webscrape_max_depth = body.webscrape_max_depth
    if body.webscrape_max_pages is not None:
        source.webscrape_max_pages = body.webscrape_max_pages
    if body.webscrape_enabled is not None:
        source.webscrape_enabled = body.webscrape_enabled

    await db.commit()

    if body.webscrape_enabled is True:
        # Start any manifest that is already in the bucket, without waiting for the
        # reconciler. Fire and forget: the response does not depend on the scan.
        _scan_webscrape_in_background(source_id)

    # Handle pipeline monitor mode changes (bucket notifications)
    if body.pipeline_monitor_mode is not None and old_pipeline_mode != source.pipeline_monitor_mode:
        try:
            from src.shared.storage.s3_client import setup_bucket_notification
            if source.pipeline_monitor_mode == SourceMonitorMode.LIVE:
                api_base = getattr(settings, "internal_api_url", "http://localhost:8000")
                webhook_url = f"{api_base}/api/sources/{source.id}/events"
                await setup_bucket_notification(source.minio_bucket, webhook_url)
                logger.info("bucket_notification_enabled source=%s", source.id)
            else:
                logger.info("monitor_mode_changed_to_scheduled source=%s", source.id)
        except Exception as exc:
            logger.warning("bucket_notification_update_failed source=%s error=%s", source.id, exc)

    # `updated_at` carries a server-side onupdate, so SQLAlchemy expires it after
    # an emitted UPDATE. Refresh inside the async context or serialising it later
    # raises MissingGreenlet.
    await db.refresh(source)
    await register_source_poller(source_id)
    return await _source_to_dict(source)


@router.delete("/{source_id}", status_code=200)
async def delete_source(
    source_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]
):
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    await db.execute(delete(KnowledgeProductSource).where(KnowledgeProductSource.source_id == source_id))
    await db.execute(delete(PipelineSource).where(PipelineSource.source_id == source_id))
    await db.execute(delete(SourceScrapeFile).where(SourceScrapeFile.source_id == source_id))
    is_local = _is_local_source(source)
    if is_local:
        try:
            folder_name = (source.config or {}).get("folder_name") or (source.minio_bucket.replace("local-", "") if source.minio_bucket else "")
            if folder_name:
                local_dir = storage_root() / "local_sources" / folder_name
                if local_dir.exists():
                    await asyncio.to_thread(_force_rmtree, local_dir)
                    logger.info("Deleted local source directory %s for source %s", local_dir, source_id)
        except Exception as exc:
            logger.error("Failed deleting local source directory for source %s: %s", source_id, exc)
    elif source.minio_bucket:
        try:
            from src.shared.storage import delete_bucket as s3_delete_bucket
            await s3_delete_bucket(source.minio_bucket)
        except Exception as exc:
            logger.error("Failed deleting MinIO bucket %s for source %s: %s", source.minio_bucket, source_id, exc)
    await db.delete(source)
    await db.commit()
    await _cleanup_orphaned_local_sources(db)
    stop_source_poller(source_id)
    return {"status": "deleted", "id": str(source_id)}


@router.get("/{source_id}/webscrape", status_code=200)
async def get_source_webscrape(
    source_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Return the webscrape switch and the state of each detected manifest.

    A manifest is a `*_scrp.txt` object in this source's bucket. `pages_scraped` counts
    the `.md` objects this source has written for it.
    """
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    result = await db.execute(
        select(SourceScrapeFile)
        .where(SourceScrapeFile.source_id == source_id)
        .order_by(SourceScrapeFile.file_key)
    )
    rows = list(result.scalars().all())
    return {
        "enabled": bool(getattr(source, "webscrape_enabled", False)),
        "max_depth": int(getattr(source, "webscrape_max_depth", 0) or 0),
        "max_pages": int(getattr(source, "webscrape_max_pages", 50) or 50),
        "manifests": [
            {
                "file_key": row.file_key,
                "status": row.status,
                "seeds_planned": int(row.seeds_planned or 0),
                "pages_scraped": int(row.pages_scraped or 0),
                "generated_keys": list(row.generated_keys or []),
                "error_message": row.error_message,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
    }


@router.post("/{source_id}/webscrape/scan", status_code=200)
async def scan_source_webscrape(
    source_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Detect the manifests of this source now, for the page's Rescan button.

    A changed manifest is enqueued, a finished one is retried, and a removed one has its
    generated pages purged.
    """
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")
    if not source.webscrape_enabled:
        raise ValidationError(
            "WEBSCRAPE_DISABLED",
            "Turn on web scraping for this source before you scan.",
        )

    from src.ingestion_service.core.webscrape import scan_source_manifests

    return await scan_source_manifests(db, source, force=True)

@router.post("/{source_id}/connectors", status_code=201)
async def add_source_connector(
    source_id: uuid.UUID,
    body: ConnectorCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Attach a new connector to a source."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    if _is_local_source(source):
        raise ValidationError(
            "CONNECTORS_NOT_SUPPORTED",
            "Local File System sources do not support connectors."
        )

    if body.connector_type not in VALID_CONNECTOR_IDS:
        raise ValidationError(
            "INVALID_CONNECTOR",
            f"Unknown connector type '{body.connector_type}'. "
            f"Valid options: {sorted(VALID_CONNECTOR_IDS)}",
        )

    connector = SourceConnector(
        source_id=source_id,
        connector_type=body.connector_type,
        config=body.config,
        monitor_mode=SourceMonitorMode(body.monitor_mode),
        sync_interval_minutes=body.sync_interval_minutes,
        sync_interval_seconds=body.sync_interval_seconds,
        enabled=body.enabled,
    )
    db.add(connector)
    await db.commit()

    connector = await db.get(SourceConnector, connector.id)

    # Trigger initial sync if enabled
    if connector.enabled:
        try:
            from src.shared.queue.client import enqueue_pathway_sync
            await enqueue_pathway_sync(source_id)
        except Exception:
            pass

    await register_source_poller(source_id)
    return _connector_to_dict(connector)


@router.get("/{source_id}/connectors/{connector_id}", status_code=200)
async def get_source_connector(
    source_id: uuid.UUID,
    connector_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get a specific connector."""
    connector = await db.get(SourceConnector, connector_id)
    if not connector or connector.source_id != source_id:
        raise NotFoundError("CONNECTOR_NOT_FOUND", "Connector not found.")
    return _connector_to_dict(connector)


@router.patch("/{source_id}/connectors/{connector_id}", status_code=200)
async def update_source_connector(
    source_id: uuid.UUID,
    connector_id: uuid.UUID,
    body: ConnectorUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update a connector's config, monitor mode, or enabled status."""
    connector = await db.get(SourceConnector, connector_id)
    if not connector or connector.source_id != source_id:
        raise NotFoundError("CONNECTOR_NOT_FOUND", "Connector not found.")

    if body.config is not None:
        connector.config = _preserve_redacted_secrets(body.config, connector.config or {})
    if body.monitor_mode is not None:
        connector.monitor_mode = SourceMonitorMode(body.monitor_mode)
    if body.sync_interval_minutes is not None:
        connector.sync_interval_minutes = body.sync_interval_minutes
    if body.sync_interval_seconds is not None:
        connector.sync_interval_seconds = body.sync_interval_seconds
    if body.enabled is not None:
        connector.enabled = body.enabled

    await db.commit()
    # `updated_at` carries a server-side onupdate, so SQLAlchemy expires it after
    # an emitted UPDATE. Refresh inside the async context or serialising it later
    # raises MissingGreenlet.
    await db.refresh(connector)
    await register_source_poller(source_id)
    return _connector_to_dict(connector)


@router.delete("/{source_id}/connectors/{connector_id}", status_code=200)
async def delete_source_connector(
    source_id: uuid.UUID,
    connector_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a connector from a source."""
    connector = await db.get(SourceConnector, connector_id)
    if not connector or connector.source_id != source_id:
        raise NotFoundError("CONNECTOR_NOT_FOUND", "Connector not found.")

    await db.delete(connector)
    await db.commit()
    await register_source_poller(source_id)
    return {"status": "deleted", "connector_id": str(connector_id), "source_id": str(source_id)}


@router.post("/{source_id}/connectors/{connector_id}/sync", status_code=200)
async def trigger_connector_sync(
    source_id: uuid.UUID,
    connector_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Manually trigger sync for a specific connector."""
    connector = await db.get(SourceConnector, connector_id)
    if not connector or connector.source_id != source_id:
        raise NotFoundError("CONNECTOR_NOT_FOUND", "Connector not found.")

    if not connector.enabled:
        return {"status": "error", "message": "Connector is disabled"}

    connector.status = "syncing"
    connector.error_message = None
    await db.commit()

    from src.shared.queue.client import enqueue_pathway_sync
    await enqueue_pathway_sync(source_id)

    return {
        "status": "triggered",
        "connector_id": str(connector_id),
        "source_id": str(source_id),
        "connector_type": connector.connector_type,
    }


# ── Pipeline linking ──────────────────────────────────────────────────────


@router.post("/{source_id}/pipeline/{pipeline_id}", status_code=200)
async def link_source_to_pipeline(
    source_id: uuid.UUID,
    pipeline_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    body: LinkPipelineRequest | None = None,
):
    """Link a source to a pipeline with optional per-link monitoring config."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")
    pipeline = await db.get(Pipeline, pipeline_id)
    if not pipeline:
        raise NotFoundError("PIPELINE_NOT_FOUND", "Pipeline not found.")

    existing = await db.execute(
        select(PipelineSource).where(
            PipelineSource.source_id == source_id,
            PipelineSource.pipeline_id == pipeline_id,
        )
    )
    if existing.scalar_one_or_none():
        raise ConflictError("LINK_EXISTS", "This source is already linked to this pipeline.")

    link = PipelineSource(
        source_id=source_id,
        pipeline_id=pipeline_id,
        monitor_mode=SourceMonitorMode(body.monitor_mode) if body and body.monitor_mode else None,
        sync_interval_minutes=body.sync_interval_minutes if body else None,
    )
    db.add(link)
    await db.commit()

    try:
        from src.ingestion_service.core.pathway_sync import start_minio_monitor
        start_minio_monitor(source_id)
    except Exception as exc:
        logger.warning("failed_starting_minio_monitor source=%s err=%s", source_id, exc)

    try:
        from src.shared.queue.client import enqueue_sync_run
        await enqueue_sync_run(pipeline_id)
    except Exception as exc:
        logger.warning("failed_enqueue_sync_run pipeline=%s err=%s", pipeline_id, exc)

    return {"status": "linked", "source_id": str(source_id), "pipeline_id": str(pipeline_id)}


@router.delete("/{source_id}/pipeline/{pipeline_id}", status_code=200)
async def unlink_source_from_pipeline(
    source_id: uuid.UUID,
    pipeline_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a source-pipeline link."""
    existing = await db.execute(
        select(PipelineSource).where(
            PipelineSource.source_id == source_id,
            PipelineSource.pipeline_id == pipeline_id,
        )
    )
    link = existing.scalar_one_or_none()
    if not link:
        raise NotFoundError("LINK_NOT_FOUND", "This source is not linked to this pipeline.")
    await db.delete(link)
    await db.commit()

    try:
        from src.shared.queue.client import enqueue_sync_run
        await enqueue_sync_run(pipeline_id)
    except Exception as exc:
        logger.warning("failed_enqueue_sync_run pipeline=%s err=%s", pipeline_id, exc)

    return {"status": "unlinked", "source_id": str(source_id), "pipeline_id": str(pipeline_id)}


# ── Source files ──────────────────────────────────────────────────────────


@router.get("/{source_id}/files", status_code=200)
async def list_source_files(
    source_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    prefix: str = Query(default=""),
):
    """List files in the source (MinIO bucket or Local File System)."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    is_local = _is_local_source(source)
    if is_local:
        folder_name = (source.config or {}).get("folder_name") or source.minio_bucket.replace("local-", "")
        local_dir = storage_root() / "local_sources" / folder_name
        local_dir.mkdir(parents=True, exist_ok=True)
        file_entries = []
        for p in local_dir.rglob("*"):
            if p.is_file():
                rel_key = str(p.relative_to(local_dir)).replace("\\", "/")
                if prefix and not rel_key.startswith(prefix):
                    continue
                stat = p.stat()
                file_entries.append({
                    "key": rel_key,
                    "size": stat.st_size,
                    "last_modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                })
        return {
            "source_id": str(source_id),
            "bucket": source.minio_bucket,
            "files": file_entries,
        }

    from src.shared.storage import list_objects as s3_list

    try:
        files = await asyncio.wait_for(s3_list(source.minio_bucket, prefix=prefix), timeout=5.0)
    except Exception as exc:
        logger.warning("Failed listing MinIO files for bucket %s: %s", source.minio_bucket, type(exc).__name__)
        files = []

    return {
        "source_id": str(source_id),
        "bucket": source.minio_bucket,
        "files": [
            {
                "key": f.key,
                "size": f.size,
                "last_modified": f.last_modified,
            }
            for f in files
        ],
    }

async def _update_source_metrics(db: AsyncSession, source: Source) -> None:
    """Recalculate total_files and total_size_bytes for a source and update DB."""
    try:
        total_files = 0
        total_size = 0
        is_local = _is_local_source(source)
        if is_local:
            folder_name = (source.config or {}).get("folder_name") or source.minio_bucket.replace("local-", "")
            local_dir = storage_root() / "local_sources" / folder_name
            if local_dir.exists() and local_dir.is_dir():
                for p in local_dir.rglob("*"):
                    if p.is_file():
                        total_files += 1
                        total_size += p.stat().st_size
        elif source.minio_bucket:
            from src.shared.storage import list_objects as s3_list
            try:
                objects = await s3_list(source.minio_bucket)
                total_files = len(objects)
                total_size = sum(obj.size for obj in objects)
            except Exception as exc:
                logger.warning("Failed listing MinIO bucket %s for metrics: %s", source.minio_bucket, exc)

        source.total_files = total_files
        source.total_size_bytes = total_size
        await db.commit()
    except Exception as exc:
        logger.error("Failed updating metrics for source %s: %s", source.id, exc)

@router.post("/{source_id}/files", status_code=201)
async def upload_source_file(
    source_id: uuid.UUID,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Upload file(s) into the source (MinIO bucket or Local File System folder)."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    form = await request.form()
    raw_uploads = form.getlist("file") + form.getlist("files")
    if not raw_uploads:
        single = form.get("file") or form.get("files")
        if single:
            raw_uploads = [single]

    if not raw_uploads:
        raise ValidationError("FILE_REQUIRED", "Multipart field 'file' or 'files' is required.")

    is_local = _is_local_source(source)
    if is_local:
        folder_name = (source.config or {}).get("folder_name") or source.minio_bucket.replace("local-", "")
        local_dir = storage_root() / "local_sources" / folder_name
        local_dir.mkdir(parents=True, exist_ok=True)

        saved_files = []
        for item in raw_uploads:
            if not hasattr(item, "filename") or not item.filename:
                continue
            data = await item.read()
            clean_name = sanitize_file_name(item.filename)
            file_path = local_dir / clean_name
            file_path.write_bytes(data)
            saved_files.append({"key": clean_name, "size": len(data)})

        logger.info("local_source_file_uploaded source=%s folder=%s count=%d", source.id, folder_name, len(saved_files))
        await _update_source_metrics(db, source)
        _trigger_sync_in_background(source)
        return {
            "status": "uploaded",
            "source_id": str(source_id),
            "bucket": source.minio_bucket,
            "key": saved_files[0]["key"] if saved_files else "",
            "size": saved_files[0]["size"] if saved_files else 0,
            "files": saved_files,
        }
    # MinIO upload path
    from src.shared.storage import ensure_bucket, put_object

    await ensure_bucket(source.minio_bucket)
    saved_files = []
    for upload in raw_uploads:
        if not hasattr(upload, "filename") or not upload.filename:
            continue
        data = await upload.read()
        if not data:
            continue
        key = sanitize_file_name(getattr(upload, "filename", "file"))
        await put_object(source.minio_bucket, key, data)
        saved_files.append({"key": key, "size": len(data)})

    if not saved_files:
        raise ValidationError("EMPTY_FILE", "No valid non-empty files were uploaded.")

    logger.info("source_files_uploaded source=%s bucket=%s count=%d", source.id, source.minio_bucket, len(saved_files))
    await _update_source_metrics(db, source)
    _trigger_sync_in_background(source)
    return {
        "status": "uploaded",
        "source_id": str(source_id),
        "bucket": source.minio_bucket,
        "key": saved_files[0]["key"],
        "size": saved_files[0]["size"],
        "files": saved_files,
    }

@router.delete("/{source_id}/files", status_code=200)
async def delete_source_file(
    source_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    key: str = Query(..., min_length=1),
):
    """Delete a file from the source (MinIO bucket or Local File System)."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    is_local = _is_local_source(source)
    if is_local:
        folder_name = (source.config or {}).get("folder_name") or source.minio_bucket.replace("local-", "")
        local_dir = storage_root() / "local_sources" / folder_name
        file_path = local_dir / key
        if file_path.exists() and file_path.is_file():
            file_path.unlink()
        logger.info("local_source_file_deleted source=%s folder=%s key=%s", source.id, folder_name, key)
        await _update_source_metrics(db, source)
        _trigger_sync_in_background(source)
        return {
            "status": "deleted",
            "source_id": str(source_id),
            "bucket": source.minio_bucket,
            "key": key,
        }

    from src.shared.storage import delete_object
    await delete_object(source.minio_bucket, key)
    logger.info("source_file_deleted source=%s bucket=%s key=%s", source.id, source.minio_bucket, key)
    await _update_source_metrics(db, source)
    _trigger_sync_in_background(source)
    return {
        "status": "deleted",
        "source_id": str(source_id),
        "bucket": source.minio_bucket,
        "key": key,
    }


@router.get("/{source_id}/files/content", status_code=200)
async def get_source_file_content(
    source_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    key: str = Query(..., min_length=1),
):
    """Fetch the content of a file stored in the source."""
    source = await db.get(Source, source_id)
    if not source:
        raise NotFoundError("SOURCE_NOT_FOUND", "Source not found.")

    import mimetypes
    content_type, _ = mimetypes.guess_type(key)
    if not content_type:
        content_type = "application/octet-stream"

    is_local = _is_local_source(source)
    if is_local:
        folder_name = (source.config or {}).get("folder_name") or source.minio_bucket.replace("local-", "")
        local_dir = storage_root() / "local_sources" / folder_name
        file_path = local_dir / key
        if not file_path.exists() or not file_path.is_file():
            raise NotFoundError("FILE_NOT_FOUND", f"Could not retrieve file '{key}'")
        content = file_path.read_bytes()
        return Response(content=content, media_type=content_type)

    from src.shared.storage import get_object
    try:
        data = await get_object(source.minio_bucket, key)
    except Exception as e:
        raise NotFoundError("FILE_NOT_FOUND", f"Could not retrieve file '{key}': {str(e)}")

    return Response(content=data, media_type=content_type)



# ── Sync triggers ─────────────────────────────────────────────────────────


@router.post("/{source_id}/sync", status_code=200)
async def trigger_source_sync(
    source_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Manually trigger a sync for all connectors of a source."""
    from src.ingestion_service.clients.source_sync import trigger_source_sync as do_sync
    return await do_sync(db, source_id)


# ── MinIO event webhook ──────────────────────────────────────────────────


@router.post("/{source_id}/events", status_code=200)
async def receive_source_events(
    source_id: uuid.UUID,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Webhook endpoint to receive MinIO bucket notification events.

    Called by MinIO when objects are created/removed in the source's bucket.
    For live monitoring mode, this triggers an immediate pipeline sync for affected files.
    """
    source = await db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")

    if not source.enabled:
        return {"status": "ignored", "reason": "source disabled"}

    # Check if any pipeline link has live mode
    live_pipeline_ids = []
    for ps in (source.pipelines or []):
        effective_mode = ps.monitor_mode or source.pipeline_monitor_mode
        if effective_mode == SourceMonitorMode.LIVE:
            live_pipeline_ids.append(str(ps.pipeline_id))

    if not live_pipeline_ids:
        return {"status": "ignored", "reason": "no live pipeline links"}

    # Parse MinIO event notification
    try:
        payload = await request.json()
    except Exception:
        return {"status": "error", "reason": "invalid json"}

    records = payload.get("Records", [])
    if not records:
        return {"status": "ok", "records": 0}

    affected_keys: set[str] = set()
    for record in records:
        s3 = record.get("s3", {})
        obj = s3.get("object", {})
        key = obj.get("key")
        if key:
            affected_keys.add(key)

    logger.info(
        "source_events_received source=%s bucket=%s events=%d keys=%d pipelines=%d",
        source.id, source.minio_bucket, len(records), len(affected_keys), len(live_pipeline_ids),
    )

    from src.shared.queue.client import enqueue_sync_run
    for pipeline_id in live_pipeline_ids:
        await enqueue_sync_run(uuid.UUID(pipeline_id))

    return {
        "status": "ok",
        "records": len(records),
        "affected_keys": list(affected_keys),
        "pipelines_triggered": live_pipeline_ids,
    }
