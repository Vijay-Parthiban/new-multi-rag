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


def test_image_vision_run_uses_image_embedding_model_and_pipeline_sampling():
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
        embedding_model="default-embed",
    )
    app.state.queue = MagicMock()
    client = TestClient(app)
    dataset_id = uuid4()
    run_id = uuid4()
    captured = {}

    dataset = SimpleNamespace(id=dataset_id, name="vision", kind="single_turn")
    repo = MagicMock()
    repo.get_dataset.return_value = dataset
    repo.dataset_profile_type.return_value = None

    def create_run(ds_id, config):
        captured.update(config)
        return SimpleNamespace(id=run_id)

    repo.create_run.side_effect = create_run
    session_factory = MagicMock()
    session_factory.return_value.__enter__.return_value = MagicMock()
    pipeline = {
        "rag_strategy": "image_vision",
        "chat_model": "vision-chat",
        "model_settings": {"temperature": 0.2, "max_tokens": 256},
        "knowledge_product": {
            "id": uuid4(),
            "name": "Vision",
            "image_embedding_model": "image-embed",
            "text_embedding_model": "text-embed",
        },
        "_stores": SimpleNamespace(
            qdrant_collection="vision",
            opensearch_index="vision-lex",
            pg_schema="vision_schema",
            pg_table="chunks",
        ),
    }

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
        patch(
            "rag_api.routes.assistants._resolve_assistant",
            new=AsyncMock(return_value=pipeline),
        ),
        patch("rag_api.routes.assistants._resolved_prompt_for", return_value=None),
    ):
        response = client.post(
            "/evaluate/runs",
            json={
                "dataset_id": str(dataset_id),
                "config": {
                    "pipeline_slug": "vision-pipeline",
                    "evaluation_tier": "fast",
                },
            },
        )

    assert response.status_code == 200
    assert captured["rag_strategy"] == "image_vision"
    assert captured["embedding_model"] == "image-embed"
    assert captured["model_settings"] == {"temperature": 0.2, "max_tokens": 256}
