"""Adaptive RAG execution through the real pipeline orchestration."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rag_core.pipeline import RAGPipeline
from rag_core.schemas import PipelineConfig
from rag_shared.config import Settings
from rag_shared.types import KpStrategy, RerankedChunk, RetrievedChunk
from rag_core.adaptive import MULTI_STEP, NO_RETRIEVAL


def _chunk(identifier: str, content: str) -> RetrievedChunk:
    return RetrievedChunk(
        id=identifier,
        content=content,
        source_type="file_ingest",
        source_id="source",
        source_locator=f"{identifier}.pdf",
        chunk_index=0,
        chunk_type="text",
        retrieval_score=0.9,
    )


class _Retriever:
    def __init__(self, responses: list[list[RetrievedChunk]]) -> None:
        self.responses = list(responses)
        self.queries: list[str] = []

    def retrieve(self, query: str, **_: object) -> list[RetrievedChunk]:
        self.queries.append(query)
        return self.responses.pop(0) if self.responses else []


class _Reranker:
    def rerank(self, query: str, chunks: list, top_k: int) -> list:
        return [
            RerankedChunk(**{**chunk.model_dump(), "rerank_score": 0.8})
            for chunk in list(chunks)[:top_k]
        ]


class _Generator:
    def __init__(self) -> None:
        self.direct_calls: list[str] = []
        self.generate_calls: list[tuple[str, list]] = []

    def answer_direct(self, query: str, **_: object) -> SimpleNamespace:
        self.direct_calls.append(query)
        return SimpleNamespace(
            answer="Hello — I can help directly.",
            text_answer="Hello — I can help directly.",
            vision_answer=None,
            latency_ms={"generate_total": 3},
        )

    def generate(self, query: str, chunks: list, **_: object) -> SimpleNamespace:
        self.generate_calls.append((query, chunks))
        return SimpleNamespace(
            answer="Combined answer",
            text_answer="Combined answer",
            vision_answer=None,
            text_chunk_count=len(chunks),
            image_chunk_count=0,
            latency_ms={"generate_total": 5},
        )


def test_adaptive_no_retrieval_answers_directly() -> None:
    retriever = _Retriever([[ _chunk("a", "should not be read") ]])
    generator = _Generator()
    pipeline = RAGPipeline(Settings(), retriever=retriever, generator=generator)
    pipeline.with_reranker = lambda *_, **__: _Reranker()

    with patch("rag_core.pipeline.classify_query", return_value=NO_RETRIEVAL):
        result = pipeline.chat(
            "Hello",
            config=PipelineConfig(strategy=KpStrategy.ADAPTIVE),
        )

    assert result.route == NO_RETRIEVAL
    assert result.answer == "Hello — I can help directly."
    assert retriever.queries == []
    assert generator.direct_calls == ["Hello"]
    assert result.reranked_chunks == []
    assert result.adaptive_route == NO_RETRIEVAL
    assert result.adaptive_queries == []
    assert result.adaptive_rounds == 0


def test_strategy_config_reaches_relevance_grader() -> None:
    pipeline = RAGPipeline(Settings(), retriever=_Retriever([]), generator=_Generator())
    with patch(
        "rag_core.pipeline.grade_relevance",
        return_value=SimpleNamespace(kept=[], scored=True),
    ) as grade:
        pipeline._grade_passages(
            "query",
            [SimpleNamespace(content="passage")],
            PipelineConfig(
                strategy=KpStrategy.CORRECTIVE,
                strategy_config={"relevance_threshold": 0.8},
            ),
            {},
        )
    assert grade.call_args.kwargs["threshold"] == 0.8


def test_self_rag_revision_budget_comes_from_strategy_config() -> None:
    generator = _Generator()
    generator.generate = MagicMock(
        return_value=SimpleNamespace(answer="revised", latency_ms={})
    )
    pipeline = RAGPipeline(Settings(), retriever=_Retriever([]), generator=generator)
    with patch("rag_core.pipeline.answer_is_grounded", return_value=False):
        answer, verdict, revised = pipeline._review_answer(
            "query",
            "initial",
            [SimpleNamespace(content="passage")],
            PipelineConfig(
                strategy=KpStrategy.SELF_RAG,
                strategy_config={"self_rag_max_revisions": 2},
            ),
            {},
        )
    assert answer == "revised"
    assert verdict is False
    assert revised is True
    assert generator.generate.call_count == 2


def test_adaptive_multi_step_runs_followup_retrieval_and_merges_chunks() -> None:
    first = _chunk("a", "first passage")
    second = _chunk("b", "second passage")
    retriever = _Retriever([[first], [second]])
    generator = _Generator()
    pipeline = RAGPipeline(Settings(), retriever=retriever, generator=generator)
    pipeline.with_reranker = lambda *_, **__: _Reranker()

    with (
        patch("rag_core.pipeline.classify_query", return_value=MULTI_STEP),
        patch("rag_core.pipeline.followup_query", return_value="second query"),
    ):
        result = pipeline.chat(
            "Compare both passages",
            config=PipelineConfig(
                strategy=KpStrategy.ADAPTIVE,
                top_k=5,
                strategy_config={"adaptive_max_retrieval_rounds": 2},
            ),
        )

    assert result.route == MULTI_STEP
    assert retriever.queries == ["Compare both passages", "second query"]
    assert [chunk.id for chunk in result.reranked_chunks] == ["a", "b"]
    assert generator.generate_calls
    assert "retrieve_round_2" in result.latency_ms
    assert result.adaptive_route == MULTI_STEP
    assert result.adaptive_queries == ["Compare both passages", "second query"]
    assert result.adaptive_rounds == 2
