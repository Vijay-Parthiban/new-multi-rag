from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response

from rag_shared.config import Settings, get_settings
from rag_shared.ingestion_client import (
    IngestionContractError,
    IngestionHTTPError,
    get_ingestion_client,
)
from shared_contracts.knowledge import (
    KnowledgeProductCreate,
    KnowledgeProductRead,
    KnowledgeProductUpdate,
    TestConnectionRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/knowledge-products", tags=["knowledge-products-proxy"])


def _unavailable(exc: Exception) -> HTTPException:
    logger.error("Failed to connect to ingestion manager: %s", exc)
    return HTTPException(status_code=503, detail=f"Ingestion service unavailable: {exc}")


def _ingestion_error(exc: IngestionHTTPError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.text)


def _contract_error(exc: IngestionContractError) -> HTTPException:
    logger.error("Ingestion response violated shared contract: %s", exc)
    return HTTPException(
        status_code=502,
        detail=f"Ingestion service returned an invalid contract payload: {exc}",
    )


@router.get("", response_model=list[KnowledgeProductRead])
async def list_knowledge_products(settings: Settings = Depends(get_settings)) -> Any:
    """Proxy request to rag-ingestion-manager backend on port 8007."""
    try:
        return await get_ingestion_client(settings).list_knowledge_products_async()
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
    except IngestionContractError as exc:
        raise _contract_error(exc) from exc


@router.post("", response_model=KnowledgeProductRead, status_code=201)
async def create_knowledge_product(
    body: KnowledgeProductCreate,
    settings: Settings = Depends(get_settings),
) -> Any:
    try:
        return await get_ingestion_client(settings).create_knowledge_product(body)
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
    except IngestionContractError as exc:
        raise _contract_error(exc) from exc


@router.get("/{product_id}", response_model=KnowledgeProductRead)
async def get_knowledge_product(
    product_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> Any:
    try:
        return await get_ingestion_client(settings).get_knowledge_product(str(product_id))
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
    except IngestionContractError as exc:
        raise _contract_error(exc) from exc


@router.patch("/{product_id}", response_model=KnowledgeProductRead)
async def update_knowledge_product(
    product_id: uuid.UUID,
    body: KnowledgeProductUpdate,
    settings: Settings = Depends(get_settings),
) -> Any:
    try:
        return await get_ingestion_client(settings).update_knowledge_product(
            str(product_id), body
        )
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
    except IngestionContractError as exc:
        raise _contract_error(exc) from exc


@router.delete("/{product_id}")
async def delete_knowledge_product(
    product_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> Response:
    try:
        await get_ingestion_client(settings).delete_knowledge_product(str(product_id))
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
    return Response(status_code=204)


@router.post("/{product_id}/test-connection")
async def test_destination_connection(
    product_id: uuid.UUID,
    body: TestConnectionRequest,
    settings: Settings = Depends(get_settings),
) -> Any:
    try:
        return await get_ingestion_client(settings).test_connection(
            str(product_id), body.model_dump(mode="json")
        )
    except httpx.RequestError as exc:
        raise _unavailable(exc) from exc
    except IngestionHTTPError as exc:
        raise _ingestion_error(exc) from exc
