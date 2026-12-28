from unittest.mock import MagicMock, patch

import pytest
from reranker_core import NoopReranker
from rag_shared.types import RerankedChunk, RetrievedChunk


def test_noop_reranker_preserves_order():
    chunks = [
        RetrievedChunk(
            id=str(i),
            content=f"chunk {i}",
            source_type="web_scrape",
            source_id="j",
            source_locator="https://example.com",
            chunk_index=i,
            chunk_type="text",
            retrieval_score=float(3 - i),
        )
        for i in range(3)
    ]
    reranker = NoopReranker()
    result = reranker.rerank("query", chunks, top_k=2)
    assert len(result) == 2
    assert result[0].id == "0"
    assert result[0].rerank_score == 3.0


def test_parse_scores_puts_unreturned_documents_below_negative_scores():
    from reranker_core.litellm_reranker import LiteLLMReranker

    scores = LiteLLMReranker._parse_scores(
        {
            "results": [
                {"index": 0, "relevance_score": -3.5},
                {"index": 2, "relevance_score": -3.7},
            ]
        },
        4,
    )
    assert scores[0] == -3.5
    assert scores[1] == float("-inf")
    assert scores[2] == -3.7
    assert scores[3] == float("-inf")


@patch("reranker_core.litellm_reranker.OpenAI")
def test_litellm_reranker_splits_documents_at_the_model_batch_limit(mock_openai_cls):
    from reranker_core.litellm_reranker import _MAX_RERANK_DOCUMENTS, LiteLLMReranker

    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_client.post.side_effect = [
        {"results": [{"index": 0, "relevance_score": 0.1}]},
        {"results": [{"index": 0, "relevance_score": 0.99}]},
    ]
    settings = MagicMock()
    settings.litellm_base_url = "http://localhost:4000"
    settings.openai_api_key = "sk-test"
    chunks = [
        RetrievedChunk(
            id=str(index),
            content=f"passage {index}",
            source_type="web_scrape",
            source_id="job",
            source_locator="https://example.com",
            chunk_index=index,
            chunk_type="text",
            retrieval_score=0.5,
        )
        for index in range(_MAX_RERANK_DOCUMENTS + 1)
    ]

    result = LiteLLMReranker(
        settings, model_name="collab/Nemotron-3.5-Rerank-1B-BF16"
    ).rerank("query", chunks, top_k=1)

    assert result[0].id == str(_MAX_RERANK_DOCUMENTS)
    bodies = [call.kwargs["body"] for call in mock_client.post.call_args_list]
    assert [len(body["documents"]) for body in bodies] == [_MAX_RERANK_DOCUMENTS, 1]
    assert all(body["top_n"] == 1 for body in bodies)


@patch("reranker_core.litellm_reranker.OpenAI")
def test_litellm_reranker_accepts_a_previously_reranked_chunk(mock_openai_cls):
    from reranker_core.litellm_reranker import LiteLLMReranker

    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_client.post.return_value = {"results": [{"index": 0, "relevance_score": 0.9}]}

    settings = MagicMock()
    settings.litellm_base_url = "http://localhost:4000"
    settings.openai_api_key = "sk-test"

    chunk = RerankedChunk(
        id="a",
        content="passage",
        source_type="file_ingest",
        source_id="s",
        source_locator="file.pdf",
        chunk_index=0,
        chunk_type="text",
        retrieval_score=0.5,
        rerank_score=0.1,
    )
    result = LiteLLMReranker(settings, model_name="collab/Nemotron-3.5-Rerank-1B-BF16").rerank(
        "query", [chunk], top_k=1
    )

    assert result[0].rerank_score == 0.9
