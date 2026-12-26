"""Adaptive RAG routing and iterative-query helpers.

Adaptive-RAG (Jeong et al., NAACL 2024) puts a lightweight decision in front of
retrieval: easy/conversational questions can be answered directly, ordinary
questions use one retrieval pass, and multi-hop questions use iterative
retrieval. A hosted chat model is used as the router here because the project
does not train a task-specific classifier; every decision fails open to
single-step retrieval.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from functools import lru_cache

from openai import OpenAI
from rag_shared.config import Settings

logger = logging.getLogger(__name__)

NO_RETRIEVAL = "no_retrieval"
SINGLE_STEP = "single_step"
MULTI_STEP = "multi_step"
ADAPTIVE_ROUTES = (NO_RETRIEVAL, SINGLE_STEP, MULTI_STEP)

_ADAPTIVE_MAX_TOKENS = 4096
_QUERY_MAX_GROWTH = 4
_QUERY_SLACK_CHARS = 120

_ROUTER_SYSTEM = """You route a user question for a retrieval-augmented assistant.

Choose exactly one route:
- no_retrieval: a greeting, conversational request, or simple question that can be answered without the knowledge base.
- single_step: a factual or lookup question that one search over the knowledge base can answer.
- multi_step: a complex, comparative, multi-hop, or multi-part question that needs more than one retrieval pass.

Return ONLY a JSON object in this exact shape and nothing else:
{"route": "no_retrieval" | "single_step" | "multi_step"}

Do not answer the question."""

_FOLLOWUP_SYSTEM = """You write one follow-up search query for a multi-step retrieval pass.

Use the original question and the passages already found to identify the missing
evidence or the next hop. Return ONLY a JSON object in this exact shape and nothing else:
{"query": "..."}

The query must be a short standalone search query, not an answer or explanation."""

_ROUTE_RE = re.compile(r'"route"\s*:\s*"([a-z_]+)"', re.IGNORECASE)


@lru_cache(maxsize=16)
def _openai_client_for(base_url: str, api_key: str, client_cls: object) -> OpenAI:
    return client_cls(base_url=base_url, api_key=api_key)


def _client(settings: Settings) -> OpenAI:
    return _openai_client_for(settings.litellm_base_url, settings.openai_api_key, OpenAI)


def _parse_json_object(text: str) -> dict[str, Any]:
    stripped = (text or "").strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end < start:
        raise ValueError("adaptive router returned no JSON object")
    payload = json.loads(stripped[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("adaptive router JSON is not an object")
    return payload


def parse_route(raw: str) -> str | None:
    """Return a valid Adaptive RAG route, or None when the reply is unusable."""
    try:
        payload = _parse_json_object(raw)
        value = str(payload.get("route") or "").strip().lower()
        if value in ADAPTIVE_ROUTES:
            return value
    except (ValueError, json.JSONDecodeError):
        pass
    match = _ROUTE_RE.search(raw or "")
    if match and match.group(1).lower() in ADAPTIVE_ROUTES:
        return match.group(1).lower()
    return None


def classify_query(
    settings: Settings,
    *,
    query: str,
    model: str | None = None,
    allow_direct_answer: bool = True,
) -> str:
    """Route one query to no retrieval, single-step or multi-step retrieval.

    A failed or unparseable classification degrades to single-step retrieval,
    which is the ordinary RAG path and never turns a router outage into a
    failed turn.
    """
    try:
        response = _client(settings).chat.completions.create(
            model=model or settings.chat_model,
            messages=[
                {"role": "system", "content": _ROUTER_SYSTEM},
                {"role": "user", "content": query},
            ],
            max_tokens=_ADAPTIVE_MAX_TOKENS,
            temperature=0.0,
        )
        raw = response.choices[0].message.content or ""
        finish = getattr(response.choices[0], "finish_reason", None)
    except Exception as exc:  # noqa: BLE001 - routing must fail open
        logger.warning("adaptive router failed error=%s route=%s", exc, SINGLE_STEP)
        return SINGLE_STEP

    route = parse_route(raw)
    if route is None:
        logger.warning(
            "adaptive router unparseable finish=%s text=%r route=%s",
            finish,
            raw[:120],
            SINGLE_STEP,
        )
        return SINGLE_STEP
    if route == NO_RETRIEVAL and not allow_direct_answer:
        logger.info("adaptive no_retrieval disabled; using single_step")
        return SINGLE_STEP
    logger.info("adaptive route query_chars=%s route=%s", len(query), route)
    return route


def followup_query(
    settings: Settings,
    *,
    query: str,
    chunks: list,
    model: str | None = None,
) -> str:
    """Produce one additional retrieval query for a multi-step round.

    Any failure returns the original question unchanged, which tells the
    caller to stop the iterative loop rather than search the same text twice.
    """
    if not chunks:
        return query
    excerpts = "\n\n".join(
        f"[{index}] {(getattr(chunk, 'content', '') or '').strip()[:1200]}"
        for index, chunk in enumerate(chunks[:6], start=1)
    )
    try:
        response = _client(settings).chat.completions.create(
            model=model or settings.chat_model,
            messages=[
                {"role": "system", "content": _FOLLOWUP_SYSTEM},
                {
                    "role": "user",
                    "content": f"Original question: {query}\n\nPassages already found:\n{excerpts}",
                },
            ],
            max_tokens=_ADAPTIVE_MAX_TOKENS,
            temperature=0.0,
        )
        raw = response.choices[0].message.content or ""
        payload = _parse_json_object(raw)
        candidate = str(payload.get("query") or "").strip().splitlines()[0].strip()
    except Exception as exc:  # noqa: BLE001 - iterative retrieval must degrade to one pass
        logger.warning("adaptive follow-up query failed error=%s", exc)
        return query

    if not candidate:
        return query
    if len(candidate) > len(query) * _QUERY_MAX_GROWTH + _QUERY_SLACK_CHARS:
        logger.warning("adaptive follow-up query discarded as runaway")
        return query
    logger.info("adaptive follow-up query_chars=%s", len(candidate))
    return candidate
