from __future__ import annotations

import logging
import time
from collections.abc import Iterator

from openai import OpenAI
from rag_shared.chunk_utils import image_data_uri, split_chunks
from rag_shared.config import Settings
from rag_shared.genai import llm_span
from rag_shared.metrics import record_genai_tokens, record_llm_error
from rag_shared.types import RerankedChunk

from generation_core.prompt_builder import (
    EMPTY_ANSWER,
    NO_SOURCES_ANSWER,
    build_direct_prompt,
    build_fusion_prompt,
    build_query_rewrite_prompt,
    build_rag_prompt,
)
from generation_core.result import GenerationResult
from generation_core.vision_generator import VisionGenerator

logger = logging.getLogger(__name__)

# A rewrite that runs away from the question is worse than no rewrite, because
# retrieval is then searching for something the user never asked. Four times the
# question, plus slack for the resolved references, is the ceiling.
_REWRITE_GROWTH_FACTOR = 4
_REWRITE_SLACK_CHARS = 80

# One question, one line. Reasoning models spend part of this budget before the
# rewrite text, so a tight cap truncates the rewrite and corrupts retrieval.
_REWRITE_MAX_TOKENS = 1024

_DEFAULT_CHAT_MODEL = "og-muse-ember-1.1"
_LEGACY_CHAT_MODELS = {
    "og-hy4-flash",
    "relation_extraction",
    "Gpt-oss-20b",
    "Gpt-oss-120b",
}


def _resolve_chat_model(model: str | None) -> str:
    name = str(model or "").strip()
    return _DEFAULT_CHAT_MODEL if not name or name in _LEGACY_CHAT_MODELS else name


def _model_candidates(model: str) -> tuple[str, ...]:
    return (_resolve_chat_model(model),)


class Generator:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = OpenAI(
            base_url=settings.litellm_base_url,
            api_key=settings.openai_api_key,
        )
        self._vision = VisionGenerator(
            base_url=settings.litellm_base_url,
            api_key=settings.openai_api_key,
            model=settings.vision_model,
        )

    def _sampling(
        self,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
    ) -> dict[str, float | int]:
        """Sampling arguments for one model call.

        An argument left as None falls back to Settings, so a caller that
        supplies nothing keeps the previous behaviour. ``top_p`` and ``top_k``
        are only sent when set: ``top_k`` is not an OpenAI parameter, and many
        OpenAI-compatible providers reject an unknown field.
        """
        params: dict[str, float | int] = {
            "max_tokens": max_tokens or self._settings.chat_max_tokens,
            "temperature": (
                temperature if temperature is not None else self._settings.chat_temperature
            ),
        }
        if top_p is not None:
            params["top_p"] = top_p
        if top_k:
            params["top_k"] = top_k
        return params

    def rewrite_query(
        self,
        question: str,
        history: list[dict[str, str]],
        *,
        model: str | None = None,
    ) -> str:
        """Turn a follow-up into a standalone question for retrieval.

        Returns the original question whenever the rewrite cannot be trusted:
        no history, a call failure, an empty reply, or a reply that grew so far
        past the question that it is answering rather than rewriting. Retrieval
        quality depends on this, so a bad rewrite is worse than none.
        """
        if not history:
            return question
        try:
            response = self._client.chat.completions.create(
                model=_resolve_chat_model(model or self._settings.chat_model),
                messages=build_query_rewrite_prompt(question, history),
                max_tokens=_REWRITE_MAX_TOKENS,
                temperature=0.0,
            )
        except Exception as exc:  # noqa: BLE001 - a rewrite must not fail the turn
            logger.warning("query rewrite call failed error=%s", exc)
            return question

        choice = response.choices[0]
        raw = (choice.message.content or "").strip()
        if not raw:
            return question
        if getattr(choice, "finish_reason", None) == "length":
            logger.warning(
                "query rewrite discarded as truncated question_chars=%s rewritten_chars=%s",
                len(question),
                len(raw),
            )
            return question
        rewritten = raw.splitlines()[0].strip().strip('"').strip("'").strip()
        if not rewritten:
            return question
        if len(rewritten) > len(question) * _REWRITE_GROWTH_FACTOR + _REWRITE_SLACK_CHARS:
            logger.warning(
                "query rewrite discarded as runaway question_chars=%s rewritten_chars=%s",
                len(question),
                len(rewritten),
            )
            return question
        return rewritten

    def _generate_text(
        self,
        query: str,
        chunks: list[RerankedChunk],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        system_prompt: str | None = None,
        history: list[dict[str, str]] | None = None,
        usage: dict[str, int] | None = None,
        direct: bool = False,
    ) -> str:
        messages = (
            build_direct_prompt(query, history=history)
            if direct
            else build_rag_prompt(query, chunks, system_prompt=system_prompt, history=history)
        )
        model_name = _resolve_chat_model(model or self._settings.chat_model)
        # One CLIENT span per completion, on the OTel GenAI conventions, so Grafana's AI
        # Observability panels show model, tokens and latency per call.
        candidates = _model_candidates(model_name)
        with llm_span(
            model=model_name, base_url=self._settings.litellm_base_url
        ) as span:
            response = None
            used_model = model_name
            for candidate in candidates:
                try:
                    response = self._client.chat.completions.create(
                        model=candidate,
                        messages=messages,
                        **self._sampling(
                            max_tokens=max_tokens, temperature=temperature, top_p=top_p, top_k=top_k
                        ),
                    )
                    used_model = candidate
                    break
                except Exception as exc:  # noqa: BLE001 - only rate-limited fast models have fallbacks
                    if candidate == candidates[-1]:
                        raise
                    logger.warning(
                        "chat model failed model=%s error=%s; trying fallback", candidate, exc
                    )
            if response is None:
                raise RuntimeError("No chat model candidate returned a response")
            choice = response.choices[0]
            content = choice.message.content or ""
            response_usage = getattr(response, "usage", None)
            response_model = getattr(response, "model", None)
            if response_model:
                span.set_attribute("gen_ai.response.model", response_model)
            if getattr(choice, "finish_reason", None):
                span.set_attribute("gen_ai.response.finish_reasons", [choice.finish_reason])
            input_tokens = getattr(response_usage, "prompt_tokens", None)
            output_tokens = getattr(response_usage, "completion_tokens", None)
            total_tokens = getattr(response_usage, "total_tokens", None)
            details = getattr(response_usage, "completion_tokens_details", None)
            reasoning_tokens = getattr(details, "reasoning_tokens", None)
            if isinstance(input_tokens, int):
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if isinstance(output_tokens, int):
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
            if isinstance(reasoning_tokens, int):
                span.set_attribute("gen_ai.usage.reasoning.output_tokens", reasoning_tokens)
            record_genai_tokens(
                model=used_model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
            if usage is not None:
                if isinstance(input_tokens, int):
                    usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + input_tokens
                if isinstance(output_tokens, int):
                    usage["completion_tokens"] = usage.get("completion_tokens", 0) + output_tokens
                if isinstance(total_tokens, int):
                    usage["total_tokens"] = usage.get("total_tokens", 0) + total_tokens
            if not content:
                # A reasoning model that spends the whole budget on thinking returns an empty
                # string, which the caller cannot tell apart from "no passages were relevant".
                # Name it in the log so the budget, not retrieval, is the thing that gets fixed.
                record_llm_error(model=model_name, kind="empty_completion")
                logger.warning(
                    "empty completion model=%s finish_reason=%s max_tokens=%s reasoning_tokens=%s",
                    model_name,
                    choice.finish_reason,
                    max_tokens,
                    reasoning_tokens,
                )
        return content

    def _generate_vision(
        self,
        query: str,
        chunks: list[RerankedChunk],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        return self._vision.generate(
            query,
            chunks,
            model=model or self._settings.vision_model,
            max_tokens=max_tokens or self._settings.chat_max_tokens,
            temperature=temperature if temperature is not None else self._settings.chat_temperature,
        )

    def _fuse_answers(
        self,
        query: str,
        *,
        text_answer: str,
        vision_answer: str,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        usage: dict[str, int] | None = None,
    ) -> str:
        messages = build_fusion_prompt(
            query,
            text_answer=text_answer,
            vision_answer=vision_answer,
        )
        response = self._client.chat.completions.create(
            model=_resolve_chat_model(model or self._settings.fusion_model),
            messages=messages,
            **self._sampling(
                max_tokens=max_tokens, temperature=temperature, top_p=top_p, top_k=top_k
            ),
        )
        if usage is not None:
            response_usage = getattr(response, "usage", None)
            input_tokens = getattr(response_usage, "prompt_tokens", None)
            output_tokens = getattr(response_usage, "completion_tokens", None)
            total_tokens = getattr(response_usage, "total_tokens", None)
            if isinstance(input_tokens, int):
                usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + input_tokens
            if isinstance(output_tokens, int):
                usage["completion_tokens"] = usage.get("completion_tokens", 0) + output_tokens
            if isinstance(total_tokens, int):
                usage["total_tokens"] = usage.get("total_tokens", 0) + total_tokens
        return response.choices[0].message.content or ""

    def generate_stream(
        self,
        query: str,
        chunks: list[RerankedChunk],
        *,
        model: str | None = None,
        vision_model: str | None = None,
        fusion_model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        system_prompt: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> Iterator[str]:
        """Yield the answer text in deltas.

        An image result cannot be streamed: it needs the vision pass and the
        fusion pass, and neither reports progress. When image chunks are
        present this falls back to one blocking call and yields the whole
        answer as a single delta, so the caller sees one token event.
        """
        text_chunks, image_chunks = split_chunks(chunks)

        if image_chunks:
            result = self.generate(
                query,
                chunks,
                model=model,
                vision_model=vision_model,
                fusion_model=fusion_model,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                system_prompt=system_prompt,
                history=history,
            )
            if result.answer:
                yield result.answer
            return

        if not text_chunks:
            return

        messages = build_rag_prompt(
            query, text_chunks, system_prompt=system_prompt, history=history
        )
        model_name = _resolve_chat_model(model or self._settings.chat_model)
        candidates = _model_candidates(model_name)
        stream = None
        first = None
        iterator = None
        for candidate in candidates:
            try:
                stream = self._client.chat.completions.create(
                    model=candidate,
                    messages=messages,
                    **self._sampling(
                        max_tokens=max_tokens, temperature=temperature, top_p=top_p, top_k=top_k
                    ),
                    stream=True,
                )
                iterator = iter(stream)
                first = next(iterator, None)
                break
            except Exception as exc:  # noqa: BLE001 - only rate-limited fast models have fallbacks
                if candidate == candidates[-1]:
                    raise
                logger.warning(
                    "chat stream model failed model=%s error=%s; trying fallback", candidate, exc
                )
        if iterator is None:
            return

        def _chunks():
            if first is not None:
                yield first
            yield from iterator

        yielded = False
        finish_reason = None
        for chunk in _chunks():
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            if getattr(choice, "finish_reason", None):
                finish_reason = choice.finish_reason
            delta = choice.delta
            if delta and delta.content:
                yielded = True
                yield delta.content

        if yielded:
            return
        record_llm_error(model=model_name, kind="empty_stream")
        logger.warning(
            "empty stream model=%s finish_reason=%s max_tokens=%s; retrying non-streaming",
            model_name,
            finish_reason,
            max_tokens,
        )
        try:
            fallback = self._generate_text(
                query,
                text_chunks,
                model=model_name,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                system_prompt=system_prompt,
                history=history,
            )
        except Exception as exc:  # noqa: BLE001 - report an empty answer instead of failing the stream
            logger.warning("non-stream fallback failed model=%s error=%s", model_name, exc)
            fallback = ""
        yield fallback or EMPTY_ANSWER

    def answer_direct(
        self,
        query: str,
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> GenerationResult:
        """Answer without retrieval for Adaptive RAG's no_retrieval branch."""
        started = time.perf_counter()
        text = self._generate_text(
            query,
            [],
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            history=history,
            direct=True,
        )
        latency = {"generate_text": int((time.perf_counter() - started) * 1000)}
        latency["generate_total"] = sum(latency.values())
        return GenerationResult(
            answer=text or "I could not generate an answer right now.",
            text_answer=text,
            vision_answer=None,
            text_chunk_count=0,
            image_chunk_count=0,
            latency_ms=latency,
        )

    def generate(
        self,
        query: str,
        chunks: list[RerankedChunk],
        *,
        model: str | None = None,
        vision_model: str | None = None,
        fusion_model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        system_prompt: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> GenerationResult:
        """Answer one question.

        ``top_p`` and ``top_k`` reach the text and fusion calls. The vision pass
        keeps its own signature, so it takes only ``max_tokens`` and
        ``temperature``.
        """
        text_chunks, image_chunks = split_chunks(chunks)
        latency: dict[str, int] = {}
        usage: dict[str, int] = {}

        text_answer: str | None = None
        vision_answer: str | None = None

        if text_chunks:
            t0 = time.perf_counter()
            text_answer = self._generate_text(
                query,
                text_chunks,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                system_prompt=system_prompt,
                history=history,
                usage=usage,
            )
            latency["generate_text"] = int((time.perf_counter() - t0) * 1000)

        if image_chunks:
            t0 = time.perf_counter()
            vision_answer = self._generate_vision(
                query,
                image_chunks,
                model=vision_model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            latency["generate_vision"] = int((time.perf_counter() - t0) * 1000)

        if text_answer and vision_answer:
            t0 = time.perf_counter()
            answer = self._fuse_answers(
                query,
                text_answer=text_answer,
                vision_answer=vision_answer,
                model=fusion_model,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                usage=usage,
            )
            latency["generate_fusion"] = int((time.perf_counter() - t0) * 1000)
        elif text_answer:
            answer = text_answer
        elif vision_answer:
            answer = vision_answer
        else:
            answer = NO_SOURCES_ANSWER if not chunks else EMPTY_ANSWER

        latency["generate_total"] = sum(latency.values())
        if usage:
            latency.update(usage)

        return GenerationResult(
            answer=answer,
            text_answer=text_answer,
            vision_answer=vision_answer,
            text_chunk_count=len(text_chunks),
            image_chunk_count=len(image_chunks),
            latency_ms=latency,
        )
