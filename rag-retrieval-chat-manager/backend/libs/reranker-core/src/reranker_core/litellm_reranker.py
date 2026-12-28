from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from openai import OpenAI
from rag_shared.chunk_utils import image_data_uri, is_image_chunk, passage_text_for_chunk
from rag_shared.config import Settings
from rag_shared.types import RetrievedChunk, RerankedChunk

from reranker_core.noop import NoopReranker

logger = logging.getLogger(__name__)

DEFAULT_RERANKER_MODEL = "nvidia-rerank"

# Probe result on the live collab/Nemotron-3.5-Rerank-1B-BF16 endpoint:
# 256 documents returned 200; 257 returned 503 "GPU queue is full".
_MAX_RERANK_DOCUMENTS = 256


def is_vl_rerank_model(model_name: str) -> bool:
    lowered = model_name.lower()
    return (
        "nvidia-rerank" in lowered
        or "nemotron" in lowered
        or "rerank-vl" in lowered
    )


def supports_upstream_top_n(model_name: str) -> bool:
    """Whether the proxy's rerank route accepts top_n upstream.

    NVIDIA NIM rerank models score all documents and reject top_n/top_k upstream.
    The hosted-vLLM collab reranker accepts top_n even though it also accepts
    multimodal document objects.
    """
    lowered = model_name.lower()
    if lowered.startswith("collab/") or "hosted_vllm" in lowered:
        return True
    return not is_vl_rerank_model(model_name)


def build_rerank_request_body(
    *,
    model_name: str,
    query: str,
    documents: list[str | dict[str, str]],
    top_k: int,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model_name,
        "query": query,
        "documents": documents,
    }
    if supports_upstream_top_n(model_name):
        body["top_n"] = top_k
    return body


def _image_source_label(chunk: RetrievedChunk, caption: str) -> str:
    locator = str(getattr(chunk, "source_locator", None) or "").replace("\\", "/").strip()
    name = locator.rsplit("/", 1)[-1] if locator else ""
    parts: list[str] = []
    if name:
        parts.append(f"source: {name}")
    meta = getattr(chunk, "metadata", None) or {}
    for key in ("page_index", "page_number", "page", "page_num", "page_label"):
        value = meta.get(key)
        if value in (None, ""):
            continue
        try:
            page = int(value)
        except (TypeError, ValueError):
            continue
        if key == "page_index":
            page += 1
        parts.append(f"page: {page}")
        break
    return f"[{'; '.join(parts)}]\n{caption}" if parts else caption


def build_rerank_documents(
    chunks: list[RetrievedChunk],
    *,
    vl: bool,
) -> list[str | dict[str, str]]:
    documents: list[str | dict[str, str]] = []
    for chunk in chunks:
        if is_image_chunk(chunk):
            caption = _image_source_label(chunk, passage_text_for_chunk(chunk))
            data_uri = image_data_uri(chunk) if vl else None
            if data_uri:
                # Page images stay in MinIO until generation; sending full-page
                # bytes here made the rerank request tens of megabytes and stalled it.
                documents.append({"text": caption, "image": data_uri})
            else:
                documents.append(caption)
        elif vl:
            documents.append({"text": chunk.content})
        else:
            documents.append(chunk.content)
    return documents


@lru_cache(maxsize=16)
def _openai_client_for(base_url: str, api_key: str, client_cls: Any) -> Any:
    return client_cls(base_url=base_url, api_key=api_key)


def _openai_client(base_url: str, api_key: str) -> OpenAI:
    return _openai_client_for(base_url, api_key, OpenAI)


class LiteLLMReranker:
    """Rerank via LiteLLM proxy POST /v1/rerank (model alias e.g. nvidia-rerank)."""

    def __init__(
        self,
        settings: Settings,
        model_name: str = DEFAULT_RERANKER_MODEL,
    ) -> None:
        self.model_name = model_name
        self._vl = is_vl_rerank_model(model_name)
        self._client = _openai_client(
            settings.litellm_base_url.rstrip("/"),
            settings.openai_api_key,
        )

    def rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int,
    ) -> list[RerankedChunk]:
        if not chunks:
            return []

        scored: list[tuple[RetrievedChunk, float]] = []
        batches = [
            chunks[start : start + _MAX_RERANK_DOCUMENTS]
            for start in range(0, len(chunks), _MAX_RERANK_DOCUMENTS)
        ]
        for batch in batches:
            documents = build_rerank_documents(batch, vl=self._vl)
            response = self._client.post(
                path="/v1/rerank",
                body=build_rerank_request_body(
                    model_name=self.model_name,
                    query=query,
                    documents=documents,
                    # A batch may be shorter than top_k. The proxy returns every
                    # document in that case; asking for more than the batch may
                    # be rejected by the upstream.
                    top_k=min(top_k, len(batch)),
                ),
                cast_to=object,
            )
            scores = self._parse_scores(response, len(batch))
            scored.extend(zip(batch, scores, strict=True))

        ranked = sorted(scored, key=lambda pair: pair[1], reverse=True)[:top_k]

        logger.info(
            "rerank_completed model=%s vl=%s chunks=%d batches=%d top_k=%d",
            self.model_name,
            self._vl,
            len(chunks),
            len(batches),
            top_k,
        )
        results: list[RerankedChunk] = []
        for chunk, score in ranked:
            payload = chunk.model_dump()
            payload.pop("rerank_score", None)
            results.append(RerankedChunk(**payload, rerank_score=float(score)))
        return results

    @staticmethod
    def _parse_scores(response_body: Any, count: int) -> list[float]:
        """Extract per-document relevance scores from the LiteLLM rerank response."""
        # Upstream top_n returns only the winning documents. Unreturned documents
        # must sort below every returned score, including negative logits; a 0.0
        # placeholder would rank them above negative relevance scores.
        missing = float("-inf")

        def indexed(items: list[Any]) -> list[float] | None:
            scores = [missing] * count
            found = False
            for item in items:
                if not isinstance(item, dict):
                    continue
                index = item.get("index", item.get("corpus_id"))
                score = item.get(
                    "logit",
                    item.get("relevance_score", item.get("score")),
                )
                if index is not None and score is not None:
                    idx = int(index)
                    if 0 <= idx < count:
                        scores[idx] = float(score)
                        found = True
            return scores if found else None

        if isinstance(response_body, dict):
            # NVIDIA: {"rankings": [{"index": 0, "logit": 0.9}, ...]}
            rankings = response_body.get("rankings")
            if isinstance(rankings, list) and rankings:
                parsed = indexed(rankings)
                if parsed is not None:
                    return parsed

            # Cohere-compatible: {"results": [{"index": 0, "relevance_score": 0.9}, ...]}
            results = response_body.get("results") or response_body.get("data")
            if isinstance(results, list) and results:
                parsed = indexed(results)
                if parsed is not None:
                    return parsed

            if isinstance(response_body.get("scores"), list):
                raw = [float(s) for s in response_body["scores"]]
                if len(raw) == count:
                    return raw

        if isinstance(response_body, list):
            if response_body and isinstance(response_body[0], dict):
                parsed = indexed(response_body)
                if parsed is not None:
                    return parsed
            return [float(s) for s in response_body]

        raise ValueError(f"Unexpected rerank response shape: {response_body!r}")


def build_reranker(settings: Settings, *, enabled: bool, model: str | None = None):
    """Return LiteLLM reranker or noop pass-through when disabled."""
    if not enabled:
        return NoopReranker()

    return LiteLLMReranker(settings, model_name=model or settings.reranker_model)
