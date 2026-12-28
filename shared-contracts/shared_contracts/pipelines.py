from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# Measured against the LiteLLM proxy on 2026-12-28:
# - collab-embeddinggemma-2 accepts up to 256 inputs per request; 257 returned
#   503 "GPU queue is full".
# - collab/Nemotron-3.5-Rerank-1B-BF16 accepts up to 256 documents per request;
#   257 returned the same 503.
# Sixteen concurrent single embedding calls, eight concurrent 64-input embedding
# batches, and sixteen concurrent 20-document rerank calls all returned 200;
# concurrency raises latency, so keep batches bounded and do not fan out
# unbounded parallel requests.
MAX_EMBEDDING_BATCH = 256
MAX_RETRIEVAL_COUNT = 256
MAX_RERANK_COUNT = 256


def retrieval_counts_error(
    retrieve_limit: int, rerank_enabled: bool, rerank_top_k: int
) -> str | None:
    """The first invalid retrieval/rerank count, or None when the pair is valid."""
    if not 1 <= retrieve_limit <= MAX_RETRIEVAL_COUNT:
        return f"Retrieval count must be between 1 and {MAX_RETRIEVAL_COUNT}."
    if not 1 <= rerank_top_k <= MAX_RERANK_COUNT:
        return f"Rerank count must be between 1 and {MAX_RERANK_COUNT}."
    if rerank_enabled and rerank_top_k > retrieve_limit:
        return "Rerank count cannot exceed retrieval count when reranking is enabled."
    return None


class PipelineDestinationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination_type: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class PipelineKnowledgeProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    status: str | None = None
    chunk_strategy: str = "recursive"
    text_embedding_model: str | None = None
    modality_mode: str = "text"
    image_embedding_model: str | None = None
    destinations: list[PipelineDestinationConfig] = Field(default_factory=list)


class PipelineRuntimeRead(BaseModel):
    """The pipeline payload the retrieval service consumes by slug or id."""

    model_config = ConfigDict(extra="forbid")

    id: str
    knowledge_product_id: str | None = None
    name: str
    slug: str | None = None
    description: str | None = None
    rag_strategy: str
    embedding_model: str | None = None
    sparse_embedding_model: str | None = None
    modality: str | None = None
    directory_names: list[str] = Field(default_factory=list)
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    qdrant_collection: str | None = None
    web_scraper_enabled: bool = False
    scraper_seed_url: str | None = None
    scraper_max_depth: int | None = None
    scraper_max_pages: int | None = None
    scraper_mode: str | None = None
    chat_model: str | None = None
    retrieve_limit: int | None = None
    rerank_enabled: bool | None = None
    rerank_top_k: int | None = None
    rerank_model: str | None = None
    model_settings: dict[str, Any] | None = None
    strategy_config: dict[str, Any] | None = None
    prompt_template_id: str | None = None
    guardrails_config_id: str | None = None
    is_assistant: bool = False
    knowledge_product: PipelineKnowledgeProduct | None = None
    created_at: str | None = None
    updated_at: str | None = None


class PipelineConfigContract(BaseModel):
    id: uuid.UUID | None = None
    name: str = "Default RAG Pipeline"
    description: str | None = None
    retrieval_mode: str = "hybrid"
    retrieve_limit: int = 10
    collection: str = "knowledge_qdrant_collection"
    embedding_model: str = "BAAI/bge-large-en-v1.5"
    reranker_enabled: bool = True
    reranker_model: str = "cohere/rerank-english-v3.0"
    top_n_rerank: int = 5
    generator_model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 1024


class RAGTraceContract(BaseModel):
    trace_id: uuid.UUID
    session_id: uuid.UUID
    message_id: uuid.UUID
    query: str
    answer: str
    retrieval_latency_ms: float
    rerank_latency_ms: float
    generation_latency_ms: float
    total_latency_ms: float
    sources_retrieved_count: int
    faithfulness_score: float | None = None
    answer_relevancy_score: float | None = None
    created_at: datetime
