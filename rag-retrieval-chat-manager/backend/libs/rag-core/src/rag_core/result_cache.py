"""Redis cache for retrieval results with ingestion sync-version invalidation.

Only retrieval hits are cached; generation, guardrails and session memory remain per-turn.
The key includes the product id, all retrieval settings and the ingestion sync version, so a
source change increments the version and makes old entries unreachable.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from rag_shared.config import Settings
from rag_shared.types import KpStores, RetrievedChunk
from shared_contracts.storage import STORE_CONTRACT_VERSION, sync_version_key

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL_S = 86400
_CLIENTS: dict[str, Any] = {}


def _client(url: str):
    existing = _CLIENTS.get(url)
    if existing is not None:
        return existing
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.5,
        )
    except Exception as exc:  # noqa: BLE001 - cache must fail open
        logger.warning("result_cache_unavailable error=%s", exc)
        return None
    _CLIENTS[url] = client
    return client


def _eligible(stores: KpStores | None) -> bool:
    return bool(stores and stores.cache_prefix and stores.knowledge_product_id)


def cache_key(
    stores: KpStores,
    query: str,
    params: dict[str, Any],
    sync_version: str,
) -> str:
    material = json.dumps(
        {
            "product": stores.knowledge_product_id,
            "sync": sync_version,
            "store_contract": STORE_CONTRACT_VERSION,
            "query": query.strip(),
            "params": params,
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"{stores.cache_prefix}:ragcache:v1:{stores.knowledge_product_id}:{sync_version}:{digest}"


def _key_for(
    settings: Settings,
    stores: KpStores,
    query: str,
    params: dict[str, Any],
) -> str | None:
    if not _eligible(stores):
        return None
    client = _client(settings.redis_url)
    if client is None:
        return None
    try:
        raw_version = client.get(sync_version_key(str(stores.knowledge_product_id)))
        sync_version = str(raw_version or "0")
    except Exception as exc:  # noqa: BLE001
        logger.warning("result_cache_version_failed error=%s", exc)
        return None
    return cache_key(stores, query, params, sync_version)


def get_cached_retrieval(
    settings: Settings,
    stores: KpStores | None,
    *,
    query: str,
    params: dict[str, Any],
) -> list[RetrievedChunk] | None:
    if stores is None:
        return None
    key = _key_for(settings, stores, query, params)
    if key is None:
        return None
    try:
        client = _client(settings.redis_url)
        raw = client.get(key) if client is not None else None
        if raw is None:
            return None
        values = json.loads(raw)
        if not isinstance(values, list):
            return None
        return [RetrievedChunk.model_validate(value) for value in values]
    except Exception as exc:  # noqa: BLE001 - cache miss is always safe
        logger.warning("result_cache_read_failed error=%s", exc)
        return None


def set_cached_retrieval(
    settings: Settings,
    stores: KpStores | None,
    *,
    query: str,
    params: dict[str, Any],
    chunks: list[RetrievedChunk],
) -> None:
    if not chunks or stores is None:
        return
    if any(chunk.metadata.get("image_base64") or chunk.metadata.get("image") for chunk in chunks):
        return
    key = _key_for(settings, stores, query, params)
    if key is None:
        return
    try:
        client = _client(settings.redis_url)
        if client is None:
            return
        ttl = max(1, int(stores.cache_ttl_s or DEFAULT_CACHE_TTL_S))
        payload = [chunk.model_dump(mode="json") for chunk in chunks]
        client.set(key, json.dumps(payload), ex=ttl)
    except Exception as exc:  # noqa: BLE001
        logger.warning("result_cache_write_failed error=%s", exc)
