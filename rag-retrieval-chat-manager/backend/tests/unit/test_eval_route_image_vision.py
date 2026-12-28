from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from rag_api.main import create_app


def test_evaluate_runs_accepts_image_vision_strategy():
    app = create_app()
    app.state.settings = SimpleNamespace(
        retrieve_limit=20,
        reranker_enabled=True,
        reranker_model="rerank",
        rerank_top_k=5,
        ragas_enabled=False,
        ragas_judge_model="judge",
        ragas_deep_judge_enabled=False,
        chat_model="chat",
    )
    app.state.queue = MagicMock()
    client = TestClient(app)
    dataset_id = uuid4()
    run_id = uuid4()

    dataset = SimpleNamespace(id=dataset_id, name="vision", kind="single_turn")
    repo = MagicMock()
    repo.get_dataset.return_value = dataset
    repo.dataset_profile_type.return_value = None
    repo.create_run.return_value = SimpleNamespace(id=run_id)
    session_factory = MagicMock()
    session_factory.return_value.__enter__.return_value = MagicMock()

    with (
        patch(
            "rag_api.routes.evaluate.resolve_model",
            new=AsyncMock(side_effect=[("judge", None), ("rerank", None)]),
        ),
        patch("rag_db.services.database.get_session_factory", return_value=session_factory),
        patch(
            "rag_db.repositories.evaluation_repository.EvaluationRepository",
            return_value=repo,
        ),
    ):
        response = client.post(
            "/evaluate/runs",
            json={
                "dataset_id": str(dataset_id),
                "config": {
                    "rag_strategy": "image_vision",
                    "collection": "vision",
                    "evaluation_tier": "fast",
                },
            },
        )

    assert response.status_code == 200
    assert response.json() == {"run_id": str(run_id), "status": "queued"}
    app.state.queue.enqueue.assert_called_once_with(
        "eval_worker.tasks.run_evaluation", str(run_id)
    )
