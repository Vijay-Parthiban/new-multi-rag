"""Adaptive RAG routing and follow-up query behavior."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rag_core.adaptive import (
    MULTI_STEP,
    NO_RETRIEVAL,
    SINGLE_STEP,
    classify_query,
    followup_query,
    parse_route,
)
from rag_shared.config import Settings


def _reply(content: str, finish_reason: str = "stop"):
    response = MagicMock()
    response.choices = [
        SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)
    ]
    return response


def _with_reply(content: str, finish_reason: str = "stop"):
    client = MagicMock()
    client.chat.completions.create.return_value = _reply(content, finish_reason)
    return patch("rag_core.adaptive._client", return_value=client)


def test_parse_route_accepts_json_and_fenced_json():
    assert parse_route('{"route": "single_step"}') == SINGLE_STEP
    assert parse_route('```json\n{"route": "multi_step"}\n```') == MULTI_STEP
    assert parse_route('{"route": "no_retrieval"}') == NO_RETRIEVAL
    assert parse_route("not a route") is None


def test_classify_query_routes_simple_questions_directly():
    with _with_reply('{"route": "no_retrieval"}'):
        route = classify_query(Settings(), query="Hello, how are you?")
    assert route == NO_RETRIEVAL


def test_classify_query_can_disable_direct_answers():
    with _with_reply('{"route": "no_retrieval"}'):
        route = classify_query(Settings(), query="Hello", allow_direct_answer=False)
    assert route == SINGLE_STEP


def test_classify_query_fails_open_to_single_step():
    client = MagicMock()
    client.chat.completions.create.side_effect = RuntimeError("router down")
    with patch("rag_core.adaptive._client", return_value=client):
        route = classify_query(Settings(), query="What is the policy?")
    assert route == SINGLE_STEP


def test_followup_query_surfaces_a_new_search_query():
    with _with_reply('{"query": "remote work policy HR handbook"}'):
        query = followup_query(
            Settings(),
            query="What is the remote work policy?",
            chunks=[SimpleNamespace(content="The handbook covers leave.")],
        )
    assert query == "remote work policy HR handbook"


def test_followup_query_keeps_the_original_question_on_failure():
    client = MagicMock()
    client.chat.completions.create.side_effect = RuntimeError("router down")
    with patch("rag_core.adaptive._client", return_value=client):
        query = followup_query(
            Settings(),
            query="What is the remote work policy?",
            chunks=[SimpleNamespace(content="The handbook covers leave.")],
        )
    assert query == "What is the remote work policy?"
