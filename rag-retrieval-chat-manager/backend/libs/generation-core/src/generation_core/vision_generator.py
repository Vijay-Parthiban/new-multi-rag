from __future__ import annotations

import logging
from typing import Any

from openai import OpenAI
from generation_core.prompt_builder import NO_SOURCES_ANSWER
from rag_shared.chunk_utils import image_data_uri, passage_text_for_chunk
from rag_shared.types import RerankedChunk

logger = logging.getLogger(__name__)

# Reasoning vision models spend completion tokens on hidden reasoning before
# emitting the visible answer. A low visible-answer budget can finish with
# ``finish_reason == "length"`` and no content at all.
_MIN_VISION_RETRY_TOKENS = 4096
_MAX_VISION_TOKENS = 32768


def _reasoning_tokens(response: Any) -> int:
    usage = getattr(response, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    value = getattr(details, "reasoning_tokens", None)
    return value if isinstance(value, int) else 0


class VisionGenerator:
    """Vision LLM via LiteLLM proxy. Uses image data URIs already stored on Qdrant chunks."""

    def __init__(self, *, base_url: str, api_key: str, model: str) -> None:
        self._client = OpenAI(base_url=base_url.rstrip("/"), api_key=api_key)
        self._default_model = model

    def generate(
        self,
        query: str,
        chunks: list[RerankedChunk],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        if not chunks:
            return NO_SOURCES_ANSWER

        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    "Answer the question using ONLY the screenshot context below. "
                    "Describe only what is visible or inferable from the images. "
                    "If no images are provided or they do not contain information "
                    "relevant to the question, say clearly that you could not find "
                    "relevant sources to answer the question. Do not guess.\n\n"
                    f"Question: {query}"
                ),
            }
        ]

        image_count = 0
        for index, chunk in enumerate(chunks, start=1):
            if image_count >= 3:
                logger.info("reached_image_limit limit=3 chunks=%d", len(chunks))
                break

            data_uri = image_data_uri(chunk)
            if not data_uri:
                logger.warning("skipping_image_chunk_without_uri chunk_id=%s", chunk.id)
                continue

            image_count += 1
            locator = chunk.source_locator or "unknown"
            caption = passage_text_for_chunk(chunk)
            content.append({"type": "text", "text": f"[Image {index}] Source: {locator}\n{caption}"})
            content.append({"type": "image_url", "image_url": {"url": data_uri}})

        if image_count == 0:
            return NO_SOURCES_ANSWER

        model_name = model or self._default_model
        response = self._client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": content}],
            max_tokens=max_tokens,
            temperature=temperature,
        )
        choice = response.choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        reasoning_tokens = _reasoning_tokens(response)
        text = choice.message.content or ""

        if (
            finish_reason == "length"
            and (not text.strip() or reasoning_tokens > 0)
            and max_tokens < _MAX_VISION_TOKENS
        ):
            retry_tokens = min(max(max_tokens * 2, _MIN_VISION_RETRY_TOKENS), _MAX_VISION_TOKENS)
            logger.warning(
                "vision_completion_truncated model=%s finish_reason=%s max_tokens=%s "
                "reasoning_tokens=%s retrying_with=%s",
                model_name,
                finish_reason,
                max_tokens,
                reasoning_tokens,
                retry_tokens,
            )
            response = self._client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": content}],
                max_tokens=retry_tokens,
                temperature=temperature,
            )
            choice = response.choices[0]
            finish_reason = getattr(choice, "finish_reason", None)
            reasoning_tokens = _reasoning_tokens(response)
            text = choice.message.content or ""

        if not text.strip():
            logger.warning(
                "vision_generate_empty model=%s finish_reason=%s max_tokens=%s reasoning_tokens=%s",
                model_name,
                finish_reason,
                max_tokens,
                reasoning_tokens,
            )
        logger.info(
            "vision_generate_completed model=%s images=%d finish_reason=%s",
            model_name,
            len(chunks),
            finish_reason,
        )
        return text
