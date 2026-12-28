from __future__ import annotations

import time
from collections.abc import Callable, Iterator

from generation_core import Generator
from generation_core.prompt_builder import EMPTY_ANSWER, NO_SOURCES_ANSWER
from rag_shared.config import Settings
from rag_shared.image_store import hydrate_image_chunks
from rag_shared.types import GRADED_STRATEGIES, KpStrategy, RerankedChunk
from reranker_core import Reranker, build_reranker
from retrieval_core import Retriever

from rag_core.adaptive import (
    MULTI_STEP,
    NO_RETRIEVAL,
    classify_query,
    followup_query,
)
from rag_core.reflection import answer_is_grounded, grade_relevance
from rag_core.structured import answer_structured
from rag_core.result_cache import get_cached_retrieval, set_cached_retrieval
from rag_core.schemas import (
    ChatResult,
    PipelineConfig,
    PipelineRequest,
    RerankResult,
    StreamEvent,
)


# The corrective pattern's answer when nothing retrieved is relevant enough. It is
# deliberately different from NO_SOURCES_ANSWER, which means the product is empty:
# this one means the product has content but none of it answers the question.
NO_RELEVANT_PASSAGES_ANSWER = (
    "I could not find anything in the knowledge base that answers this question. "
    "The sources I retrieved were not relevant enough to answer from."
)

# Appended to the system message for the one revision the self-reflective pattern
# allows. It asks for a narrower answer rather than a better one, because an
# unsupported claim is usually a claim the passages did not make.
_GROUNDED_RETRY_NOTE = (
    "\n\nYour previous answer included a claim the provided passages do not support. "
    "Answer again using only what the passages state. If they do not answer the "
    "question, say so plainly."
)


def _grounded_retry_prompt(system_prompt: str | None) -> str:
    return (system_prompt or "") + _GROUNDED_RETRY_NOTE


def _history_payload(cfg: PipelineConfig) -> list[dict[str, str]] | None:
    """Flatten the configured turns into the plain pairs the prompt builder takes.

    generation-core does not depend on rag-core, so the shared shape is a dict.
    """
    if not cfg.history:
        return None
    return [{"role": turn.role, "content": turn.content} for turn in cfg.history]


# A guardrail over the retrieved passages: it returns the passages the model may read, with
# masked text in place, or raises GuardrailBlocked to stop the turn.
ChunkFilter = Callable[[list[RerankedChunk]], list[RerankedChunk]]


class GuardrailBlocked(Exception):
    """A guardrail stopped the turn before the answer was generated.

    The pipeline only signals. The route owns the response, so it turns this into the same
    blocked answer the input phase produces. ``guard`` is the catalog id of the guard that
    blocked, which names the copy and the trace field.
    """

    def __init__(self, guard: str | None = None) -> None:
        super().__init__(guard or "guardrail")
        self.guard = guard or "unknown"


class RAGPipeline:
    def __init__(
        self,
        settings: Settings,
        retriever: Retriever | None = None,
        generator: Generator | None = None,
    ) -> None:
        self._settings = settings
        self._retriever = retriever or Retriever(settings)
        self._generator = generator or Generator(settings)

    def with_reranker(self, enabled: bool, model: str | None = None) -> Reranker:
        return build_reranker(self._settings, enabled=enabled, model=model)

    def retrieve(
        self,
        query: str,
        *,
        config: PipelineConfig | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
    ) -> list:
        cfg = config or PipelineConfig()
        cache_params = {
            "strategy": str(cfg.strategy or ""),
            "mode": str(cfg.retrieval_mode),
            "limit": cfg.retrieve_limit,
            "source_type": source_type,
            "source_id": source_id,
            "collection": cfg.collection,
            "embedding_model": cfg.embedding_model,
            "sparse_embedding_model": cfg.sparse_embedding_model,
            "stores": (
                {
                    "qdrant_collection": cfg.stores.qdrant_collection,
                    "opensearch_index": cfg.stores.opensearch_index,
                    "pg_schema": cfg.stores.pg_schema,
                    "pg_table": cfg.stores.pg_table,
                }
                if cfg.stores is not None
                else None
            ),
        }
        cached = get_cached_retrieval(
            self._settings,
            cfg.stores,
            query=query,
            params=cache_params,
        )
        if cached is not None:
            return cached
        results = self._retriever.retrieve(
            query,
            mode=cfg.retrieval_mode,
            limit=cfg.retrieve_limit,
            source_type=source_type,
            source_id=source_id,
            collection=cfg.collection,
            embedding_model=cfg.embedding_model,
            sparse_embedding_model=cfg.sparse_embedding_model,
            strategy=cfg.strategy,
            stores=cfg.stores,
        )
        set_cached_retrieval(
            self._settings,
            cfg.stores,
            query=query,
            params=cache_params,
            chunks=results,
        )
        return results

    def rerank(
        self,
        query: str,
        *,
        config: PipelineConfig | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
    ) -> RerankResult:
        cfg = config or PipelineConfig()
        latency: dict[str, int] = {}
        total_start = time.perf_counter()

        t0 = time.perf_counter()
        retrieved = self.retrieve(
            query,
            config=cfg,
            source_type=source_type,
            source_id=source_id,
        )
        latency["retrieve"] = int((time.perf_counter() - t0) * 1000)

        reranker = self.with_reranker(cfg.rerank_enabled, cfg.rerank_model)
        t0 = time.perf_counter()
        reranked = reranker.rerank(query, retrieved, cfg.effective_top_k())
        latency["rerank"] = int((time.perf_counter() - t0) * 1000)
        latency["total"] = int((time.perf_counter() - total_start) * 1000)

        return RerankResult(
            retrieved_chunks=retrieved,
            reranked_chunks=reranked,
            latency_ms=latency,
        )

    def from_request(self, body: PipelineRequest) -> tuple[PipelineConfig, str | None, str | None]:
        return body.to_config(), body.source_type, body.source_id

    def _effective_query(self, query: str, cfg: PipelineConfig) -> str:
        """Resolve a follow-up into a standalone question when the session has history.

        The rewritten question drives retrieval, rerank and the prompt, so all
        three agree on what was asked. An assistant with no history returns the
        question unchanged and pays nothing.
        """
        history = _history_payload(cfg)
        if not history:
            return query
        return self._generator.rewrite_query(query, history, model=cfg.generation_model)

    def _grade_passages(
        self,
        query: str,
        chunks: list,
        cfg: PipelineConfig,
        latency: dict[str, int],
    ) -> tuple[list | None, bool | None]:
        """Drop the passages the grader rejects. None means the pattern abstains.

        Returns ``(kept_or_none, scored)``. ``scored`` is None for a plain retrieval
        mode, True when the grader produced a verdict, and False when the grader
        failed open and kept every passage.
        """
        if cfg.strategy not in GRADED_STRATEGIES:
            return chunks, None
        threshold = (
            cfg.strategy_config.relevance_threshold
            if cfg.strategy_config is not None
            else None
        )
        t0 = time.perf_counter()
        grading = grade_relevance(
            self._settings,
            query=query,
            chunks=chunks,
            model=cfg.generation_model,
            threshold=threshold,
        )
        latency["grade"] = int((time.perf_counter() - t0) * 1000)
        # An empty list is the corrective pattern's whole point, so it becomes the
        # caller's signal to abstain rather than an empty prompt.
        return grading.kept or None, grading.scored

    def _review_answer(
        self,
        query: str,
        answer: str,
        chunks: list,
        cfg: PipelineConfig,
        latency: dict[str, int],
    ) -> tuple[str, bool | None, bool]:
        """Rewrite the answer once when the passages do not support it.

        Only the self-reflective pattern does this, and only a definite
        ungrounded verdict triggers it. Returns ``(answer, verdict, revised)``;
        verdict is None when the check did not run or could not decide.
        """
        if cfg.strategy != KpStrategy.SELF_RAG:
            return answer, None, False
        max_revisions = (
            cfg.strategy_config.self_rag_max_revisions
            if cfg.strategy_config is not None
            else None
        ) or 1
        verdict: bool | None = None
        was_revised = False
        for attempt in range(max(1, min(3, int(max_revisions)))):
            t0 = time.perf_counter()
            grounded = answer_is_grounded(
                self._settings,
                query=query,
                answer=answer,
                chunks=chunks,
                model=cfg.generation_model,
            )
            latency["grounding"] = int((time.perf_counter() - t0) * 1000)
            verdict = grounded
            if grounded is not False:
                return answer, grounded, was_revised

            t0 = time.perf_counter()
            revised = self._generator.generate(
                query,
                chunks,
                model=cfg.generation_model,
                vision_model=cfg.vision_model,
                fusion_model=cfg.fusion_model,
                system_prompt=_grounded_retry_prompt(cfg.system_prompt),
                **cfg.sampling_kwargs(),
            )
            latency["revise"] = int((time.perf_counter() - t0) * 1000)
            latency.update({f"revise_{k}": v for k, v in revised.latency_ms.items()})
            answer = revised.answer or answer
            was_revised = True
        return answer, verdict, was_revised

    def _adaptive_route(
        self, query: str, cfg: PipelineConfig, latency: dict[str, int]
    ) -> str:
        config = cfg.strategy_config
        model = (
            (config.adaptive_router_model if config is not None else None)
            or cfg.generation_model
        )
        allow_direct = (
            True
            if config is None or config.adaptive_allow_direct_answer is None
            else bool(config.adaptive_allow_direct_answer)
        )
        t0 = time.perf_counter()
        route = classify_query(
            self._settings,
            query=query,
            model=model,
            allow_direct_answer=allow_direct,
        )
        latency["adaptive_route"] = int((time.perf_counter() - t0) * 1000)
        return route

    def _adaptive_rounds(self, cfg: PipelineConfig) -> int:
        configured = (
            cfg.strategy_config.adaptive_max_retrieval_rounds
            if cfg.strategy_config is not None
            else None
        )
        return max(1, min(4, int(configured or 2)))

    def _adaptive_collect(
        self,
        query: str,
        cfg: PipelineConfig,
        source_type: str | None,
        source_id: str | None,
        latency: dict[str, int],
        chunk_filter: ChunkFilter | None,
        rounds: int,
    ) -> tuple[list, list, list, list[str]]:
        """Retrieve once, then add follow-up queries for Adaptive RAG's multi-step route."""
        queries: list[str] = [query]
        t0 = time.perf_counter()
        retrieved = self.retrieve(
            query,
            config=cfg,
            source_type=source_type,
            source_id=source_id,
        )
        latency["retrieve"] = int((time.perf_counter() - t0) * 1000)
        reranker = self.with_reranker(cfg.rerank_enabled, cfg.rerank_model)
        t0 = time.perf_counter()
        reranked = reranker.rerank(query, retrieved, cfg.effective_top_k())
        latency["rerank"] = int((time.perf_counter() - t0) * 1000)
        if chunk_filter is not None:
            reranked = chunk_filter(reranked)

        if rounds > 1 and reranked:
            all_retrieved = list(retrieved)
            seen_ids = {chunk.id for chunk in all_retrieved}
            for round_no in range(2, rounds + 1):
                t0 = time.perf_counter()
                followup = followup_query(
                    self._settings,
                    query=query,
                    chunks=reranked,
                    model=cfg.generation_model,
                )
                latency[f"adaptive_query_{round_no}"] = int(
                    (time.perf_counter() - t0) * 1000
                )
                if not followup or followup == query:
                    break
                queries.append(followup)
                t0 = time.perf_counter()
                extra = self.retrieve(
                    followup,
                    config=cfg,
                    source_type=source_type,
                    source_id=source_id,
                )
                latency[f"retrieve_round_{round_no}"] = int(
                    (time.perf_counter() - t0) * 1000
                )
                new_chunks = [chunk for chunk in extra if chunk.id not in seen_ids]
                if not new_chunks:
                    break
                all_retrieved.extend(new_chunks)
                seen_ids.update(chunk.id for chunk in new_chunks)
                t0 = time.perf_counter()
                reranked = reranker.rerank(
                    query, [*reranked, *new_chunks], cfg.effective_top_k()
                )
                if chunk_filter is not None:
                    reranked = chunk_filter(reranked)
                latency[f"rerank_round_{round_no}"] = int(
                    (time.perf_counter() - t0) * 1000
                )
            retrieved = all_retrieved

        return retrieved, reranked, reranked, queries

    def chat(
        self,
        query: str,
        *,
        config: PipelineConfig | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        chunk_filter: ChunkFilter | None = None,
    ) -> ChatResult:
        cfg = config or PipelineConfig()
        latency: dict[str, int] = {}
        total_start = time.perf_counter()

        original_query = query
        query = self._effective_query(query, cfg)
        effective_query = query if query != original_query else None

        if cfg.strategy == KpStrategy.STRUCTURED:
            schema = cfg.stores.pg_schema if cfg.stores is not None else None
            t0 = time.perf_counter()
            structured = answer_structured(
                self._settings,
                query=query,
                schema=schema or "",
                model=cfg.generation_model,
                source_id=source_id,
            )
            latency.update(structured.latency_ms)
            latency["structured_execute"] = int((time.perf_counter() - t0) * 1000)
            if structured.error or not structured.chunks:
                latency["total"] = int((time.perf_counter() - total_start) * 1000)
                return ChatResult(
                    answer=(
                        "I could not query the structured data. "
                        + (structured.error or "No result chunks were produced.")
                    ),
                    retrieved_chunks=[],
                    reranked_chunks=[],
                    latency_ms=latency,
                    effective_query=effective_query,
                    strategy=cfg.strategy,
                    route="structured_error",
                    structured_sql=structured.sql,
                    structured_rows=structured.rows,
                    structured_columns=structured.columns,
                    structured_tables=structured.used_tables or structured.tables,
                    structured_error=structured.error,
                )
            chunks = structured.chunks
            t0 = time.perf_counter()
            generation = self._generator.generate(
                query,
                chunks,
                model=cfg.generation_model,
                vision_model=cfg.vision_model,
                fusion_model=cfg.fusion_model,
                system_prompt=cfg.system_prompt,
                history=_history_payload(cfg),
                **cfg.sampling_kwargs(),
            )
            latency.update(generation.latency_ms)
            latency["generate"] = int((time.perf_counter() - t0) * 1000)
            latency["total"] = int((time.perf_counter() - total_start) * 1000)
            return ChatResult(
                answer=generation.answer or NO_SOURCES_ANSWER,
                retrieved_chunks=chunks,
                reranked_chunks=chunks,
                latency_ms=latency,
                text_answer=generation.text_answer,
                text_chunk_count=generation.text_chunk_count,
                effective_query=effective_query,
                strategy=cfg.strategy,
                pre_grade_chunks=chunks,
                route="structured",
                structured_sql=structured.sql,
                structured_rows=structured.rows,
                structured_columns=structured.columns,
                structured_tables=structured.used_tables or structured.tables,
                structured_error=structured.error,
            )

        adaptive_route: str | None = None
        if cfg.strategy == KpStrategy.ADAPTIVE:
            adaptive_route = self._adaptive_route(query, cfg, latency)
            if adaptive_route == NO_RETRIEVAL:
                t0 = time.perf_counter()
                direct = self._generator.answer_direct(
                    query,
                    model=cfg.generation_model,
                    history=_history_payload(cfg),
                    **cfg.sampling_kwargs(),
                )
                latency.update(direct.latency_ms)
                latency["generate"] = direct.latency_ms.get("generate_total", 0)
                latency["total"] = int((time.perf_counter() - total_start) * 1000)
                return ChatResult(
                    answer=direct.answer,
                    retrieved_chunks=[],
                    reranked_chunks=[],
                    latency_ms=latency,
                    text_answer=direct.text_answer,
                    vision_answer=direct.vision_answer,
                    effective_query=effective_query,
                    strategy=cfg.strategy,
                    route=NO_RETRIEVAL,
                    adaptive_route=NO_RETRIEVAL,
                    adaptive_queries=[],
                    adaptive_rounds=0,
                )

        adaptive_queries: list[str] = []
        adaptive_rounds = 0
        adaptive_multi = (
            adaptive_route == MULTI_STEP and self._adaptive_rounds(cfg) > 1
        )
        if adaptive_multi:
            retrieved, reranked, pre_grade, adaptive_queries = self._adaptive_collect(
                query,
                cfg,
                source_type,
                source_id,
                latency,
                chunk_filter,
                self._adaptive_rounds(cfg),
            )
            adaptive_rounds = len(adaptive_queries)
            graded, grader_scored = reranked, None
        else:
            if cfg.strategy == KpStrategy.ADAPTIVE:
                adaptive_queries = [query]
                adaptive_rounds = 1
            t0 = time.perf_counter()
            retrieved = self.retrieve(
                query,
                config=cfg,
                source_type=source_type,
                source_id=source_id,
            )
            latency["retrieve"] = int((time.perf_counter() - t0) * 1000)

            reranker = self.with_reranker(cfg.rerank_enabled, cfg.rerank_model)
            t0 = time.perf_counter()
            reranked = reranker.rerank(query, retrieved, cfg.effective_top_k())
            latency["rerank"] = int((time.perf_counter() - t0) * 1000)

            if chunk_filter is not None:
                # The retrieval-phase guardrails run here: after the rerank, before the model reads
                # the passages, so the answer is built from the text the guardrails allow.
                reranked = chunk_filter(reranked)

            pre_grade = reranked
            graded, grader_scored = self._grade_passages(query, reranked, cfg, latency)
        if graded is None:
            latency["total"] = int((time.perf_counter() - total_start) * 1000)
            return ChatResult(
                answer=NO_RELEVANT_PASSAGES_ANSWER,
                retrieved_chunks=retrieved,
                reranked_chunks=[],
                latency_ms=latency,
                effective_query=effective_query,
                strategy=cfg.strategy,
                pre_grade_chunks=pre_grade,
                route="abstained",
                grader_scored=grader_scored,
                adaptive_route=adaptive_route,
                adaptive_queries=adaptive_queries,
                adaptive_rounds=adaptive_rounds,
            )
        reranked = graded
        t0 = time.perf_counter()
        reranked = hydrate_image_chunks(self._settings, reranked)
        latency["images"] = int((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        generation = self._generator.generate(
            query,
            reranked,
            model=cfg.generation_model,
            vision_model=cfg.vision_model,
            fusion_model=cfg.fusion_model,
            system_prompt=cfg.system_prompt,
            history=_history_payload(cfg),
            **cfg.sampling_kwargs(),
        )
        latency.update(generation.latency_ms)
        latency["generate"] = generation.latency_ms.get("generate_total", 0)

        answer, grounding_verdict, revised = self._review_answer(
            query, generation.answer, reranked, cfg, latency
        )
        latency["total"] = int((time.perf_counter() - total_start) * 1000)

        return ChatResult(
            answer=answer,
            retrieved_chunks=retrieved,
            reranked_chunks=reranked,
            latency_ms=latency,
            text_answer=generation.text_answer,
            vision_answer=generation.vision_answer,
            text_chunk_count=generation.text_chunk_count,
            image_chunk_count=generation.image_chunk_count,
            effective_query=effective_query,
            strategy=cfg.strategy,
            pre_grade_chunks=pre_grade,
            route=MULTI_STEP if adaptive_multi else "normal",
            grader_scored=grader_scored,
            grounding_verdict=grounding_verdict,
            revised=revised,
            adaptive_route=adaptive_route,
            adaptive_queries=adaptive_queries,
            adaptive_rounds=adaptive_rounds,
        )

    def stream_chat(
        self,
        query: str,
        *,
        config: PipelineConfig | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        chunk_filter: ChunkFilter | None = None,
    ) -> Iterator[StreamEvent]:
        """Yield status, token and done events for one chat turn.

        Same retrieve → rerank → generate sequence as ``chat``; the caller
        turns the events into server-sent event frames.
        """
        cfg = config or PipelineConfig()
        latency: dict[str, int] = {}
        total_start = time.perf_counter()

        if cfg.history:
            yield StreamEvent(type="status", message="Resolving the question against the session")
        stream_original_query = query
        query = self._effective_query(query, cfg)

        if cfg.strategy == KpStrategy.STRUCTURED:
            yield StreamEvent(type="status", message="Inspecting structured tables")
            schema = cfg.stores.pg_schema if cfg.stores is not None else None
            t0 = time.perf_counter()
            structured = answer_structured(
                self._settings,
                query=query,
                schema=schema or "",
                model=cfg.generation_model,
                source_id=source_id,
            )
            latency.update(structured.latency_ms)
            latency["structured_execute"] = int((time.perf_counter() - t0) * 1000)
            if structured.error or not structured.chunks:
                answer = "I could not query the structured data. " + (
                    structured.error or "No result chunks were produced."
                )
                latency["total"] = int((time.perf_counter() - total_start) * 1000)
                yield StreamEvent(type="token", content=answer)
                yield StreamEvent(
                    type="done",
                    metadata={
                        "answer": answer,
                        "sources": [],
                        "retrieved_chunks": [],
                        "reranked_chunks": [],
                        "pre_grade_chunks": [],
                        "latency_ms": latency,
                        "route": "structured_error",
                        "grader_scored": None,
                        "effective_query": query if query != stream_original_query else None,
                    },
                )
                return
            chunks = structured.chunks
            yield StreamEvent(type="status", message="Generating answer")
            t1 = time.perf_counter()
            generation = self._generator.generate(
                query,
                chunks,
                model=cfg.generation_model,
                vision_model=cfg.vision_model,
                fusion_model=cfg.fusion_model,
                system_prompt=cfg.system_prompt,
                history=_history_payload(cfg),
                **cfg.sampling_kwargs(),
            )
            latency.update(generation.latency_ms)
            latency["generate"] = int((time.perf_counter() - t1) * 1000)
            latency["total"] = int((time.perf_counter() - total_start) * 1000)
            answer = generation.answer or NO_SOURCES_ANSWER
            yield StreamEvent(type="token", content=answer)
            yield StreamEvent(
                type="done",
                metadata={
                    "answer": answer,
                    "sources": [
                        {
                            "source_locator": chunk.source_locator,
                            "chunk_index": chunk.chunk_index,
                            "rerank_score": chunk.rerank_score,
                        }
                        for chunk in chunks
                    ],
                    "retrieved_chunks": [chunk.model_dump() for chunk in chunks],
                    "reranked_chunks": [chunk.model_dump() for chunk in chunks],
                    "pre_grade_chunks": [chunk.model_dump() for chunk in chunks],
                    "latency_ms": latency,
                    "route": "structured",
                    "grader_scored": None,
                    "effective_query": query if query != stream_original_query else None,
                },
            )
            return

        adaptive_route: str | None = None
        if cfg.strategy == KpStrategy.ADAPTIVE:
            yield StreamEvent(type="status", message="Choosing the retrieval route")
            adaptive_route = self._adaptive_route(query, cfg, latency)
            if adaptive_route == NO_RETRIEVAL:
                yield StreamEvent(type="status", message="Answering directly")
                t0 = time.perf_counter()
                direct = self._generator.answer_direct(
                    query,
                    model=cfg.generation_model,
                    history=_history_payload(cfg),
                    **cfg.sampling_kwargs(),
                )
                latency.update(direct.latency_ms)
                latency["generate"] = direct.latency_ms.get("generate_total", 0)
                latency["total"] = int((time.perf_counter() - total_start) * 1000)
                yield StreamEvent(type="token", content=direct.answer)
                yield StreamEvent(
                    type="done",
                    metadata={
                        "answer": direct.answer,
                        "sources": [],
                        "retrieved_chunks": [],
                        "reranked_chunks": [],
                        "pre_grade_chunks": [],
                        "latency_ms": latency,
                        "route": NO_RETRIEVAL,
                        "grader_scored": None,
                        "effective_query": query if query != stream_original_query else None,
                    },
                )
                return

        yield StreamEvent(type="status", message="Retrieving context")

        adaptive_multi = (
            adaptive_route == MULTI_STEP and self._adaptive_rounds(cfg) > 1
        )
        if adaptive_multi:
            retrieved, reranked, pre_grade, _ = self._adaptive_collect(
                query,
                cfg,
                source_type,
                source_id,
                latency,
                chunk_filter,
                self._adaptive_rounds(cfg),
            )
            graded, grader_scored = reranked, None
        else:
            t0 = time.perf_counter()
            retrieved = self.retrieve(
                query,
                config=cfg,
                source_type=source_type,
                source_id=source_id,
            )
            latency["retrieve"] = int((time.perf_counter() - t0) * 1000)

            reranker = self.with_reranker(cfg.rerank_enabled, cfg.rerank_model)
            t0 = time.perf_counter()
            reranked = reranker.rerank(query, retrieved, cfg.effective_top_k())
            latency["rerank"] = int((time.perf_counter() - t0) * 1000)

            if chunk_filter is not None:
                # The retrieval-phase guardrails run here: after the rerank, before the model reads
                # the passages, so the answer is built from the text the guardrails allow.
                reranked = chunk_filter(reranked)

            pre_grade = reranked
            graded, grader_scored = self._grade_passages(query, reranked, cfg, latency)
        if graded is None:
            latency["total"] = int((time.perf_counter() - total_start) * 1000)
            yield StreamEvent(
                type="done",
                metadata={
                    "answer": NO_RELEVANT_PASSAGES_ANSWER,
                    "sources": [],
                    "retrieved_chunks": [chunk.model_dump() for chunk in retrieved],
                    "reranked_chunks": [],
                    "pre_grade_chunks": [chunk.model_dump() for chunk in pre_grade],
                    "latency_ms": latency,
                    "route": "abstained",
                    "grader_scored": grader_scored,
                    "effective_query": query if query != stream_original_query else None,
                },
            )
            return
        reranked = graded
        t0 = time.perf_counter()
        reranked = hydrate_image_chunks(self._settings, reranked)
        latency["images"] = int((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        stream_grounding_verdict: bool | None = None
        stream_revised = False
        if cfg.strategy == KpStrategy.SELF_RAG:
            # The grounding check needs the finished draft, so this pattern cannot
            # emit tokens as they are produced: it would have nothing to retract
            # with if the check failed. It writes the answer first, revises it if
            # needed, then emits it in one piece.
            yield StreamEvent(type="status", message="Checking the answer against the passages")
            generation = self._generator.generate(
                query,
                reranked,
                model=cfg.generation_model,
                vision_model=cfg.vision_model,
                fusion_model=cfg.fusion_model,
                system_prompt=cfg.system_prompt,
                history=_history_payload(cfg),
                **cfg.sampling_kwargs(),
            )
            latency.update(generation.latency_ms)
            answer, grounding_verdict, revised = self._review_answer(
                query, generation.answer, reranked, cfg, latency
            )
            stream_grounding_verdict = grounding_verdict
            stream_revised = revised
            yield StreamEvent(type="token", content=answer)
        else:
            yield StreamEvent(type="status", message="Generating answer")
            parts: list[str] = []
            for delta in self._generator.generate_stream(
                query,
                reranked,
                model=cfg.generation_model,
                vision_model=cfg.vision_model,
                fusion_model=cfg.fusion_model,
                system_prompt=cfg.system_prompt,
                history=_history_payload(cfg),
                **cfg.sampling_kwargs(),
            ):
                parts.append(delta)
                yield StreamEvent(type="token", content=delta)
            answer = "".join(parts)

        latency["generate"] = int((time.perf_counter() - t0) * 1000)
        latency["total"] = int((time.perf_counter() - total_start) * 1000)

        yield StreamEvent(
            type="done",
            metadata={
                "answer": answer
                or (NO_SOURCES_ANSWER if not reranked else EMPTY_ANSWER),
                "sources": [
                    {
                        "source_locator": chunk.source_locator,
                        "chunk_index": chunk.chunk_index,
                        "rerank_score": chunk.rerank_score,
                    }
                    for chunk in reranked
                ],
                "retrieved_chunks": [chunk.model_dump() for chunk in retrieved],
                "reranked_chunks": [chunk.model_dump() for chunk in reranked],
                "pre_grade_chunks": [chunk.model_dump() for chunk in pre_grade],
                "latency_ms": latency,
                "route": MULTI_STEP if adaptive_multi else "normal",
                "grader_scored": grader_scored,
                "grounding_verdict": stream_grounding_verdict,
                "revised": stream_revised,
                "effective_query": query if query != stream_original_query else None,
            },
        )

    def generate(
        self,
        query: str,
        *,
        config: PipelineConfig | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
    ) -> ChatResult:
        return self.chat(
            query,
            config=config,
            source_type=source_type,
            source_id=source_id,
        )
