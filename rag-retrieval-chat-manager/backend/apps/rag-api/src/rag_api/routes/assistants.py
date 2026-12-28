"""Assistant endpoints.

An assistant is a pipeline on the ingestion side. This module resolves it by
slug, finds the stores of the Knowledge Product it reads, and delegates to the
existing chat handlers, so guardrails, retrieval, rerank, generation,
persistence and metrics stay in one place.

Two surfaces, both derived from the same slug:

* ``POST /api/assistants/{slug}/chat`` and ``/chat/stream`` — the native shape.
* ``POST /v1/assistants/{slug}/chat/completions`` — the OpenAI shape, so an
  OpenAI SDK client pointed at ``{base}/v1/assistants/{slug}`` works with no
  adapter code.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from rag_shared.ingestion_client import (
    IngestionContractError,
    IngestionHTTPError,
    get_ingestion_client,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from shared_contracts.pipelines import (
    MAX_RERANK_COUNT,
    MAX_RETRIEVAL_COUNT,
    retrieval_counts_error,
)
from rag_api.session_close import SessionNotFound, close_session
from rag_core.assistant import (
    STRATEGY_LABELS,
    StrategyUnavailable,
    resolve_strategy,
    session_memory_for_product,
    stores_for_product,
    strategies_for_product,
)
from rag_core.session_memory import SessionMemory, SessionMemoryUnavailable
from rag_db.repositories.prompt_repository import PromptRepository
from rag_db.services.database import get_session_factory
from rag_core.schemas import ModelSettings, StrategyConfig
from rag_shared.config import Settings
from rag_shared.tracing import TRACE_MODE_HEADER, normalize_trace_mode
from rag_shared.types import KpStrategy, SearchMode

from rag_api.routes.chat import ChatRequest, ChatResponse, chat, chat_stream

logger = logging.getLogger(__name__)

router = APIRouter(tags=["assistants"])


_STREAM_MEDIA_TYPE = "text/event-stream"


class AssistantChatRequest(BaseModel):
    """A question for one assistant pipeline."""

    query: str = Field(..., description="The user question.")
    session_id: uuid.UUID | None = Field(default=None, description="Continue an existing session.")
    guardrails_config_id: uuid.UUID | None = Field(
        default=None, description="Overrides the pipeline's guardrails config for this request."
    )
    prompt_template_id: uuid.UUID | None = Field(
        default=None, description="Overrides the pipeline's prompt template for this request."
    )
    model_settings: ModelSettings | None = Field(
        default=None, description="Overrides the pipeline's model settings for this request."
    )
    retrieval_mode: SearchMode | None = None
    retrieve_limit: int | None = Field(default=None, ge=1, le=MAX_RETRIEVAL_COUNT)
    rerank_enabled: bool | None = None
    rerank_model: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=MAX_RERANK_COUNT)


class OpenAIMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]] | None = None


class OpenAIChatRequest(BaseModel):
    """The subset of the OpenAI chat-completions body this endpoint honours."""

    model: str | None = None
    messages: list[OpenAIMessage] = Field(default_factory=list)
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None
    user: str | None = None
    # OpenAI defines no session field. This extension carries the memory key, and
    # `user` is the fallback so a client that already sends a stable id gets memory
    # without changing anything.
    session_id: str | None = None


def _session_uuid(explicit: str | None, fallback: str | None) -> uuid.UUID | None:
    """Resolve the session key from an OpenAI body.

    An explicit `session_id` that is not a UUID is rejected, because the caller
    asked for memory and would otherwise silently get none. A `user` that is not a
    UUID is ignored: it is an abuse-tracking field, and failing on it would break
    clients that never intended it as a session.
    """
    if explicit:
        try:
            return uuid.UUID(explicit)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_SESSION_ID",
                    "message": f"session_id must be a UUID, got '{explicit[:64]}'.",
                },
            ) from exc
    if fallback:
        try:
            return uuid.UUID(fallback)
        except ValueError:
            logger.debug("openai_user_is_not_a_session_id user=%s", fallback[:64])
    return None



def _last_user_message(messages: list[OpenAIMessage]) -> str:
    for message in reversed(messages):
        if message.role != "user":
            continue
        content = message.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            # OpenAI allows a list of parts; only the text parts carry a question.
            text = " ".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ).strip()
            if text:
                return text
    return ""


async def _resolve_assistant(request: Request, slug: str) -> dict[str, Any]:
    """Fetch the pipeline by slug and resolve the stores its strategy reads."""
    settings: Settings = request.app.state.settings
    try:
        pipeline = await get_ingestion_client(settings).get_pipeline_by_slug_async(slug)
    except httpx.RequestError as exc:
        logger.error("assistant resolve failed slug=%s error=%s", slug, exc)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "INGESTION_SERVICE_UNAVAILABLE",
                "message": f"Cannot reach the ingestion service: {exc}",
            },
        )
    except IngestionContractError as exc:
        logger.error("assistant contract failed slug=%s error=%s", slug, exc)
        raise HTTPException(
            status_code=502,
            detail={
                "code": "INGESTION_SERVICE_ERROR",
                "message": f"Ingestion service returned an invalid pipeline payload: {exc}",
            },
        ) from exc
    except IngestionHTTPError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": "ASSISTANT_NOT_FOUND",
                    "message": f"No assistant has the slug '{slug}'.",
                },
            ) from exc
        raise HTTPException(
            status_code=exc.status_code if 400 <= exc.status_code < 600 else 502,
            detail={"code": "INGESTION_SERVICE_ERROR", "message": exc.text[:500]},
        ) from exc
    if not pipeline.get("is_assistant"):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "NOT_AN_ASSISTANT",
                "message": (
                    f"Pipeline '{slug}' is an ingestion pipeline. An assistant reads a "
                    "Knowledge Product, so its strategy must be one of "
                    f"{', '.join(STRATEGY_LABELS)}."
                ),
            },
        )

    product = pipeline.get("knowledge_product") or {}
    destinations = product.get("destinations") or []
    stores = stores_for_product(destinations, product.get("id"))
    try:
        resolve_strategy(pipeline["rag_strategy"], stores)
    except StrategyUnavailable as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "RAG_STRATEGY_UNAVAILABLE",
                "message": str(exc),
                "missing_destinations": exc.missing,
            },
        )

    pipeline["_stores"] = stores
    pipeline["_strategies"] = strategies_for_product(destinations, product.get("modality_mode"))
    pipeline["_session_memory"] = session_memory_for_product(destinations)
    return pipeline


def _resolved_prompt_for(
    settings: Settings, pipeline: dict[str, Any], override_id: Any = None
):
    """The system message and its library version for this turn.

    A request-level template wins, so the Chat page can try a different one
    without editing the pipeline, the same way it can try a guardrails config.
    """
    template_id = override_id or pipeline.get("prompt_template_id")
    if not template_id:
        return None
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        resolved = PromptRepository(db).resolve(uuid.UUID(str(template_id)))
    if not resolved:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "PROMPT_TEMPLATE_NOT_FOUND",
                "message": f"Prompt template {template_id} no longer exists.",
            },
        )
    product_id = str((pipeline.get("knowledge_product") or {}).get("id") or "")
    if (
        resolved.knowledge_product_id
        and product_id
        and resolved.knowledge_product_id != product_id
    ):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "PROMPT_TEMPLATE_KP_MISMATCH",
                "message": "This prompt template belongs to a different Knowledge Product.",
            },
        )
    return resolved


def _resolved_setting(
    pipeline: dict[str, Any], request_value: Any, saved_key: str, fallback: Any
) -> Any:
    """The request's value, else the pipeline's, else the deployment's.

    The pipeline stores its retrieval settings as real columns, so a request that
    names none takes them. A record the ingestion side wrote before those columns
    existed carries no key, and the deployment's value then applies.
    """
    if request_value is not None:
        return request_value
    saved = pipeline.get(saved_key)
    return saved if saved is not None else fallback


async def _build_chat_request(
    request: Request, slug: str, body: AssistantChatRequest
) -> ChatRequest:
    """Turn an assistant request into the flat request the chat handler takes."""
    settings: Settings = request.app.state.settings
    pipeline = await _resolve_assistant(request, slug)
    stores = pipeline["_stores"]
    product = pipeline.get("knowledge_product") or {}

    # The trace reports the mode the pipeline actually reads. A knowledge-product turn fuses
    # both stores on `hybrid` and never reads the request's `retrieval_mode`, so a literal
    # default of dense labelled a hybrid turn as dense.
    strategy = pipeline["rag_strategy"]
    if strategy == KpStrategy.LEXICAL:
        mode_from_strategy = SearchMode.SPARSE
    elif strategy in (
        KpStrategy.HYBRID,
        KpStrategy.SELF_RAG,
        KpStrategy.CORRECTIVE,
        KpStrategy.ADAPTIVE,
    ):
        if stores.qdrant_collection and stores.opensearch_index:
            mode_from_strategy = SearchMode.HYBRID
        elif stores.opensearch_index:
            mode_from_strategy = SearchMode.SPARSE
        else:
            mode_from_strategy = SearchMode.DENSE
    else:
        mode_from_strategy = SearchMode.DENSE
    # The dense store is the only vector search the fanout collections support.
    retrieval_mode = body.retrieval_mode or mode_from_strategy
    if stores.qdrant_collection is None and retrieval_mode is SearchMode.HYBRID:
        retrieval_mode = SearchMode.SPARSE if stores.opensearch_index else SearchMode.DENSE

    # The pipeline owns the retrieval settings. A request that names one overrides it
    # for that turn, and the deployment's value is the last fallback, for a record the
    # ingestion side wrote before those columns existed.
    # A page-image product embeds the question with the multimodal model that made
    # its page vectors, not with the text model.
    image_vision = pipeline["rag_strategy"] == KpStrategy.IMAGE_VISION
    product_embedding_model = (
        (product.get("image_embedding_model") or product.get("text_embedding_model"))
        if image_vision
        else product.get("text_embedding_model")
    ) or settings.embedding_model
    prompt = _resolved_prompt_for(settings, pipeline, body.prompt_template_id)
    retrieve_limit = _resolved_setting(
        pipeline, body.retrieve_limit, "retrieve_limit", settings.retrieve_limit
    )
    rerank_enabled = _resolved_setting(
        pipeline, body.rerank_enabled, "rerank_enabled", settings.reranker_enabled
    )
    rerank_top_k = _resolved_setting(
        pipeline, body.top_k, "rerank_top_k", settings.rerank_top_k
    )
    counts_error = retrieval_counts_error(retrieve_limit, rerank_enabled, rerank_top_k)
    if counts_error:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_RETRIEVAL_COUNTS",
                "message": counts_error,
                "retrieval_count": retrieve_limit,
                "rerank_count": rerank_top_k,
            },
        )
    built = ChatRequest(
        query=body.query,
        session_id=body.session_id,
        retrieval_mode=retrieval_mode,
        retrieve_limit=retrieve_limit,
        rerank_enabled=rerank_enabled,
        rerank_model=_resolved_setting(
            pipeline, body.rerank_model, "rerank_model", settings.reranker_model
        ),
        top_k=rerank_top_k,
        generation_model=pipeline.get("chat_model") or settings.chat_model,
        collection=stores.qdrant_collection,
        embedding_model=product_embedding_model,
        # The page-image strategy answers from the images, so the model this
        # pipeline selected is the vision model. Without it the deployment's
        # vision model applies.
        vision_model=((pipeline.get("chat_model") or None) if image_vision else None),
        system_prompt=prompt.content if prompt else None,
        prompt_template_id=prompt.template_id if prompt else None,
        # Absent when this pipeline has no saved settings, which leaves the
        # service defaults in charge.
        model_settings=body.model_settings or _pipeline_model_settings(pipeline),
        strategy_config=_pipeline_strategy_config(pipeline),
        strategy=pipeline["rag_strategy"],
        stores=stores,
        # Absent when the product has no enabled Redis destination, which is what
        # makes the turn stateless.
        session_memory_prefix=(pipeline.get("_session_memory") or (None, None))[0],
        session_memory_ttl_s=(pipeline.get("_session_memory") or (None, None))[1],
        # A request-level guardrails config wins, so the Chat page can try a
        # different one without editing the pipeline.
        guardrails_config_id=body.guardrails_config_id or _as_uuid(pipeline.get("guardrails_config_id")),
        # Taken from the pipeline that was just resolved, not from the request, so the trace
        # context always describes the pipeline that actually ran.
        pipeline_id=str(pipeline["id"]) if pipeline.get("id") else None,
    )
    built._pipeline_context = pipeline
    return built


def _as_uuid(value: Any) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _pipeline_strategy_config(pipeline: dict[str, Any]) -> StrategyConfig | None:
    raw = pipeline.get("strategy_config")
    if not raw:
        return None
    try:
        return StrategyConfig(**raw)
    except Exception:  # noqa: BLE001 - bad saved data must not break a chat turn
        logger.warning(
            "ignoring malformed strategy_config slug=%s", pipeline.get("slug")
        )
        return None


def _pipeline_model_settings(pipeline: dict[str, Any]) -> ModelSettings | None:
    """The pipeline's saved sampling settings, or None when it has none.

    The ingestion manager stores these as JSON, so a malformed value is dropped
    rather than failing the turn. Returning None leaves the service defaults in
    charge, which is how an unconfigured pipeline behaved before this existed.
    """
    raw = pipeline.get("model_settings")
    if not raw:
        return None
    try:
        return ModelSettings(**raw)
    except Exception:  # noqa: BLE001 - bad saved data must not break a chat turn
        logger.warning(
            "ignoring malformed model_settings slug=%s", pipeline.get("slug")
        )
        return None


@router.get("/api/assistants/{slug}")
async def get_assistant(slug: str, request: Request) -> dict[str, Any]:
    """The resolved configuration, for an integrator to read. No secrets."""
    settings: Settings = request.app.state.settings
    pipeline = await _resolve_assistant(request, slug)
    stores = pipeline["_stores"]
    product = pipeline.get("knowledge_product") or {}
    memory = pipeline.get("_session_memory")
    return {
        "slug": pipeline["slug"],
        "name": pipeline["name"],
        "description": pipeline["description"],
        "chat_model": pipeline.get("chat_model") or settings.chat_model,
        "strategy": pipeline["rag_strategy"],
        "strategy_config": _pipeline_strategy_config(pipeline),
        # The settings a turn takes when the request names none, which is the path an
        # integrator uses. A request may override any of them per turn.
        "retrieval": {
            "retrieve_limit": _resolved_setting(
                pipeline, None, "retrieve_limit", settings.retrieve_limit
            ),
            "rerank_enabled": _resolved_setting(
                pipeline, None, "rerank_enabled", settings.reranker_enabled
            ),
            "rerank_top_k": _resolved_setting(
                pipeline, None, "rerank_top_k", settings.rerank_top_k
            ),
            "rerank_model": _resolved_setting(
                pipeline, None, "rerank_model", settings.reranker_model
            ),
        },
        "strategies_available": [
            {"id": s, "label": STRATEGY_LABELS[s][0], "description": STRATEGY_LABELS[s][1]}
            for s in pipeline["_strategies"]
        ],
        "knowledge_product": {
            "id": product.get("id"),
            "name": product.get("name"),
            "status": product.get("status"),
            "chunk_strategy": product.get("chunk_strategy"),
            "text_embedding_model": product.get("text_embedding_model"),
        },
        "stores": stores.model_dump(),
        "prompt_template_id": pipeline.get("prompt_template_id"),
        "guardrails_config_id": pipeline.get("guardrails_config_id"),
        "session_memory": {
            "enabled": memory is not None,
            "ttl_seconds": memory[1] if memory else None,
            "reason": None
            if memory
            else "The Knowledge Product has no enabled Redis destination.",
        },
        "endpoints": {
            "chat": f"/api/assistants/{slug}/chat",
            "chat_stream": f"/api/assistants/{slug}/chat/stream",
            "openai_base_url": f"/v1/assistants/{slug}",
            "session_get": f"/api/assistants/{slug}/sessions/{{session_id}}",
            "session_end": f"/api/assistants/{slug}/sessions/{{session_id}}",
        },
    }


@router.post("/api/assistants/{slug}/chat", response_model=ChatResponse)
async def assistant_chat(
    slug: str, body: AssistantChatRequest, request: Request
) -> ChatResponse:
    built = await _build_chat_request(request, slug, body)
    # The chat handler is synchronous: retrieval and generation take seconds, so
    # keep them off the event loop.
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, chat, request, built)


@router.post("/api/assistants/{slug}/chat/stream")
async def assistant_chat_stream(slug: str, body: AssistantChatRequest, request: Request):
    built = await _build_chat_request(request, slug, body)
    return await chat_stream(request, built)


def _memory_for(pipeline: dict[str, Any], settings: Settings) -> SessionMemory:
    """The session memory of this assistant, or 422 when the product has no Redis."""
    memory = pipeline.get("_session_memory")
    if not memory:
        product = (pipeline.get("knowledge_product") or {}).get("name")
        raise HTTPException(
            status_code=422,
            detail={
                "code": "SESSION_MEMORY_UNAVAILABLE",
                "message": (
                    f"Assistant '{pipeline['slug']}' has no session memory because "
                    f"'{product or 'its Knowledge Product'}' has no enabled Redis destination. "
                    "Enable it in the Ingestion Manager."
                ),
            },
        )
    return SessionMemory(settings, prefix=memory[0], ttl_s=memory[1])


@router.get("/api/assistants/{slug}/sessions/{session_id}")
async def get_assistant_session(
    slug: str, session_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    """What this assistant remembers for one session.

    Read-only, and safe to call on a session that does not exist: `exists` is then
    false and `turns` is 0.
    """
    settings: Settings = request.app.state.settings
    pipeline = await _resolve_assistant(request, slug)
    return _memory_for(pipeline, settings).inspect(str(session_id))


@router.delete("/api/assistants/{slug}/sessions/{session_id}", status_code=204)
async def end_assistant_session(
    slug: str, session_id: uuid.UUID, request: Request
) -> Response:
    """End the session and drop everything it remembered.

    This is the only way to clear memory, and it is idempotent: ending a session
    that already expired, or ending one twice, still answers 204. A caller may
    therefore retry a failed end without checking first.
    """
    settings: Settings = request.app.state.settings
    pipeline = await _resolve_assistant(request, slug)
    memory = _memory_for(pipeline, settings)
    try:
        memory.clear(str(session_id))
    except SessionMemoryUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "SESSION_MEMORY_UNAVAILABLE",
                "message": f"Redis refused the request: {exc}",
            },
        ) from exc
    return Response(status_code=204)


@router.post("/api/assistants/{slug}/sessions/{session_id}/close")
async def close_assistant_session(
    slug: str, session_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    """End a session from the pipeline endpoint, which is the production path.

    The pipeline comes from the slug, so a caller names one thing and the export always
    describes the pipeline that actually served the conversation. The trace mode comes from the
    usual header, and a caller that sends none is production.

    The work lives in `session_close.close_session`: write the conversation out as one trace,
    then drop what it remembered. It runs in a worker thread, because it does blocking
    database, Redis and HTTP work and this handler is async.
    """
    settings: Settings = request.app.state.settings
    pipeline = await _resolve_assistant(request, slug)
    try:
        return await asyncio.to_thread(
            close_session,
            settings,
            session_id,
            pipeline_id=str(pipeline["id"]) if pipeline.get("id") else None,
            trace_mode=normalize_trace_mode(request.headers.get(TRACE_MODE_HEADER)),
            pipeline=pipeline,
        )
    except SessionNotFound:
        raise HTTPException(status_code=404, detail="Session not found")


def _openai_chunk(slug: str, chunk_id: str, created: int, *, content: str | None = None, finish: str | None = None) -> str:
    payload: dict[str, Any] = {
        "id": chunk_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": slug,
        "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
    }
    if content is not None:
        payload["choices"][0]["delta"] = {"content": content}
    return f"data: {json.dumps(payload)}\n\n"


def _openai_stream(slug: str, inner: StreamingResponse):
    """Translate the native SSE frames into OpenAI chat-completion chunks."""

    async def generate():
        chunk_id = f"chatcmpl-{uuid.uuid4()}"
        created = int(time.time())
        answer_parts: list[str] = []
        async for frame in inner.body_iterator:
            text = frame.decode("utf-8", "replace") if isinstance(frame, bytes) else str(frame)
            for line in text.splitlines():
                if not line.startswith("data:"):
                    continue
                try:
                    payload = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                kind = payload.get("type")
                if kind == "token" and payload.get("content"):
                    answer_parts.append(payload["content"])
                    yield _openai_chunk(slug, chunk_id, created, content=payload["content"])
                elif kind in {"done", "blocked"}:
                    # A blocked turn never streamed tokens, so its answer arrives
                    # whole and is emitted as one chunk.
                    content = payload.get("content")
                    if content and not answer_parts:
                        yield _openai_chunk(slug, chunk_id, created, content=content)
                    elif kind == "done" and not answer_parts:
                        answer = (payload.get("metadata") or {}).get("answer")
                        if answer:
                            yield _openai_chunk(slug, chunk_id, created, content=answer)
                elif kind == "error":
                    yield f'data: {json.dumps({"error": {"message": payload.get("content") or "stream failed", "type": "server_error"}})}\n\n'
                    yield "data: [DONE]\n\n"
                    return
        yield _openai_chunk(slug, chunk_id, created, finish="stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type=_STREAM_MEDIA_TYPE,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/v1/assistants/{slug}/chat/completions")
async def assistant_openai_completions(slug: str, body: OpenAIChatRequest, request: Request):
    """The OpenAI chat-completions shape, so an SDK client needs no adapter."""
    query = _last_user_message(body.messages)
    if not query:
        return {
            "error": {
                "message": "No user message with text content was found.",
                "type": "invalid_request_error",
                "code": "MISSING_USER_MESSAGE",
            }
        }

    built = await _build_chat_request(
        request,
        slug,
        AssistantChatRequest(
            query=query,
            session_id=_session_uuid(body.session_id, body.user),
        ),
    )

    if body.stream:
        inner = await chat_stream(request, built)
        return _openai_stream(slug, inner)

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, chat, request, built)
    return {
        "id": f"chatcmpl-{uuid.uuid4()}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": slug,
        # Not part of the OpenAI shape. It lets a client that did not send an id
        # learn the session it just used, so the next turn can continue it.
        "session_id": str(result.session_id),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": result.answer},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }
