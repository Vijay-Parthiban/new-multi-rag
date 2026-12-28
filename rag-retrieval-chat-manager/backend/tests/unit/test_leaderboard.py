from __future__ import annotations

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from rag_api.main import create_app


@pytest.fixture
def client():
    return TestClient(create_app())


def _run(run_id, dataset_id, *, config=None, aggregate=None, status="completed"):
    run = MagicMock()
    run.id = run_id
    run.dataset_id = dataset_id
    run.status = status
    run.config = config or {}
    run.aggregate_metrics = aggregate
    run.created_at = None
    run.started_at = None
    run.completed_at = None
    return run


def _dataset(dataset_id, name, kind):
    dataset = MagicMock()
    dataset.id = dataset_id
    dataset.name = name
    dataset.kind = kind
    return dataset


@patch("rag_db.repositories.evaluation_repository.EvaluationRepository")
@patch("rag_db.services.database.get_session_factory")
def test_leaderboard_lists_runs_for_kind_and_pipelines(mock_session_factory, mock_repo_cls, client):
    run_id = uuid4()
    dataset_id = uuid4()
    paired_id = uuid4()
    run = _run(
        run_id,
        dataset_id,
        config={
            "pipeline_slug": "bob-vector",
            "rag_strategy": "vector",
            "evaluation_tier": "standard",
            "paired_dataset_id": str(paired_id),
            "paired_dataset_name": "Core synthetic multi",
            "system_prompt": "do not ship this in the leaderboard payload",
        },
        aggregate={"retrieval": {"mean_mrr": 0.9}, "item_count": 5},
    )
    dataset = _dataset(dataset_id, "Vector strategy multi", "multi_turn")
    repo = MagicMock()
    repo.list_runs_for_leaderboard.return_value = [(run, dataset)]
    repo.get_run_progress.return_value = {"items_total": 10, "items_completed": 10, "items_failed": 0}
    mock_repo_cls.return_value = repo
    mock_session_factory.return_value.return_value.__enter__.return_value = MagicMock()

    response = client.get(
        "/evaluate/leaderboard?kind=multi_turn&pipeline_slugs=bob-vector&pipeline_slugs=bob-hybrid"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "multi_turn"
    assert body["count"] == 1
    item = body["items"][0]
    assert item["run_id"] == str(run_id)
    assert item["dataset_name"] == "Vector strategy multi"
    assert item["dataset_kind"] == "multi_turn"
    assert item["paired_dataset_id"] == str(paired_id)
    assert item["pipeline_slug"] == "bob-vector"
    assert item["rag_strategy"] == "vector"
    assert item["aggregate_metrics"]["retrieval"]["mean_mrr"] == 0.9
    assert "system_prompt" not in item["config"]
    repo.list_runs_for_leaderboard.assert_called_once_with(["bob-vector", "bob-hybrid"], "multi_turn")


def test_leaderboard_requires_pipeline_slugs(client):
    response = client.get("/evaluate/leaderboard", params={"kind": "single_turn"})
    assert response.status_code == 422


@patch("rag_db.repositories.evaluation_repository.EvaluationRepository")
@patch("rag_db.services.database.get_session_factory")
def test_leaderboard_compare_allows_different_strategy_datasets(mock_session_factory, mock_repo_cls, client):
    baseline_id = uuid4()
    candidate_id = uuid4()
    base_dataset_id = uuid4()
    candidate_dataset_id = uuid4()
    baseline = _run(
        baseline_id,
        base_dataset_id,
        config={"pipeline_slug": "bob-vector", "rag_strategy": "vector", "seed": 7},
        aggregate={"item_count": 2},
    )
    candidate = _run(
        candidate_id,
        candidate_dataset_id,
        config={"pipeline_slug": "bob-lexical", "rag_strategy": "lexical", "seed": 7},
        aggregate={"item_count": 2},
    )
    base_dataset = _dataset(base_dataset_id, "Vector strategy multi", "multi_turn")
    candidate_dataset = _dataset(candidate_dataset_id, "Keyword strategy multi", "multi_turn")
    repo = MagicMock()
    repo.get_run.side_effect = lambda run_id: {baseline_id: baseline, candidate_id: candidate}[run_id]
    repo.get_dataset.side_effect = lambda dataset_id: {
        base_dataset_id: base_dataset,
        candidate_dataset_id: candidate_dataset,
    }[dataset_id]
    repo.get_run_progress.side_effect = lambda run_id: {
        "items_total": 2,
        "items_completed": 2,
        "items_failed": 0,
    }
    repo.completed_metric_blocks.side_effect = lambda run_id: {
        baseline_id: {
            "shared-core-row": {
                "retrieval": {"mrr": 0.2},
                "reranker": {},
                "generation": {"faithfulness": 0.4},
            },
            "only-baseline": {
                "retrieval": {"mrr": 0.1},
                "reranker": {},
                "generation": {},
            },
        },
        candidate_id: {
            "shared-core-row": {
                "retrieval": {"mrr": 0.5},
                "reranker": {},
                "generation": {"faithfulness": 0.9},
            },
            "only-candidate": {
                "retrieval": {"mrr": 0.9},
                "reranker": {},
                "generation": {},
            },
        },
    }[run_id]
    mock_repo_cls.return_value = repo
    mock_session_factory.return_value.return_value.__enter__.return_value = MagicMock()

    response = client.get(
        f"/evaluate/leaderboard/compare?run_id={candidate_id}&against={baseline_id}"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["run"]["run_id"] == str(candidate_id)
    assert body["baseline"]["run_id"] == str(baseline_id)
    assert body["matched_items"] == 1
    assert body["baseline_completed_items"] == 2
    assert body["candidate_completed_items"] == 2
    assert body["stages"]["retrieval"]["mrr"]["n"] == 1
    assert body["stages"]["retrieval"]["mrr"]["delta"] == pytest.approx(0.3)
    assert body["stages"]["generation"]["faithfulness"]["delta"] == pytest.approx(0.5)


@patch("rag_db.repositories.evaluation_repository.EvaluationRepository")
@patch("rag_db.services.database.get_session_factory")
def test_leaderboard_compare_rejects_mixed_dataset_kinds(mock_session_factory, mock_repo_cls, client):
    baseline_id = uuid4()
    candidate_id = uuid4()
    base_dataset_id = uuid4()
    candidate_dataset_id = uuid4()
    baseline = _run(baseline_id, base_dataset_id)
    candidate = _run(candidate_id, candidate_dataset_id)
    repo = MagicMock()
    repo.get_run.side_effect = lambda run_id: {baseline_id: baseline, candidate_id: candidate}[run_id]
    repo.get_dataset.side_effect = lambda dataset_id: {
        base_dataset_id: _dataset(base_dataset_id, "Single", "single_turn"),
        candidate_dataset_id: _dataset(candidate_dataset_id, "Multi", "multi_turn"),
    }[dataset_id]
    mock_repo_cls.return_value = repo
    mock_session_factory.return_value.return_value.__enter__.return_value = MagicMock()

    response = client.get(
        f"/evaluate/leaderboard/compare?run_id={candidate_id}&against={baseline_id}"
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "DIFFERENT_KIND"


def test_leaderboard_compare_rejects_same_run(client):
    run_id = uuid4()
    response = client.get(f"/evaluate/leaderboard/compare?run_id={run_id}&against={run_id}")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SAME_RUN"
