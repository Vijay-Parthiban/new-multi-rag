"""Pooled HTTP client and typed boundary for the ingestion service.

All retrieval-to-ingestion reads and writes use this client. Pipeline and Knowledge Product
payloads are validated against the shared contracts before callers see them; a short TTL cache
keeps per-turn metadata lookups from adding repeated network hops.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import ValidationError
from rag_shared.config import Settings
from shared_contracts.knowledge import (
    KnowledgeProductCreate,
    KnowledgeProductRead,
    KnowledgeProductUpdate,
)
from shared_contracts.pipelines import PipelineRuntimeRead

logger = logging.getLogger(__name__)


class IngestionHTTPError(RuntimeError):
    """The ingestion service answered with a non-success HTTP status."""

    def __init__(self, status_code: int, text: str) -> None:
        super().__init__(f"ingestion HTTP {status_code}: {text[:500]}")
        self.status_code = status_code
        self.text = text


class IngestionContractError(RuntimeError):
    """The ingestion service answered with a payload that violates its contract."""


class IngestionClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        timeout: float | None = None,
    ) -> None:
        self._base_url = settings.ingestion_service_url.rstrip("/")
        self._api_key = settings.api_key or ""
        self._cache_ttl = max(0.0, float(getattr(settings, "ingestion_cache_ttl_s", 5.0) or 0.0))
        self._timeout = float(timeout or getattr(settings, "ingestion_http_timeout_s", 15.0))
        self._transport = transport
        self._sync: httpx.Client | None = None
        self._async_by_loop: dict[int, httpx.AsyncClient] = {}
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self._api_key} if self._api_key else {}

    def _sync_client(self) -> httpx.Client:
        if self._sync is None or self._sync.is_closed:
            self._sync = httpx.Client(
                timeout=self._timeout,
                transport=self._transport if isinstance(self._transport, httpx.BaseTransport) else None,
            )
        return self._sync

    def _async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        key = id(loop)
        client = self._async_by_loop.get(key)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport
                if isinstance(self._transport, httpx.AsyncBaseTransport)
                else None,
            )
            self._async_by_loop[key] = client
        return client

    def _cache_get(self, key: str) -> Any | None:
        if self._cache_ttl <= 0:
            return None
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= time.monotonic():
                self._cache.pop(key, None)
                return None
            return copy.deepcopy(value)

    def _cache_set(self, key: str, value: Any) -> None:
        if self._cache_ttl <= 0:
            return
        with self._cache_lock:
            self._cache[key] = (time.monotonic() + self._cache_ttl, copy.deepcopy(value))

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def invalidate_pipeline(self, *, slug: str | None = None, pipeline_id: str | None = None) -> None:
        with self._cache_lock:
            if slug:
                self._cache.pop(f"pipeline:slug:{slug}", None)
            if pipeline_id:
                self._cache.pop(f"pipeline:id:{pipeline_id}", None)

    def invalidate_knowledge_product(self, product_id: str) -> None:
        with self._cache_lock:
            self._cache.pop(f"knowledge-product:{product_id}", None)
            # Pipeline summaries embed product destinations, so clear those too.
            for key in [k for k in self._cache if k.startswith("pipeline:")]:
                self._cache.pop(key, None)

    def _check(self, response: httpx.Response, *, allowed: tuple[int, ...] = (200,)) -> None:
        if response.status_code not in allowed:
            raise IngestionHTTPError(response.status_code, response.text)

    def _validate(self, model: type, value: Any) -> Any:
        try:
            return model.model_validate(value)
        except ValidationError as exc:
            raise IngestionContractError(str(exc)) from exc

    def sync_request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        return self._sync_client().request(
            method,
            f"{self._base_url}{path}",
            headers=self._headers(),
            json=json,
            timeout=timeout or self._timeout,
        )

    async def async_request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        return await self._async_client().request(
            method,
            f"{self._base_url}{path}",
            headers=self._headers(),
            json=json,
            timeout=timeout or self._timeout,
        )

    def _pipeline_dict(self, response: httpx.Response) -> dict[str, Any]:
        self._check(response)
        model = self._validate(PipelineRuntimeRead, response.json())
        return model.model_dump(mode="json")

    async def get_pipeline_by_slug_async(self, slug: str) -> dict[str, Any]:
        key = f"pipeline:slug:{slug}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = await self.async_request(
            "GET",
            f"/api/pipelines/by-slug/{quote(slug, safe='')}",
            timeout=10.0,
        )
        data = self._pipeline_dict(response)
        self._cache_set(key, data)
        return data

    def get_pipeline_by_slug(self, slug: str) -> dict[str, Any]:
        key = f"pipeline:slug:{slug}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = self.sync_request(
            "GET",
            f"/api/pipelines/by-slug/{quote(slug, safe='')}",
            timeout=10.0,
        )
        data = self._pipeline_dict(response)
        self._cache_set(key, data)
        return data

    async def get_pipeline_by_id(self, pipeline_id: str) -> dict[str, Any]:
        key = f"pipeline:id:{pipeline_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = await self.async_request("GET", f"/api/pipelines/{quote(str(pipeline_id), safe='')}")
        data = self._pipeline_dict(response)
        self._cache_set(key, data)
        return data

    def get_pipeline_by_id_sync(self, pipeline_id: str) -> dict[str, Any]:
        key = f"pipeline:id:{pipeline_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = self.sync_request(
            "GET", f"/api/pipelines/{quote(str(pipeline_id), safe='')}"
        )
        data = self._pipeline_dict(response)
        self._cache_set(key, data)
        return data

    async def list_pipelines_async(self) -> list[dict[str, Any]]:
        response = await self.async_request("GET", "/api/pipelines")
        self._check(response)
        values = response.json()
        if not isinstance(values, list):
            raise IngestionContractError("pipelines list is not a JSON array")
        models = [self._validate(PipelineRuntimeRead, value) for value in values]
        return [model.model_dump(mode="json") for model in models]

    def _knowledge_dict(self, response: httpx.Response) -> dict[str, Any]:
        self._check(response)
        model = self._validate(KnowledgeProductRead, response.json())
        return model.model_dump(mode="json")

    async def list_knowledge_products_async(self) -> list[dict[str, Any]]:
        response = await self.async_request("GET", "/api/knowledge-products")
        self._check(response)
        values = response.json()
        if not isinstance(values, list):
            raise IngestionContractError("knowledge-products list is not a JSON array")
        models = [self._validate(KnowledgeProductRead, value) for value in values]
        return [model.model_dump(mode="json") for model in models]

    def list_knowledge_products(self) -> list[dict[str, Any]]:
        response = self.sync_request("GET", "/api/knowledge-products")
        self._check(response)
        values = response.json()
        if not isinstance(values, list):
            raise IngestionContractError("knowledge-products list is not a JSON array")
        models = [self._validate(KnowledgeProductRead, value) for value in values]
        return [model.model_dump(mode="json") for model in models]

    async def list_knowledge_product_files_async(
        self, product_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []
        offset = 0
        while True:
            response = await self.async_request(
                "GET",
                f"/api/knowledge-products/{quote(str(product_id), safe='')}/files"
                f"?limit={limit}&offset={offset}",
            )
            self._check(response)
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
                raise IngestionContractError("knowledge-product files response has no files list")
            batch = payload["files"]
            files.extend(batch)
            offset += len(batch)
            total = payload.get("total")
            if not batch or (isinstance(total, int) and offset >= total):
                break
        return files

    async def get_knowledge_product(self, product_id: str) -> dict[str, Any]:
        key = f"knowledge-product:{product_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = await self.async_request(
            "GET", f"/api/knowledge-products/{quote(str(product_id), safe='')}"
        )
        data = self._knowledge_dict(response)
        self._cache_set(key, data)
        return data

    def get_knowledge_product_sync(self, product_id: str) -> dict[str, Any]:
        key = f"knowledge-product:{product_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        response = self.sync_request(
            "GET", f"/api/knowledge-products/{quote(str(product_id), safe='')}"
        )
        data = self._knowledge_dict(response)
        self._cache_set(key, data)
        return data

    def list_knowledge_product_files_sync(
        self, product_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []
        offset = 0
        while True:
            response = self.sync_request(
                "GET",
                f"/api/knowledge-products/{quote(str(product_id), safe='')}/files"
                f"?limit={limit}&offset={offset}",
            )
            self._check(response)
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
                raise IngestionContractError("knowledge-product files response has no files list")
            batch = payload["files"]
            files.extend(batch)
            offset += len(batch)
            total = payload.get("total")
            if not batch or (isinstance(total, int) and offset >= total):
                break
        return files

    async def create_knowledge_product(self, body: KnowledgeProductCreate) -> dict[str, Any]:
        response = await self.async_request(
            "POST",
            "/api/knowledge-products",
            json=body.model_dump(mode="json"),
        )
        self._check(response, allowed=(200, 201))
        data = self._knowledge_dict(response)
        self.clear_cache()
        return data

    async def update_knowledge_product(
        self, product_id: str, body: KnowledgeProductUpdate
    ) -> dict[str, Any]:
        response = await self.async_request(
            "PATCH",
            f"/api/knowledge-products/{quote(str(product_id), safe='')}",
            json=body.model_dump(mode="json", exclude_unset=True),
        )
        data = self._knowledge_dict(response)
        self.invalidate_knowledge_product(str(product_id))
        return data

    async def delete_knowledge_product(self, product_id: str) -> None:
        response = await self.async_request(
            "DELETE", f"/api/knowledge-products/{quote(str(product_id), safe='')}"
        )
        self._check(response, allowed=(200, 204))
        self.invalidate_knowledge_product(str(product_id))

    async def test_connection(self, product_id: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self.async_request(
            "POST",
            f"/api/knowledge-products/{quote(str(product_id), safe='')}/test-connection",
            json=body,
        )
        self._check(response)
        return response.json()


_CLIENTS: dict[tuple[str, str, float, float], IngestionClient] = {}
_CLIENTS_LOCK = threading.Lock()


def get_ingestion_client(settings: Settings) -> IngestionClient:
    key = (
        settings.ingestion_service_url.rstrip("/"),
        settings.api_key or "",
        float(getattr(settings, "ingestion_cache_ttl_s", 5.0) or 0.0),
        float(getattr(settings, "ingestion_http_timeout_s", 15.0) or 15.0),
    )
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            client = IngestionClient(settings)
            _CLIENTS[key] = client
        return client
