from __future__ import annotations

import base64
import logging
from typing import Any

from minio import Minio

from rag_shared.chunk_utils import image_data_uri, is_image_chunk
from rag_shared.config import Settings
from rag_shared.types import RerankedChunk, RetrievedChunk

logger = logging.getLogger(__name__)

ChunkLike = RetrievedChunk | RerankedChunk


def _minio_client(settings: Settings) -> Minio | None:
    raw = (settings.minio_endpoint or "").strip()
    if not raw:
        return None
    secure = bool(settings.minio_use_ssl) or raw.startswith("https://")
    host = raw.replace("https://", "").replace("http://", "").rstrip("/")
    if not host:
        return None
    return Minio(
        host,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=secure,
    )


def _read_image(client: Minio, image_ref: Any) -> bytes | None:
    if not isinstance(image_ref, dict):
        return None
    bucket, key = image_ref.get("bucket"), image_ref.get("key")
    if not isinstance(bucket, str) or not bucket or not isinstance(key, str) or not key:
        return None
    response = client.get_object(bucket, key)
    try:
        return response.read()
    finally:
        response.close()
        response.release_conn()


def hydrate_image_chunks(
    settings: Settings,
    chunks: list[ChunkLike],
) -> list[ChunkLike]:
    """Load page images into every image chunk the configured pipeline selects.

    Qdrant search excludes the inline image payload so retrieval does not transfer
    tens of megabytes. Each selected page image lives in MinIO at
    ``metadata.image_ref``; the configured retrieval/rerank count decides how many
    chunks exist here. A failed download leaves the chunk as text-only instead of
    failing the turn.
    """
    hydrated: list[ChunkLike] = []
    client: Minio | None = None
    for index, chunk in enumerate(chunks):
        if not is_image_chunk(chunk):
            hydrated.append(chunk)
            continue
        if image_data_uri(chunk):
            hydrated.append(chunk)
            continue
        image_ref = (chunk.metadata or {}).get("image_ref")
        if not image_ref:
            hydrated.append(chunk)
            continue
        if client is None:
            try:
                client = _minio_client(settings)
            except Exception as exc:  # noqa: BLE001 - image loading is optional
                logger.warning("image_store_unavailable error=%s", exc)
                client = None
            if client is None:
                hydrated.extend(chunks[index:])
                break
        try:
            raw = _read_image(client, image_ref)
        except Exception as exc:  # noqa: BLE001 - keep the text caption
            logger.warning("image_fetch_failed chunk_id=%s error=%s", chunk.id, exc)
            raw = None
        if not raw:
            hydrated.append(chunk)
            continue
        metadata = dict(chunk.metadata or {})
        metadata["image_base64"] = base64.b64encode(raw).decode("ascii")
        metadata.setdefault("mime_type", "image/png")
        hydrated.append(chunk.model_copy(update={"metadata": metadata}))
    return hydrated
