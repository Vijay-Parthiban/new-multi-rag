from __future__ import annotations

import uuid

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, PrivateAttr
from rag_api.session_close import SessionNotFound, close_session
from rag_api.trace_context import fetch_context, fetch_context_async, prompt_attributes
from rag_core import PipelineRequest
from rag_core.pipeline import GuardrailBlocked
from rag_core.schemas import SessionTurn
from rag_core.session_memory import DEFAULT_TTL_S, SessionMemory
from rag_db.models.chat import ChatPipelineTrace
from rag_db.repositories.chat_repository import ChatRepository
from rag_db.repositories.guardrails_repository import GuardrailsRepository
from rag_db.services.database import get_session_factory
from rag_shared.chunk_utils import (
    generation_evidence_chunks,
    is_image_chunk,
    passage_text_for_chunk,
    vision_image_uris,
)
from rag_shared.config import Settings, get_settings
from rag_shared.guardrails_client import check_blocked, run_guardrails_phase, template_guardrails
from rag_shared.metrics import record_chat, record_guardrail_block
from rag_shared.tracing import TRACE_MODE_HEADER, normalize_trace_mode, turn_tags
from rag_shared.types import RerankedChunk

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])


class ChatRequest(PipelineRequest):
    session_id: uuid.UUID | None = None
    guardrails_config_id: uuid.UUID | None = None
    # The prompt template this turn runs on. The assistant route resolves the pipeline's template
    # into `system_prompt`; the Chat page sends the id, and the route resolves it the same way.
    # The template is also the behaviour NeMo Guardrails enforces, whether or not a guardrails
    # config is attached.
    prompt_template_id: uuid.UUID | None = None
    # The assistant route fills these in when the pipeline's Knowledge Product has
    # the cache_redisvl destination enabled. Absent means the turn is stateless.
    session_memory_prefix: str | None = None
    session_memory_ttl_s: int | None = None
    # Names the pipeline this turn came from, so the trace can record the pipeline and its
    # Knowledge Product. The records themselves are read from the ingestion service; this
    # field only says which one, so a caller cannot label a trace with a pipeline it did
    # not use.
    pipeline_id: str | None = None

    # Populated only by the assistant router after it resolved the pipeline. Private so a
    # direct /chat caller cannot inject trace metadata.
    _pipeline_context: dict[str, Any] | None = PrivateAttr(default=None)


class CloseSessionRequest(BaseModel):
    """What the Chat page sends when it ends a conversation."""

    pipeline_id: str | None = None


def _session_memory(settings: Settings, body: ChatRequest) -> SessionMemory | None:
    """The conversation memory for this turn, or None when the product has no Redis."""
    if not body.session_memory_prefix:
        return None
    return SessionMemory(
        settings,
        prefix=body.session_memory_prefix,
        ttl_s=body.session_memory_ttl_s or DEFAULT_TTL_S,
    )


def _pipeline_snapshot(body: ChatRequest) -> dict[str, Any] | None:
    """The pipeline details the Chat page needs after the pipeline is deleted."""
    pipeline = getattr(body, "_pipeline_context", None)
    if not isinstance(pipeline, dict):
        return None
    product = pipeline.get("knowledge_product")
    product = product if isinstance(product, dict) else {}
    memory = pipeline.get("_session_memory")
    memory_enabled = bool(memory)
    memory_ttl: int | None = None
    if isinstance(memory, (tuple, list)) and len(memory) > 1:
        try:
            memory_ttl = int(memory[1])
        except (TypeError, ValueError):
            memory_ttl = None
    if not memory_enabled:
        for destination in product.get("destinations") or []:
            if not isinstance(destination, dict):
                continue
            if destination.get("enabled") and destination.get("destination_type") == "cache_redisvl":
                memory_enabled = True
                config = destination.get("config")
                if isinstance(config, dict):
                    try:
                        memory_ttl = int(config.get("ttl_seconds"))
                    except (TypeError, ValueError):
                        memory_ttl = None
                break
    return {
        "id": pipeline.get("id"),
        "name": pipeline.get("name"),
        "description": pipeline.get("description"),
        "slug": pipeline.get("slug"),
        "rag_strategy": pipeline.get("rag_strategy"),
        "chat_model": pipeline.get("chat_model"),
        "embedding_model": pipeline.get("embedding_model"),
        "sparse_embedding_model": pipeline.get("sparse_embedding_model"),
        "modality": pipeline.get("modality"),
        "retrieve_limit": pipeline.get("retrieve_limit"),
        "rerank_enabled": pipeline.get("rerank_enabled"),
        "rerank_top_k": pipeline.get("rerank_top_k"),
        "rerank_model": pipeline.get("rerank_model"),
        "knowledge_product": (
            {
                "id": product.get("id"),
                "name": product.get("name"),
                "chunk_strategy": product.get("chunk_strategy"),
                "modality_mode": product.get("modality_mode"),
            }
            if product
            else None
        ),
        "memory": {"enabled": memory_enabled, "ttl_seconds": memory_ttl},
    }


class SourceCitation(BaseModel):
    source_locator: str
    chunk_index: int
    rerank_score: float
    page: int | None = None


class ChatResponse(BaseModel):
    message_id: uuid.UUID
    session_id: uuid.UUID
    answer: str
    sources: list[SourceCitation]
    trace_id: uuid.UUID | None = None
    metrics_status: str
    # Present only when the session memory rewrote a follow-up into a standalone
    # question. It is what retrieval actually searched for.
    effective_query: str | None = None


class MetricsResponse(BaseModel):
    message_id: uuid.UUID
    status: str
    faithfulness: float | None = None
    answer_relevancy: float | None = None
    context_precision: float | None = None
    context_recall: float | None = None
    kendall_tau: float | None = None
    mrr: float | None = None
    ndcg: float | None = None
    metrics: dict | None = None
    error_message: str | None = None


class ChatStatItem(BaseModel):
    message_id: uuid.UUID
    session_id: uuid.UUID
    query: str | None = None
    answer: str
    faithfulness: float | None = None
    answer_relevancy: float | None = None
    context_precision: float | None = None
    context_recall: float | None = None
    kendall_tau: float | None = None
    mrr: float | None = None
    ndcg: float | None = None
    metrics: dict | None = None
    metrics_status: str
    computed_at: str | None = None
    latency_ms: dict | None = None
    retrieval_mode: str | None = None
    rerank_enabled: bool | None = None
    generation_model: str | None = None
    created_at: str | None = None
    # "test" for a turn from the Chat page, "prod" for the callable endpoint. Read from the
    # turn's trace row, so a row written before migration 004 reads back as null.
    trace_mode: str | None = None
    # The OTEL trace id of the turn, so the UI can deep-link straight to it in Langfuse or
    # Phoenix instead of dropping the reader on a list page.
    otel_trace_id: str | None = None


class ChatStatsResponse(BaseModel):
    limit: int
    count: int
    items: list[ChatStatItem]


class ChatSessionItem(BaseModel):
    session_id: uuid.UUID
    pipeline_id: str | None = None
    pipeline: dict[str, Any] | None = None
    created_at: str | None = None
    last_message_at: str | None = None
    preview: str | None = None
    message_count: int = 0


class ChatSessionsResponse(BaseModel):
    limit: int
    count: int
    items: list[ChatSessionItem]


def _infer_strategy(latency: dict[str, Any]) -> str | None:
    if "adaptive_route" in latency:
        return "adaptive"
    if any(str(key).startswith("structured_") for key in latency):
        return "structured"
    if "generate_vision" in latency:
        return "image_vision"
    if "grade" in latency and "grounding" in latency:
        return "self_rag"
    if "grade" in latency:
        return "corrective"
    return None


class MessageTraceInfo(BaseModel):
    retrieval_mode: str | None = None
    inferred_strategy: str | None = None
    rerank_enabled: bool | None = None
    rerank_model: str | None = None
    retrieve_limit: int | None = None
    prompt_template_id: str | None = None
    prompt_version_no: int | None = None
    generation_model: str | None = None
    route: str | None = None  # "normal" or "blocked"


class ChatMessageItem(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    created_at: str | None = None
    trace: MessageTraceInfo | None = None
    sources: list[SourceCitation] = []
    metrics_status: str | None = None
    blocked: bool = False
    blocked_by_guard: str | None = None
    blocked_on: str | None = None


GUARD_BLOCK_COPY = {
    "ban_list": {
        "title": "Banned keyword",
        "input": "This message was blocked because it contains a banned word or phrase.",
        "output": "The generated answer was blocked because it contains a banned word or phrase.",
    },
    "detect_pii": {
        "title": "Personal information",
        "input": "This message was blocked because it appears to contain personal identifiable information.",
        "output": "The generated answer was blocked because it appears to contain personal identifiable information.",
    },
    "toxic_language": {
        "title": "Toxic language",
        "input": "This message was blocked because it contains toxic or harmful language.",
        "output": "The generated answer was blocked because it contains toxic or harmful language.",
    },
    # The rails the engine runs. A rail can block in the phase it is configured for; the
    # wording covers both directions so a turn always gets a full sentence.
    "self_check_input": {
        "title": "Input check failed",
        "input": "This message was blocked because it failed the guardrail input check.",
        "output": "The generated answer was blocked because the message that asked for it failed the guardrail input check.",
    },
    "template_scope": {
        "title": "Outside the assistant's scope",
        "input": "This message was blocked because it is outside the scope this pipeline declares.",
        "output": "The generated answer was blocked because it went outside the scope this pipeline declares.",
    },
    "jailbreak_heuristics": {
        "title": "Jailbreak attempt",
        "input": "This message was blocked because it looks like an attempt to override the assistant's instructions.",
        "output": "The generated answer was blocked because the question looked like an attempt to override the assistant's instructions.",
    },
    "pii_retrieval": {
        "title": "Personal information in the sources",
        "input": "This message was blocked because the sources retrieved for it contain personal information.",
        "output": "The generated answer was blocked because the sources retrieved for it contain personal information.",
        "retrieval": "The sources retrieved for this question contain personal information, so no answer was generated.",
    },
    "self_check_output": {
        "title": "Output check failed",
        "input": "This message was blocked because it failed the guardrail output check.",
        "output": "The generated answer was blocked because it failed the guardrail output check.",
    },
    "self_check_facts": {
        "title": "Answer not supported by the sources",
        "input": "This message was blocked because the answer is not supported by the retrieved sources.",
        "output": "The generated answer was blocked because the retrieved sources do not support it.",
    },
}


def _blocked_answer(guard: str | None, phase: str) -> str:
    info = GUARD_BLOCK_COPY.get(guard or "", {})
    return info.get(phase) or f"{phase.capitalize()} blocked by guardrail: {guard or 'unknown'}."


def _blocked_latency(guard: str | None, phase: str) -> dict:
    return {
        "route": "blocked",
        "blocked": True,
        "blocked_by_guard": guard,
        "blocked_on": phase,
    }


def _blocked_payload(
    *,
    content: str,
    guard: str | None,
    phase: str,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
) -> dict:
    info = GUARD_BLOCK_COPY.get(guard or "", {})
    return {
        "type": "blocked",
        "content": content,
        "blocked_by_guard": guard,
        "blocked_on": phase,
        "blocked_title": info.get("title", guard or "Guardrail"),
        "session_id": str(session_id),
        "message_id": str(message_id),
        "route": "blocked",
        "metrics_status": "skipped",
    }


class ChatSessionMessagesResponse(BaseModel):
    session_id: uuid.UUID
    count: int
    items: list[ChatMessageItem]


class DeleteMessageResponse(BaseModel):
    session_id: uuid.UUID
    deleted_message_ids: list[uuid.UUID]


def _source_page(metadata: Any) -> int | None:
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("page_index")
    if value is not None:
        try:
            return int(value) + 1
        except (TypeError, ValueError):
            pass
    value = metadata.get("page")
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            pass
    return None


def _sources_from_trace(trace: ChatPipelineTrace | None) -> list[SourceCitation]:
    if trace is None or not trace.reranked_chunks:
        return []
    return [
        SourceCitation(
            source_locator=chunk["source_locator"],
            chunk_index=chunk["chunk_index"],
            rerank_score=chunk["rerank_score"],
            page=_source_page(chunk.get("metadata")),
        )
        for chunk in trace.reranked_chunks
    ]


def _staged_metrics(raw: dict | None) -> dict | None:
    if not raw:
        return None
    if "retrieval" in raw or "reranker" in raw or "generation" in raw:
        return raw
    return None


def _reranker_metric(raw: dict | None, key: str) -> float | None:
    staged = _staged_metrics(raw)
    if not staged:
        return None
    value = (staged.get("reranker") or {}).get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _build_metrics_response(message_id: uuid.UUID, metrics) -> MetricsResponse:
    raw = metrics.raw_ragas if isinstance(metrics.raw_ragas, dict) else None
    staged = _staged_metrics(raw)
    return MetricsResponse(
        message_id=message_id,
        status=metrics.status,
        faithfulness=metrics.faithfulness,
        answer_relevancy=metrics.answer_relevancy,
        context_precision=metrics.context_precision,
        context_recall=metrics.context_recall,
        kendall_tau=_reranker_metric(raw, "kendall_tau"),
        mrr=_reranker_metric(raw, "mrr"),
        ndcg=_reranker_metric(raw, "ndcg"),
        metrics=staged,
        error_message=metrics.error_message,
    )


def _persist_chat_turn(
    *,
    settings: Settings,
    queue,
    session_id: uuid.UUID | None,
    source_type: str | None,
    source_id: str | None,
    pipeline_id: str | None = None,
    pipeline_snapshot: dict[str, Any] | None = None,
    query: str,
    answer: str,
    retrieval_mode: str,
    retrieve_limit: int,
    rerank_enabled: bool,
    rerank_model: str | None,
    generation_model: str,
    retrieved_chunks: list | None = None,
    reranked_chunks: list | None = None,
    latency_ms: dict | None = None,
    trace_mode: str = "prod",
    prompt_template_id: uuid.UUID | None = None,
    prompt_version_no: int | None = None,
    prompt_commit_sha: str | None = None,
    save_trace: bool = True,
    enqueue_metrics: bool = True,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, str]:
    """
    Persist user+assistant messages and optional pipeline trace/metrics job.
    Returns (session_id, assistant_message_id, trace_id|None, metrics_status).
    """
    from rag_shared.tracing import current_span_ids

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        existing = repo.get_session(session_id) if session_id else None
        if existing is not None:
            sid = existing.id
            if pipeline_id:
                repo.set_session_pipeline(sid, pipeline_id, pipeline_snapshot)
        else:
            # Keep the caller's id when the row does not exist yet. The session
            # memory is keyed on it, so minting a second id here would split one
            # conversation across two keys.
            metadata: dict[str, Any] = {}
            if pipeline_id:
                metadata["pipeline_id"] = pipeline_id
            if pipeline_snapshot:
                metadata["pipeline"] = pipeline_snapshot
            session = repo.create_session(
                session_id=session_id,
                source_type=source_type,
                source_id=source_id,
                metadata=metadata or None,
            )
            sid = session.id

        repo.add_message(sid, "user", query)
        assistant_msg = repo.add_message(sid, "assistant", answer)

        trace_id: uuid.UUID | None = None
        metrics_status = "skipped"
        if save_trace:
            # Read the ids of the span this call is running inside. The metrics worker parents
            # its own span under them later, so one question stays one trace.
            span_ids = current_span_ids()
            trace_db = repo.save_pipeline_trace(
                assistant_msg.id,
                query=query,
                retrieval_mode=retrieval_mode,
                retrieve_limit=retrieve_limit,
                rerank_enabled=rerank_enabled,
                rerank_model=rerank_model,
                generation_model=generation_model,
                retrieved_chunks=retrieved_chunks or [],
                reranked_chunks=reranked_chunks or [],
                latency_ms=latency_ms or {},
                trace_mode=trace_mode,
                otel_trace_id=span_ids[0] if span_ids else None,
                otel_span_id=span_ids[1] if span_ids else None,
                prompt_template_id=prompt_template_id,
                prompt_version_no=prompt_version_no,
                prompt_commit_sha=prompt_commit_sha,
            )
            trace_id = trace_db.id
            if enqueue_metrics and settings.ragas_enabled and settings.chat_metrics_async:
                repo.create_pending_metrics(assistant_msg.id)
                queue.enqueue(
                    "eval_worker.tasks.compute_chat_metrics",
                    str(assistant_msg.id),
                )
                metrics_status = "pending"

        db.commit()
        return sid, assistant_msg.id, trace_id, metrics_status


def _governed(body: ChatRequest) -> bool:
    """Is this turn checked by the guardrails service?

    A pipeline with a prompt template is always checked: the template is the behaviour NeMo
    enforces, so it governs the turn even when the pipeline carries no guardrails config, or a
    config that holds no rail.
    """
    return bool(
        body.guardrails_config_id
        or (body.system_prompt or "").strip()
        or body.prompt_template_id
    )


def _resolve_prompt(settings: Settings, body: ChatRequest):
    """The active prompt template content and library version for this turn."""
    if not body.prompt_template_id:
        return None

    from rag_db.repositories.prompt_repository import PromptRepository

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        return PromptRepository(db).resolve(body.prompt_template_id)


def _run_guardrails(
    *,
    settings: Settings,
    config_id: uuid.UUID | None,
    text: str,
    phase: str,
    query: str,
    response: str | None = None,
    chat_message_id: uuid.UUID | None = None,
    span=None,
    chunks: list[str] | None = None,
    images: list[str] | None = None,
    template_policy: str | None = None,
) -> tuple[bool, str | None, dict, list[str] | None, str | None]:
    """
    Run guardrails validation for a given phase (input/retrieval/output).
    Returns (is_blocked, blocking_guard, guard_results, masked_chunks, repaired_answer).
    Also records a trace to the DB and sets OTEL span attributes.

    The turn is checked against the guardrails config and against the pipeline's prompt template.
    The template becomes the policy of the two self-check rails, so every pipeline that names a
    template is governed by NeMo, config or no config.
    """
    from rag_shared.tracing import set_span_attr

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = GuardrailsRepository(db)
        cfg = repo.get_config(config_id) if config_id else None

        guards = list(getattr(cfg, "guards", None) or [])
        guard_settings = dict(getattr(cfg, "settings", None) or {})
        mode = getattr(cfg, "mode", None) or "both"

        # The pipeline's prompt template fills whatever the config leaves out, so a pipeline
        # with no guardrails config, or a config with no rail, is still checked against the
        # behaviour the template declares.
        template_ids, template_settings = template_guardrails(template_policy, guards, guard_settings)
        guards.extend(template_ids)
        guard_settings.update(template_settings)
        # One rail, one generated flow. A repeated id would give the engine two flows with the
        # same name, which it cannot parse, and the phase would answer 500 and fail closed.
        guards = list(dict.fromkeys(guards))

        if not guards:
            return False, None, {}, None, None

        # The input and output phases follow the config's mode. The retrieval phase has its own
        # switch: the rail itself, so a config that names a retrieval rail always runs it.
        if phase in ("input", "output"):
            if mode == "input" and phase != "input":
                return False, None, {}, None, None
            if mode == "output" and phase != "output":
                return False, None, {}, None, None

        outcome = run_guardrails_phase(
            text,
            guards,
            settings.guardrails_url,
            settings.guardrails_timeout_s,
            settings=guard_settings,
            phase=phase,
            query=query,
            answer=response,
            chunks=chunks,
            images=images,
        )
        if outcome["skipped"]:
            # No guard in this config belongs to this phase, so there is nothing to record.
            return False, None, {}, None, None

        results = outcome["results"]
        is_blocked, blocking_guard = check_blocked(results, guard_settings)

        repo.record_trace(
            # A template-governed turn has no config row, and the column is nullable.
            config_id=config_id if cfg else None,
            query=query,
            response=response,
            chat_message_id=chat_message_id,
            blocked=is_blocked,
            blocked_by_guard=blocking_guard,
            blocked_on=phase if is_blocked else None,
            guard_results=results,
        )
        db.commit()

    if is_blocked:
        record_guardrail_block(phase=phase, guard=blocking_guard)

    if span:
        if config_id and cfg:
            set_span_attr(span, "guardrails.config_id", str(config_id))
        set_span_attr(span, f"guardrails.{phase}.blocked", is_blocked)
        if blocking_guard:
            set_span_attr(span, f"guardrails.{phase}.blocked_by", blocking_guard)

    return is_blocked, blocking_guard, results, outcome.get("chunks"), outcome.get("text")


def _passage_text(chunk: RerankedChunk) -> str:
    """The text a guardrail reads for one passage. An image chunk is judged by its caption."""
    return passage_text_for_chunk(chunk) if is_image_chunk(chunk) else chunk.content


def _guard_evidence(chunks: list[Any]) -> tuple[list[str], list[str]]:
    """The passages and page images the answer was generated from, for the fact check."""
    normalized = [
        raw if isinstance(raw, RerankedChunk) else RerankedChunk.model_validate(raw)
        for raw in chunks or []
    ]
    evidence = generation_evidence_chunks(normalized)
    return _chunk_texts(evidence), vision_image_uris(evidence)


def _public_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Stream metadata with page-image bytes removed; citations still carry their locators."""
    out = dict(metadata)
    for key in ("retrieved_chunks", "reranked_chunks", "pre_grade_chunks"):
        chunks = out.get(key)
        if not isinstance(chunks, list):
            continue
        stripped: list[Any] = []
        for raw in chunks:
            if isinstance(raw, dict):
                meta = dict(raw.get("metadata") or {})
                meta.pop("image_base64", None)
                meta.pop("image", None)
                stripped.append({**raw, "metadata": meta})
            else:
                stripped.append(raw)
        out[key] = stripped
    return out


def _chunk_texts(chunks: list[Any]) -> list[str]:
    """The passage texts for a guardrail, from chunk objects or from stored dicts.

    The streaming route reads its chunks from the pipeline's metadata, which holds them as
    stored dicts, so the two routes share one conversion here. Each passage keeps its citation
    number, file and page, grouped by source, so the fact check can tell that pages of one
    document support one candidate even when the reranker returned them out of order.
    """
    grouped: dict[tuple[str, str], list[str]] = {}
    order: list[tuple[str, str]] = []
    for index, raw in enumerate(chunks or [], 1):
        chunk = raw if isinstance(raw, RerankedChunk) else RerankedChunk.model_validate(raw)
        metadata = chunk.metadata if isinstance(chunk.metadata, dict) else {}
        locator = chunk.source_locator or chunk.title or "passage"
        source_id = str(chunk.source_id or "")
        page = metadata.get("page_index")
        label = f"[{index}] {locator}"
        if isinstance(page, int):
            label += f", page {page + 1}"
        if source_id:
            label += f", source {source_id[:8]}"
        key = (source_id, locator)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(f"{label}\n{_passage_text(chunk)}")
    texts: list[str] = []
    for source_id, locator in order:
        header = f"SOURCE: {locator}" + (f" (source {source_id[:8]})" if source_id else "")
        texts.append(header + "\n\n" + "\n\n".join(grouped[(source_id, locator)]))
    return texts


def _retrieval_guardrail(
    *,
    settings: Settings,
    config_id: uuid.UUID,
    query: str,
    span=None,
    template_policy: str | None = None,
) -> Callable[[list[RerankedChunk]], list[RerankedChunk]]:
    """The retrieval-phase guardrails, as the filter the pipeline applies after the rerank.

    Masked text replaces the passage content in place, so the model reads masked passages and
    the citations keep their order. A block raises GuardrailBlocked: the pipeline cannot answer
    a blocked turn, and the route writes the same blocked answer the input phase produces.
    """

    def _filter(chunks: list[RerankedChunk]) -> list[RerankedChunk]:
        if not chunks:
            return chunks

        texts = [_passage_text(chunk) for chunk in chunks]
        blocked, guard, _, masked, _ = _run_guardrails(
            settings=settings,
            config_id=config_id,
            text="\n\n".join(texts),
            phase="retrieval",
            query=query,
            span=span,
            chunks=texts,
            template_policy=template_policy,
        )
        if blocked:
            raise GuardrailBlocked(guard)

        if masked and len(masked) == len(chunks) and masked != texts:
            return [
                chunk.model_copy(update={"content": text})
                for chunk, text in zip(chunks, masked)
            ]
        return chunks

    return _filter


@router.post("/chat", response_model=ChatResponse)
def chat(request: Request, body: ChatRequest) -> ChatResponse:
    from rag_shared.tracing import (
        TRACE_MODE_HEADER,
        current_span_ids,
        normalize_trace_mode,
        rag_pipeline_span,
        set_span_attr,
    )

    settings = request.app.state.settings
    pipeline = request.app.state.pipeline
    queue = request.app.state.queue

    config, source_type, source_id = pipeline.from_request(body)
    generation_model = body.generation_model or settings.chat_model
    pipeline_snapshot = _pipeline_snapshot(body)

    # One id for the whole turn. The memory key and the chat_sessions row are both
    # derived from it, so minting it in two places would split one conversation.
    turn_session_id = body.session_id or uuid.uuid4()
    memory = _session_memory(settings, body)
    if memory:
        config.history = memory.load(str(turn_session_id))

    # The Chat page and an external caller share this route, so the header is the only thing
    # that separates them. Absent means production.
    trace_mode = normalize_trace_mode(request.headers.get(TRACE_MODE_HEADER))
    # Both are derived, never taken from the request: the tag has to agree with what the
    # turn actually did, and the context has to describe the pipeline that actually ran.
    tags = turn_tags(trace_mode, memory is not None)
    trace_attributes = fetch_context(
        settings, body.pipeline_id, pipeline=getattr(body, "_pipeline_context", None)
    )
    prompt = _resolve_prompt(settings, body)
    policy = (body.system_prompt or "").strip() or (prompt.content if prompt else None)
    if prompt:
        trace_attributes = {**trace_attributes, **prompt_attributes(prompt)}
    prompt_fields = {
        "prompt_template_id": prompt.template_id if prompt else None,
        "prompt_version_no": prompt.version_no if prompt else None,
        "prompt_commit_sha": prompt.commit_sha if prompt else None,
    }

    with rag_pipeline_span(
        "rag.chat",
        session_id=str(turn_session_id),
        query=body.query,
        observation_type="generation",
        model=generation_model,
        metadata={
            "retrieval_mode": config.retrieval_mode.value,
            "rerank_enabled": config.rerank_enabled,
            "session_turns": len(config.history),
        },
        trace_mode=trace_mode,
        # Only a pipeline with Redis memory gets a session trace, because only it has a
        # session to file the turn into.
        session_trace=memory is not None,
        tags=tags,
        attributes=trace_attributes,
    ) as span:
        # ── Guardrails: input validation ─────────────────────────
        if _governed(body):
            blocked, guard, _, _, fixed_query = _run_guardrails(
                settings=settings,
                config_id=body.guardrails_config_id,
                template_policy=policy,
                text=body.query,
                phase="input",
                query=body.query,
                span=span,
            )
            if blocked:
                answer = _blocked_answer(guard, "input")
                session_id, message_id, trace_id, metrics_status = _persist_chat_turn(
                    settings=settings,
                    pipeline_id=body.pipeline_id,
                    pipeline_snapshot=pipeline_snapshot,
                    queue=queue,
                    session_id=turn_session_id,
                    trace_mode=trace_mode,
                    source_type=source_type,
                    source_id=source_id,
                    query=body.query,
                    answer=answer,
                    retrieval_mode=config.retrieval_mode.value,
                    retrieve_limit=config.retrieve_limit,
                    rerank_enabled=config.rerank_enabled,
                    rerank_model=body.rerank_model or settings.reranker_model,
                    generation_model=generation_model,
                    save_trace=True,
                    enqueue_metrics=False,
                    latency_ms=_blocked_latency(guard, "input"),
                    **prompt_fields,
                )
                set_span_attr(span, "langfuse.trace.output", answer)
                set_span_attr(span, "langfuse.observation.output", answer)
                set_span_attr(span, "output.value", answer)
                set_span_attr(span, "langfuse.session.id", str(session_id))
                set_span_attr(span, "langfuse.observation.metadata.message_id", str(message_id))
                return ChatResponse(
                    message_id=message_id,
                    session_id=session_id,
                    answer=answer,
                    sources=[],
                    trace_id=trace_id,
                    metrics_status=metrics_status,
                )
            if fixed_query:
                # A repair-capable input rail rewrote the question; the pipeline and retrieval
                # must use the repaired text, not the original that failed the rail.
                body.query = fixed_query

        try:
            result = pipeline.chat(
                body.query,
                config=config,
                source_type=source_type,
                source_id=source_id,
                chunk_filter=_retrieval_guardrail(
                    settings=settings,
                    config_id=body.guardrails_config_id,
                    template_policy=policy,
                    query=body.query,
                    span=span,
                )
                if body.guardrails_config_id
                else None,
            )
        except GuardrailBlocked as exc:
            # A retrieval-phase guardrail stopped the turn before the model saw the passages.
            # Same answer shape as a blocked input, and no sources: nothing was generated.
            answer = _blocked_answer(exc.guard, "retrieval")
            session_id, message_id, trace_id, metrics_status = _persist_chat_turn(
                settings=settings,
                pipeline_id=body.pipeline_id,
                pipeline_snapshot=pipeline_snapshot,
                queue=queue,
                session_id=turn_session_id,
                trace_mode=trace_mode,
                source_type=source_type,
                source_id=source_id,
                query=body.query,
                answer=answer,
                retrieval_mode=config.retrieval_mode.value,
                retrieve_limit=config.retrieve_limit,
                rerank_enabled=config.rerank_enabled,
                rerank_model=body.rerank_model or settings.reranker_model,
                generation_model=generation_model,
                save_trace=True,
                enqueue_metrics=False,
                latency_ms=_blocked_latency(exc.guard, "retrieval"),
                **prompt_fields,
            )
            set_span_attr(span, "langfuse.trace.output", answer)
            set_span_attr(span, "langfuse.observation.output", answer)
            set_span_attr(span, "output.value", answer)
            set_span_attr(span, "langfuse.session.id", str(session_id))
            set_span_attr(span, "langfuse.observation.metadata.message_id", str(message_id))
            return ChatResponse(
                message_id=message_id,
                session_id=session_id,
                answer=answer,
                sources=[],
                trace_id=trace_id,
                metrics_status=metrics_status,
            )

        # ── Guardrails: output validation ────────────────────────
        answer = result.answer
        effective_route = str(result.route or "normal")
        latency_ms = dict(result.latency_ms or {})
        latency_ms["route"] = effective_route
        set_span_attr(span, "route", effective_route)
        if _governed(body):
            guard_chunks, guard_images = _guard_evidence(result.reranked_chunks)
            blocked, guard, _, _, fixed = _run_guardrails(
                settings=settings,
                config_id=body.guardrails_config_id,
                template_policy=policy,
                text=answer,
                phase="output",
                query=body.query,
                response=answer,
                span=span,
                # The fact check scores the answer against the passages and page images
                # the generator actually used.
                chunks=guard_chunks,
                images=guard_images,
            )
            if blocked:
                answer = _blocked_answer(guard, "output")
                latency_ms.update(_blocked_latency(guard, "output"))
            elif fixed:
                # A repair rail masked the answer, so the user reads the repaired text.
                answer = fixed

        record_chat(
            latency_ms=latency_ms,
            chunks=len(result.reranked_chunks),
            retrieval_mode=config.retrieval_mode.value,
            rerank_enabled=config.rerank_enabled,
            trace_mode=trace_mode,
        )

        set_span_attr(span, "langfuse.trace.output", answer)
        set_span_attr(span, "langfuse.observation.output", answer)
        set_span_attr(span, "output.value", answer)
        set_span_attr(span, "rag.chunks_used", len(result.reranked_chunks))
        for key, val in latency_ms.items():
            if val is not None and not isinstance(val, (list, dict)):
                set_span_attr(span, f"latency.{key}", val)

        session_id, message_id, trace_id, metrics_status = _persist_chat_turn(
            settings=settings,
            pipeline_id=body.pipeline_id,
            pipeline_snapshot=pipeline_snapshot,
            queue=queue,
            session_id=turn_session_id,
            trace_mode=trace_mode,
            source_type=source_type,
            source_id=source_id,
            query=body.query,
            answer=answer,
            retrieval_mode=config.retrieval_mode.value,
            retrieve_limit=config.retrieve_limit,
            rerank_enabled=config.rerank_enabled,
            rerank_model=body.rerank_model or settings.reranker_model,
            generation_model=generation_model,
            retrieved_chunks=[c.model_dump() for c in result.retrieved_chunks],
            reranked_chunks=[c.model_dump() for c in result.reranked_chunks],
            latency_ms=latency_ms,
            **prompt_fields,
        )

        # Remember the exchange. A guardrail-blocked turn is not stored: it is not
        # part of the conversation, and replaying the canned block would poison it.
        if memory:
            memory.append(
                str(session_id),
                [
                    SessionTurn(role="user", content=body.query),
                    SessionTurn(role="assistant", content=answer),
                ],
            )

        set_span_attr(span, "langfuse.session.id", str(session_id))
        set_span_attr(span, "langfuse.observation.metadata.message_id", str(message_id))

    sources = [
        SourceCitation(
            source_locator=c.source_locator,
            chunk_index=c.chunk_index,
            rerank_score=c.rerank_score,
            page=_source_page(c.metadata),
        )
        for c in result.reranked_chunks
    ]

    return ChatResponse(
        message_id=message_id,
        session_id=session_id,
        answer=answer,
        sources=sources,
        trace_id=trace_id,
        metrics_status=metrics_status,
        effective_query=result.effective_query,
    )


@router.post("/chat/stream")
async def chat_stream(request: Request, body: ChatRequest):
    """
    SSE streaming endpoint for chat.
    Performs intelligent routing (greeting vs RAG) and streams status/token events.
    """
    import asyncio
    import json
    import queue

    from fastapi.responses import StreamingResponse
    from opentelemetry import context as otel_context
    from rag_shared.tracing import (
        TRACE_MODE_HEADER,
        current_span_ids,
        normalize_trace_mode,
        rag_pipeline_span,
        set_span_attr,
    )

    settings = request.app.state.settings
    pipeline = request.app.state.pipeline
    job_queue = request.app.state.queue

    config, source_type, source_id = pipeline.from_request(body)
    generation_model = body.generation_model or settings.chat_model
    pipeline_snapshot = _pipeline_snapshot(body)

    # Same one-id rule as /chat: the memory key and the chat_sessions row agree.
    turn_session_id = body.session_id or uuid.uuid4()
    memory = _session_memory(settings, body)
    if memory:
        config.history = memory.load(str(turn_session_id))

    # Same header rule as /chat. The Chat page sets it; an external caller does not.
    trace_mode = normalize_trace_mode(request.headers.get(TRACE_MODE_HEADER))
    tags = turn_tags(trace_mode, memory is not None)
    trace_attributes = await fetch_context_async(
        settings,
        body.pipeline_id,
        pipeline=getattr(body, "_pipeline_context", None),
    )
    prompt = _resolve_prompt(settings, body)
    policy = (body.system_prompt or "").strip() or (prompt.content if prompt else None)
    if prompt:
        trace_attributes = {**trace_attributes, **prompt_attributes(prompt)}
    prompt_fields = {
        "prompt_template_id": prompt.template_id if prompt else None,
        "prompt_version_no": prompt.version_no if prompt else None,
        "prompt_commit_sha": prompt.commit_sha if prompt else None,
    }

    # Capture request context so the worker thread nests under the same trace.
    # iterate_in_threadpool resumes the generator across pool threads, which
    # breaks OTEL ContextVar attach/detach tokens — run the whole sync body in
    # one worker thread and bridge chunks via a queue instead.
    parent_otel_ctx = otel_context.get_current()
    chunk_queue: queue.Queue[str | None] = queue.Queue()

    def _emit(chunk: str) -> None:
        chunk_queue.put(chunk)

    def _run_stream() -> None:
        token = otel_context.attach(parent_otel_ctx)
        try:
            governed = _governed(body)
            # ── Guardrails: input validation (stream) ────────────
            if governed:
                _emit(f'data: {json.dumps({"type": "status", "message": "Checking guardrails..."})}\n\n')
                blocked, guard, _, _, fixed_query = _run_guardrails(
                    settings=settings,
                    config_id=body.guardrails_config_id,
                    template_policy=policy,
                    text=body.query,
                    phase="input",
                    query=body.query,
                )
                if blocked:
                    answer = _blocked_answer(guard, "input")
                    sid, msg_id, _, _ = _persist_chat_turn(
                        settings=settings,
                        pipeline_id=body.pipeline_id,
                        pipeline_snapshot=pipeline_snapshot,
                        queue=job_queue,
                        session_id=turn_session_id,
                        trace_mode=trace_mode,
                        source_type=source_type,
                        source_id=source_id,
                        query=body.query,
                        answer=answer,
                        retrieval_mode=config.retrieval_mode.value,
                        retrieve_limit=config.retrieve_limit,
                        rerank_enabled=config.rerank_enabled,
                        rerank_model=body.rerank_model or settings.reranker_model,
                        generation_model=generation_model,
                        save_trace=True,
                        enqueue_metrics=False,
                        latency_ms=_blocked_latency(guard, "input"),
                        **prompt_fields,
                    )
                    _emit(f"data: {json.dumps(_blocked_payload(content=answer, guard=guard, phase='input', session_id=sid, message_id=msg_id))}\n\n")
                    _emit(
                        f'data: {json.dumps({"type": "session", "session_id": str(sid), "message_id": str(msg_id), "route": "blocked", "metrics_status": "skipped"})}\n\n'
                    )
                    return
                if fixed_query:
                    body.query = fixed_query

            effective_route = "normal"

            # Span must wrap retrieve/rerank/generate so httpx child spans nest correctly
            # (same shape as /chat). Creating it after the stream left Langfuse with empty traces.
            out_blocked = False
            out_guard: str | None = None
            with rag_pipeline_span(
                "rag.chat.stream",
                session_id=str(turn_session_id),
                query=body.query,
                observation_type="generation",
                model=generation_model,
                metadata={
                    "retrieval_mode": config.retrieval_mode.value,
                    "rerank_enabled": config.rerank_enabled,
                    "route": effective_route,
                    "session_turns": len(config.history),
                },
                trace_mode=trace_mode,
                session_trace=memory is not None,
                tags=tags,
                attributes=trace_attributes,
            ) as span:
                gen = pipeline.stream_chat(
                    body.query,
                    config=config,
                    source_type=source_type,
                    source_id=source_id,
                    chunk_filter=_retrieval_guardrail(
                        settings=settings,
                        config_id=body.guardrails_config_id,
                        template_policy=policy,
                        query=body.query,
                        span=span,
                    )
                    if body.guardrails_config_id
                    else None,
                )

                final_metadata: dict = {}
                try:
                    for event in gen:
                        if event.type == "done":
                            final_metadata = event.metadata or {}
                            if governed:
                                continue
                        if governed and event.type == "token":
                            # Do not expose generated tokens before the output rails have run.
                            # The finished answer is validated below and emitted once, after it
                            # passes (or replaced by the blocked answer).
                            continue

                        payload = {"type": event.type}
                        if event.message:
                            payload["message"] = event.message
                        if event.content:
                            payload["content"] = event.content
                        if event.metadata:
                            payload["metadata"] = _public_metadata(event.metadata)
                        _emit(f"data: {json.dumps(payload)}\n\n")
                except GuardrailBlocked as exc:
                    # A retrieval-phase guardrail stopped the turn before the model saw the
                    # passages. Same frames as a blocked input, and no sources: nothing was
                    # generated.
                    answer = _blocked_answer(exc.guard, "retrieval")
                    sid, msg_id, _, _ = _persist_chat_turn(
                        settings=settings,
                        pipeline_id=body.pipeline_id,
                        pipeline_snapshot=pipeline_snapshot,
                        queue=job_queue,
                        session_id=turn_session_id,
                        trace_mode=trace_mode,
                        source_type=source_type,
                        source_id=source_id,
                        query=body.query,
                        answer=answer,
                        retrieval_mode=config.retrieval_mode.value,
                        retrieve_limit=config.retrieve_limit,
                        rerank_enabled=config.rerank_enabled,
                        rerank_model=body.rerank_model or settings.reranker_model,
                        generation_model=generation_model,
                        save_trace=True,
                        enqueue_metrics=False,
                        latency_ms=_blocked_latency(exc.guard, "retrieval"),
                        **prompt_fields,
                    )
                    _emit(f"data: {json.dumps(_blocked_payload(content=answer, guard=exc.guard, phase='retrieval', session_id=sid, message_id=msg_id))}\n\n")
                    _emit(
                        f'data: {json.dumps({"type": "session", "session_id": str(sid), "message_id": str(msg_id), "route": "blocked", "metrics_status": "skipped"})}\n\n'
                    )
                    return

                if "answer" not in final_metadata:
                    set_span_attr(span, "error", True)
                    set_span_attr(span, "langfuse.observation.status_message", "stream ended without answer")
                    return

                answer = final_metadata["answer"]
                effective_route = str(final_metadata.get("route") or effective_route)
                set_span_attr(span, "route", effective_route)
                retrieved_chunks = final_metadata.get("retrieved_chunks", [])
                reranked_chunks = final_metadata.get("reranked_chunks", [])
                latency_ms = dict(final_metadata.get("latency_ms") or {})
                latency_ms["route"] = effective_route
                out_blocked = False
                out_guard: str | None = None

                # ── Guardrails: output validation (stream) ───────
                if governed:
                    guard_chunks, guard_images = _guard_evidence(reranked_chunks)
                    out_blocked, out_guard, _, _, out_fixed = _run_guardrails(
                        settings=settings,
                        config_id=body.guardrails_config_id,
                        template_policy=policy,
                        text=answer,
                        phase="output",
                        query=body.query,
                        response=answer,
                        span=span,
                        # The fact check scores the answer against the passages and page
                        # images the generator actually used.
                        chunks=guard_chunks,
                        images=guard_images,
                    )
                    if out_blocked:
                        answer = _blocked_answer(out_guard, "output")
                        latency_ms.update(_blocked_latency(out_guard, "output"))
                    elif out_fixed:
                        # The user has not seen any tokens yet; the repaired answer is what is
                        # emitted and persisted.
                        answer = out_fixed

                if governed and not out_blocked:
                    if answer:
                        _emit(f'data: {json.dumps({"type": "token", "content": answer})}\n\n')
                    done_metadata = _public_metadata({**final_metadata, "answer": answer})
                    _emit(f'data: {json.dumps({"type": "done", "metadata": done_metadata})}\n\n')

                record_chat(
                    latency_ms=latency_ms,
                    chunks=len(reranked_chunks),
                    retrieval_mode=config.retrieval_mode.value,
                    rerank_enabled=config.rerank_enabled,
                    trace_mode=trace_mode,
                )

                set_span_attr(span, "langfuse.trace.output", answer)
                set_span_attr(span, "langfuse.observation.output", answer)
                set_span_attr(span, "output.value", answer)
                set_span_attr(span, "rag.chunks_used", len(reranked_chunks))
                for key, val in latency_ms.items():
                    if val is not None and not isinstance(val, (list, dict)):
                        set_span_attr(span, f"latency.{key}", val)

                sid, msg_id, _, metrics_status = _persist_chat_turn(
                    settings=settings,
                    pipeline_id=body.pipeline_id,
                    pipeline_snapshot=pipeline_snapshot,
                    queue=job_queue,
                    session_id=turn_session_id,
                    trace_mode=trace_mode,
                    source_type=source_type,
                    source_id=source_id,
                    query=body.query,
                    answer=answer,
                    retrieval_mode=config.retrieval_mode.value,
                    retrieve_limit=config.retrieve_limit,
                    rerank_enabled=config.rerank_enabled,
                    rerank_model=body.rerank_model or settings.reranker_model,
                    generation_model=generation_model,
                    retrieved_chunks=retrieved_chunks,
                    reranked_chunks=reranked_chunks,
                    latency_ms=latency_ms or {},
                    enqueue_metrics=not out_blocked,
                    **prompt_fields,
                )
                set_span_attr(span, "langfuse.session.id", str(sid))
                set_span_attr(span, "langfuse.observation.metadata.message_id", str(msg_id))

                # Same rule as /chat: a blocked turn is not conversation.
                if memory and not out_blocked and answer:
                    memory.append(
                        str(sid),
                        [
                            SessionTurn(role="user", content=body.query),
                            SessionTurn(role="assistant", content=answer),
                        ],
                    )

            if out_blocked:
                _emit(f"data: {json.dumps(_blocked_payload(content=answer, guard=out_guard, phase='output', session_id=sid, message_id=msg_id))}\n\n")
            _emit(
                f'data: {json.dumps({"type": "session", "session_id": str(sid), "message_id": str(msg_id), "route": "blocked" if out_blocked else effective_route, "metrics_status": "skipped" if out_blocked else metrics_status})}\n\n'
            )

        except Exception as e:
            logger.exception("Chat stream failed")
            _emit(f'data: {json.dumps({"type": "error", "content": str(e)})}\n\n')
        finally:
            try:
                otel_context.detach(token)
            except ValueError:
                # Defensive: should not happen when the worker owns the full stack.
                logger.debug("otel_detach_skipped token_from_different_context", exc_info=True)
            chunk_queue.put(None)

    async def async_event_generator():
        loop = asyncio.get_running_loop()
        worker = loop.run_in_executor(None, _run_stream)
        try:
            while True:
                item = await loop.run_in_executor(None, chunk_queue.get)
                if item is None:
                    break
                yield item
        finally:
            await worker

    return StreamingResponse(
        async_event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/chat/messages/{message_id}/metrics", response_model=MetricsResponse)
def get_message_metrics(message_id: uuid.UUID, request: Request) -> MetricsResponse:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        metrics = repo.get_metrics(message_id)
        if not metrics:
            raise HTTPException(status_code=404, detail="Metrics not found")
        return _build_metrics_response(message_id, metrics)


def _build_chat_stat_item(metrics, message, trace) -> ChatStatItem:
    raw = metrics.raw_ragas if isinstance(metrics.raw_ragas, dict) else None
    staged = _staged_metrics(raw)
    return ChatStatItem(
        message_id=message.id,
        session_id=message.session_id,
        query=trace.query if trace else None,
        answer=message.content,
        faithfulness=metrics.faithfulness,
        answer_relevancy=metrics.answer_relevancy,
        context_precision=metrics.context_precision,
        context_recall=metrics.context_recall,
        kendall_tau=_reranker_metric(raw, "kendall_tau"),
        mrr=_reranker_metric(raw, "mrr"),
        ndcg=_reranker_metric(raw, "ndcg"),
        metrics=staged,
        metrics_status=metrics.status,
        computed_at=metrics.computed_at.isoformat() if metrics.computed_at else None,
        latency_ms=trace.latency_ms if trace else None,
        retrieval_mode=trace.retrieval_mode if trace else None,
        rerank_enabled=trace.rerank_enabled if trace else None,
        generation_model=trace.generation_model if trace else None,
        created_at=message.created_at.isoformat() if message.created_at else None,
        trace_mode=trace.trace_mode if trace else None,
        otel_trace_id=trace.otel_trace_id if trace else None,
    )


@router.get("/chat/stats", response_model=ChatStatsResponse)
def get_chat_stats(
    limit: int = 20,
    settings: Settings = Depends(get_settings),
) -> ChatStatsResponse:
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        rows = repo.list_recent_metrics_stats(limit=limit)
        items = [
            _build_chat_stat_item(metrics, message, trace)
            for metrics, message, trace in rows
        ]

    return ChatStatsResponse(limit=limit, count=len(items), items=items)


def _session_pipeline_id(session: Any) -> str | None:
    metadata = getattr(session, "metadata_", None)
    if not isinstance(metadata, dict):
        return None
    pipeline_id = metadata.get("pipeline_id")
    return str(pipeline_id) if pipeline_id else None


def _session_pipeline_snapshot(session: Any) -> dict[str, Any] | None:
    metadata = getattr(session, "metadata_", None)
    if not isinstance(metadata, dict):
        return None
    snapshot = metadata.get("pipeline")
    return snapshot if isinstance(snapshot, dict) else None


@router.get("/chat/sessions", response_model=ChatSessionsResponse)
def list_chat_sessions(
    limit: int = 50,
    offset: int = 0,
    settings: Settings = Depends(get_settings),
) -> ChatSessionsResponse:
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    if offset < 0:
        raise HTTPException(status_code=422, detail="offset must be at least 0")

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        rows = repo.list_sessions(limit=limit, offset=offset)
        items = [
            ChatSessionItem(
                session_id=session.id,
                pipeline_id=_session_pipeline_id(session),
                pipeline=_session_pipeline_snapshot(session),
                created_at=session.created_at.isoformat() if session.created_at else None,
                last_message_at=last_message_at.isoformat() if last_message_at else None,
                preview=preview,
                message_count=message_count,
            )
            for session, message_count, last_message_at, preview in rows
        ]

    return ChatSessionsResponse(limit=limit, count=len(items), items=items)


@router.get("/chat/sessions/{session_id}/messages", response_model=ChatSessionMessagesResponse)
def get_chat_session_messages(
    session_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> ChatSessionMessagesResponse:
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        if not repo.get_session(session_id):
            raise HTTPException(status_code=404, detail="Session not found")

        rows = repo.list_session_messages(session_id)
        items = []
        for message, trace, metrics in rows:
            latency = (trace.latency_ms or {}) if trace else {}
            blocked = bool(latency.get("blocked") or latency.get("route") == "blocked")
            items.append(
                ChatMessageItem(
                    id=message.id,
                    role=message.role,
                    content=message.content,
                    created_at=message.created_at.isoformat() if message.created_at else None,
                    trace=MessageTraceInfo(
                        retrieval_mode=trace.retrieval_mode,
                        inferred_strategy=_infer_strategy(latency),
                        rerank_enabled=trace.rerank_enabled,
                        rerank_model=trace.rerank_model,
                        retrieve_limit=trace.retrieve_limit,
                        prompt_template_id=str(trace.prompt_template_id) if trace.prompt_template_id else None,
                        prompt_version_no=trace.prompt_version_no,
                        generation_model=trace.generation_model,
                        route=latency.get("route"),
                    )
                    if trace
                    else None,
                    sources=_sources_from_trace(trace) if message.role == "assistant" else [],
                    metrics_status=metrics.status if metrics else None,
                    blocked=blocked,
                    blocked_by_guard=latency.get("blocked_by_guard"),
                    blocked_on=latency.get("blocked_on"),
                )
            )

    return ChatSessionMessagesResponse(session_id=session_id, count=len(items), items=items)


@router.post("/chat/sessions/{session_id}/close")
def close_chat_session(
    session_id: uuid.UUID,
    request: Request,
    body: CloseSessionRequest | None = None,
) -> dict[str, Any]:
    """End a conversation from the Chat page.

    `session_close.close_session` does the work: export the conversation as one trace, then
    drop what the pipeline remembered. The pipeline id arrives in the body here, because this
    route is not addressed by a pipeline.
    """
    settings: Settings = request.app.state.settings
    try:
        return close_session(
            settings,
            session_id,
            pipeline_id=body.pipeline_id if body else None,
            trace_mode=normalize_trace_mode(request.headers.get(TRACE_MODE_HEADER)),
        )
    except SessionNotFound:
        raise HTTPException(status_code=404, detail="Session not found")


@router.delete("/chat/sessions/{session_id}")
def delete_chat_session(
    session_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> Response:
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        if not repo.soft_delete_session(session_id):
            raise HTTPException(status_code=404, detail="Session not found")
        db.commit()
    return Response(status_code=204)

@router.delete("/chat/messages/{message_id}", response_model=DeleteMessageResponse)
def delete_chat_message(
    message_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> DeleteMessageResponse:
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = ChatRepository(db)
        message = repo.get_message(message_id)
        if message is None or message.deleted_at is not None:
            raise HTTPException(status_code=404, detail="Message not found")
        session_id = message.session_id
        deleted_ids = repo.soft_delete_message_turn(message_id)
        if deleted_ids is None:
            raise HTTPException(status_code=404, detail="Message not found")
        db.commit()
        return DeleteMessageResponse(session_id=session_id, deleted_message_ids=deleted_ids)
