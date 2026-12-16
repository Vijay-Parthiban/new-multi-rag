"""Judge client lifecycle and contextless metric coverage."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from eval_core.ragas_client import (
    FAILURES_KEY,
    calculate_generation_ragas_async,
    calculate_triad_async,
    get_ragas_openai_client,
    reset_ragas_openai_client,
    run_ragas_coro,
)
from rag_shared.config import Settings


class _MetricResult:
    def __init__(self, value: float) -> None:
        self.value = value


def test_judge_client_is_scoped_to_each_event_loop():
    reset_ragas_openai_client()
    settings = Settings(
        litellm_base_url="http://localhost:4000",
        openai_api_key="sk-test",
    )

    async def same_loop():
        return get_ragas_openai_client(settings), get_ragas_openai_client(settings)

    first, second = run_ragas_coro(same_loop())
    assert first is second

    async def next_loop():
        return get_ragas_openai_client(settings)

    third = run_ragas_coro(next_loop())
    assert third is not first
    reset_ragas_openai_client()


@patch("eval_core.ragas_client.build_ragas_embeddings")
@patch("eval_core.ragas_client.build_ragas_llm")
def test_reference_generation_metrics_run_without_contexts(mock_llm, mock_embeddings):
    mock_llm.return_value = MagicMock()
    mock_embeddings.return_value = MagicMock()

    correctness = MagicMock()
    correctness.ascore = AsyncMock(return_value=_MetricResult(0.7))
    similarity = MagicMock()
    similarity.ascore = AsyncMock(return_value=_MetricResult(0.6))
    factual = MagicMock()
    factual.ascore = AsyncMock(return_value=_MetricResult(0.5))
    bleu = MagicMock()
    bleu.ascore = AsyncMock(return_value=_MetricResult(0.2))
    rouge = MagicMock()
    rouge.ascore = AsyncMock(return_value=_MetricResult(0.3))
    chrf = MagicMock()
    chrf.ascore = AsyncMock(return_value=_MetricResult(0.4))

    settings = MagicMock()
    settings.ragas_enabled = True
    settings.ragas_judge_model = "judge-model"
    settings.embedding_model = "embedding-model"

    with (
        patch("ragas.metrics.collections.Faithfulness") as faith_cls,
        patch("ragas.metrics.collections.AnswerCorrectness", return_value=correctness),
        patch("ragas.metrics.collections.SemanticSimilarity", return_value=similarity),
        patch("ragas.metrics.collections.FactualCorrectness", return_value=factual),
        patch("ragas.metrics.collections.BleuScore", return_value=bleu),
        patch("ragas.metrics.collections.RougeScore", return_value=rouge),
        patch("ragas.metrics.collections.CHRFScore", return_value=chrf),
    ):
        scores = run_ragas_coro(
            calculate_generation_ragas_async(
                settings,
                question="q",
                answer="answer",
                contexts=[],
                ground_truth="reference",
                include_answer_relevancy=False,
            )
        )

    assert "faithfulness" not in scores
    assert scores["answer_correctness"] == 0.7
    assert scores["semantic_similarity"] == 0.6
    assert scores["factual_correctness"] == 0.5
    assert scores["bleu"] == 0.2
    assert scores["rouge"] == 0.3
    assert scores["chrf"] == 0.4
    faith_cls.assert_not_called()


@patch("eval_core.ragas_client.build_ragas_embeddings")
@patch("eval_core.ragas_client.build_ragas_llm")
def test_triad_scores_answer_relevancy_without_contexts(mock_llm, mock_embeddings):
    mock_llm.return_value = MagicMock()
    mock_embeddings.return_value = MagicMock()
    relevancy = MagicMock()
    relevancy.ascore = AsyncMock(return_value=_MetricResult(0.8))

    settings = MagicMock()
    settings.ragas_enabled = True
    settings.ragas_judge_model = "judge-model"
    settings.embedding_model = "embedding-model"

    with (
        patch("ragas.metrics.collections.AnswerRelevancy", return_value=relevancy),
        patch("ragas.metrics.collections.ContextRelevance") as context_cls,
        patch("ragas.metrics.collections.ResponseGroundedness") as grounded_cls,
    ):
        scores = run_ragas_coro(
            calculate_triad_async(
                settings,
                question="q",
                answer="answer",
                contexts=[],
            )
        )

    assert scores == {"answer_relevancy": 0.8}
    context_cls.assert_not_called()
    grounded_cls.assert_not_called()


@patch("eval_core.ragas_client.build_ragas_embeddings", side_effect=RuntimeError("down"))
@patch("eval_core.ragas_client.build_ragas_llm")
def test_triad_embedding_failure_keeps_context_metrics(mock_llm, _mock_embeddings):
    mock_llm.return_value = MagicMock()
    relevance = MagicMock()
    relevance.ascore = AsyncMock(return_value=_MetricResult(0.6))
    groundedness = MagicMock()
    groundedness.ascore = AsyncMock(return_value=_MetricResult(0.7))

    settings = MagicMock()
    settings.ragas_enabled = True
    settings.ragas_judge_model = "judge-model"
    settings.embedding_model = "embedding-model"

    with (
        patch("ragas.metrics.collections.ContextRelevance", return_value=relevance),
        patch("ragas.metrics.collections.ResponseGroundedness", return_value=groundedness),
        patch("ragas.metrics.collections.AnswerRelevancy") as relevancy_cls,
    ):
        scores = run_ragas_coro(
            calculate_triad_async(
                settings,
                question="q",
                answer="answer",
                contexts=["passage"],
            )
        )

    assert scores["context_relevance"] == 0.6
    assert scores["response_groundedness"] == 0.7
    assert scores[FAILURES_KEY] == {"answer_relevancy": "judge_error"}
    relevancy_cls.assert_not_called()
