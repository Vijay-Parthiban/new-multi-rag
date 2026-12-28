from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from shared_contracts.pipelines import MAX_RERANK_COUNT, MAX_RETRIEVAL_COUNT

from rag_shared.types import KpStores, RerankedChunk, RetrievedChunk, SearchMode


class SessionTurn(BaseModel):
    """One remembered turn of a session. Only the text is kept."""

    role: Literal["user", "assistant"]
    content: str


class ModelSettings(BaseModel):
    """Sampling settings for the model call.

    Every field is optional and unset means "use the value below me in the
    chain". Nothing here defaults to a real number, because a request that
    carried defaults would silently mask the pipeline it belongs to. The chain
    is request override -> pipeline settings -> service Settings.

    ``top_k`` here is the sampler's cutoff, and is a different thing from
    ``PipelineConfig.top_k``, which is how many reranked chunks reach the prompt.
    Many providers, OpenAI included, ignore a sampler top_k.
    """

    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    top_k: int | None = Field(default=None, ge=0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)


class StrategyConfig(BaseModel):
    """Strategy-specific knobs saved on a pipeline.

    Retrieval settings remain separate. These values cover the reasoning and
    adaptive patterns: the relevance threshold used by self_rag/corrective, the
    revision budget for self_rag, and the Adaptive RAG router/round settings.
    """

    relevance_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    self_rag_max_revisions: int | None = Field(default=None, ge=1, le=3)
    adaptive_max_retrieval_rounds: int | None = Field(default=None, ge=1, le=4)
    adaptive_allow_direct_answer: bool | None = None
    adaptive_router_model: str | None = Field(default=None, max_length=128)


class PipelineConfig(BaseModel):
    retrieval_mode: SearchMode = SearchMode.HYBRID
    retrieve_limit: int = Field(default=20, ge=1, le=MAX_RETRIEVAL_COUNT)
    rerank_enabled: bool = True
    rerank_model: str | None = None
    top_k: int = Field(default=5, ge=1, le=MAX_RERANK_COUNT)
    generation_model: str | None = None
    vision_model: str | None = None
    fusion_model: str | None = None
    collection: str | None = None
    embedding_model: str | None = None
    sparse_embedding_model: str | None = None
    system_prompt: str | None = None
    # Set by an assistant pipeline. A request that leaves them unset runs the
    # legacy scrape-collection path.
    strategy: str | None = None
    stores: KpStores | None = None
    # Earlier turns of this session, replayed ahead of the context message. Loaded
    # from the session memory, never from the request body: a caller that could
    # post its own history would bypass the session the pipeline owns.
    history: list[SessionTurn] = Field(default_factory=list)
    # Sampling settings for the answering call. Unset means the service
    # defaults in Settings apply, which is how every pipeline behaved before
    # this field existed.
    model_settings: ModelSettings | None = None
    # Strategy-specific settings (relevance threshold, self-reflection revisions,
    # Adaptive RAG routing and retrieval rounds).
    strategy_config: StrategyConfig | None = None

    def effective_top_k(self) -> int:
        """How many chunks reach the answering model.

        A reranker returns its best ``top_k``. With reranking off, nothing reorders
        or discards what the search returned, so the whole retrieval reaches the
        model and ``top_k`` selects nothing. The configured counts decide for every
        strategy, including image vision, and a rerank count cannot exceed the
        retrieval count that produced the candidates.
        """
        limit = self.top_k if self.rerank_enabled else self.retrieve_limit
        return min(limit, self.retrieve_limit)

    def sampling_kwargs(self) -> dict[str, float | int | None]:
        """Sampling arguments for the answering call, ready to unpack.

        The generator falls back to Settings for any value left as None, so an
        unset field keeps the previous behaviour instead of forcing a value.
        """
        settings = self.model_settings or ModelSettings()
        return {
            "max_tokens": settings.max_tokens,
            "temperature": settings.temperature,
            "top_p": settings.top_p,
            "top_k": settings.top_k,
        }


class PipelineRequest(BaseModel):
    """Shared query-only request for retrieve → rerank → generate steps."""

    query: str = Field(..., description="The user question or search text.")
    source_type: str | None = Field(default=None, description="Optional source_type filter.")
    source_id: str | None = Field(default=None, description="Optional scrape/ingest job id filter.")
    retrieval_mode: SearchMode = SearchMode.HYBRID
    retrieve_limit: int = Field(default=20, ge=1, le=MAX_RETRIEVAL_COUNT)
    rerank_enabled: bool = True
    rerank_model: str | None = Field(default=None, description="Optional LiteLLM rerank model.")
    top_k: int = Field(default=5, ge=1, le=MAX_RERANK_COUNT)
    generation_model: str | None = Field(default=None, description="Optional LiteLLM text chat model.")
    vision_model: str | None = Field(default=None, description="Optional vision LLM for image chunks.")
    fusion_model: str | None = Field(default=None, description="Optional LLM to merge text and vision answers.")
    collection: str | None = Field(default=None, description="Optional collection override.")
    embedding_model: str | None = Field(default=None, description="Optional dense embedding model override.")
    sparse_embedding_model: str | None = Field(default=None, description="Optional sparse embedding model override.")
    system_prompt: str | None = Field(
        default=None, description="Optional system message that replaces the built-in RAG prompt."
    )
    strategy: str | None = Field(
        default=None,
        description=(
        "Optional knowledge-product strategy: vector, lexical or hybrid to pick "
        "a store, or self_rag, corrective or adaptive for a reasoning pattern."
        ),
    )
    stores: KpStores | None = Field(
        default=None, description="Optional knowledge-product store names the strategy reads."
    )
    model_settings: ModelSettings | None = Field(
        default=None, description="Optional sampling settings that override the pipeline's."
    )
    strategy_config: StrategyConfig | None = None

    def to_config(self) -> PipelineConfig:
        return PipelineConfig(
            retrieval_mode=self.retrieval_mode,
            retrieve_limit=self.retrieve_limit,
            rerank_enabled=self.rerank_enabled,
            rerank_model=self.rerank_model,
            top_k=self.top_k,
            generation_model=self.generation_model,
            vision_model=self.vision_model,
            fusion_model=self.fusion_model,
            collection=self.collection,
            embedding_model=self.embedding_model,
            sparse_embedding_model=self.sparse_embedding_model,
            system_prompt=self.system_prompt,
            strategy=self.strategy,
            stores=self.stores,
            model_settings=self.model_settings,
            strategy_config=self.strategy_config,
        )


class RerankResult(BaseModel):
    retrieved_chunks: list[RetrievedChunk]
    reranked_chunks: list[RerankedChunk]
    latency_ms: dict[str, int] = Field(default_factory=dict)


class StreamEvent(BaseModel):
    """One server-sent event from a streaming chat turn."""

    type: str  # "status" | "token" | "done" | "error"
    message: str | None = None
    content: str | None = None
    metadata: dict | None = None


class ChatResult(BaseModel):
    answer: str
    retrieved_chunks: list[RetrievedChunk]
    reranked_chunks: list[RerankedChunk]
    latency_ms: dict[str, int] = Field(default_factory=dict)
    text_answer: str | None = None
    vision_answer: str | None = None
    text_chunk_count: int = 0
    image_chunk_count: int = 0
    # The standalone question a session turn was rewritten into, or None when the
    # turn had no history and the question was searched as written.
    effective_query: str | None = None
    # The strategy that produced this turn, when the caller supplied one. Evaluation
    # uses it to add grader/grounding metrics without depending on the HTTP route.
    strategy: str | None = None
    # Chunks after retrieval/rerank (and any retrieval guardrail) but before an
    # agentic relevance grader drops passages. Plain retrieval strategies leave this
    # equal to reranked_chunks.
    pre_grade_chunks: list[RerankedChunk] = Field(default_factory=list)
    # "normal" or "abstained" for the reasoning-pattern branch.
    route: str = "normal"
    # None when the strategy did not grade; True when the grader scored; False when
    # the grader failed open and kept every passage.
    grader_scored: bool | None = None
    # Self-reflective grounding verdict: True grounded, False ungrounded, None when
    # the check did not run or could not produce a verdict.
    grounding_verdict: bool | None = None
    revised: bool = False
    # Adaptive routing diagnostics, exposed for offline strategy metrics.
    adaptive_route: str | None = None
    adaptive_queries: list[str] = Field(default_factory=list)
    adaptive_rounds: int = 0
    # Structured RAG read-only SQL diagnostics, exposed for offline strategy metrics.
    structured_sql: str | None = None
    structured_rows: list[Any] = Field(default_factory=list)
    structured_columns: list[str] = Field(default_factory=list)
    structured_tables: list[str] = Field(default_factory=list)
    structured_error: str | None = None
