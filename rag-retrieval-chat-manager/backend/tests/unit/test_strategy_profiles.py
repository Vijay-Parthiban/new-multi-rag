from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from eval_core.synthesis import ContextGroup, synthesize_refusal_rows
from eval_core.synthesis_strategy import (
    CORRECTIVE,
    VECTOR,
    merge_preset_into_config,
    refusal_row_count,
)
from fastapi.testclient import TestClient

from rag_api.main import create_app


@pytest.fixture
def client():
    from rag_shared.config import get_settings

    app = create_app()
    app.state.settings = get_settings()
    return TestClient(app)


class _FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        pass

    def flush(self):
        pass

    def rollback(self):
        pass


def _profile(profile_type: str = "core") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        name="Resume profile",
        description=None,
        knowledge_product_id="kp-1",
        knowledge_product_name="Resumes",
        qdrant_collection="kp_resumes",
        fabric_profile_id=None,
        profile_type=profile_type,
        pipeline_slug="vec-pipe" if profile_type == "strategy" else None,
        pipeline_name="Vector" if profile_type == "strategy" else None,
        pipeline_strategy="vector" if profile_type == "strategy" else None,
        version_count=0,
        created_at=None,
        updated_at=None,
    )


def test_duplicate_core_profile_is_refused(client):
    repo = MagicMock()
    repo.get_profile_by_name.return_value = None
    repo.get_core_profile.return_value = _profile("core")

    with (
        patch("rag_api.routes.synthetic_datasets._session_factory", return_value=_FakeSession),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
    ):
        response = client.post(
            "/api/synthetic-datasets/profiles",
            json={
                "name": "Core",
                "knowledge_product_id": "kp-1",
                "profile_type": "core",
            },
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "CORE_PROFILE_EXISTS"


def test_strategy_profile_requires_a_pipeline(client):
    repo = MagicMock()
    repo.get_profile_by_name.return_value = None
    repo.get_core_profile.return_value = None

    with (
        patch("rag_api.routes.synthetic_datasets._session_factory", return_value=_FakeSession),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
    ):
        response = client.post(
            "/api/synthetic-datasets/profiles",
            json={
                "name": "Needs pipeline",
                "knowledge_product_id": "kp-1",
                "profile_type": "strategy",
            },
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "PIPELINE_REQUIRED"


def test_synthetic_strategy_profile_stores_pipeline_strategy(client):
    created = _profile("strategy")
    repo = MagicMock()
    repo.get_profile_by_name.return_value = None
    repo.get_core_profile.return_value = None
    repo.create_profile.return_value = created
    repo.first_fabric_profile.return_value = None
    repo.count_versions.return_value = 0

    with (
        patch("rag_api.routes.synthetic_datasets._session_factory", return_value=_FakeSession),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
        patch(
            "rag_api.routes.synthetic_datasets._resolve_profile_pipeline",
            AsyncMock(return_value=("vec-pipe", "Vector", "vector")),
        ),
        patch(
            "rag_api.routes.synthetic_datasets._knowledge_product",
            AsyncMock(
                return_value={
                    "name": "Resumes",
                    "destinations": [
                        {
                            "destination_type": "vector_qdrant",
                            "enabled": True,
                            "config": {"collection_name": "kp_resumes"},
                        }
                    ],
                }
            ),
        ),
    ):
        response = client.post(
            "/api/synthetic-datasets/profiles",
            json={
                "name": "Vector suite",
                "knowledge_product_id": "kp-1",
                "profile_type": "strategy",
                "pipeline_slug": "vec-pipe",
            },
        )

    assert response.status_code == 201
    body = response.json()
    assert body["profile_type"] == "strategy"
    assert body["pipeline_strategy"] == "vector"
    assert repo.create_profile.call_args.kwargs["pipeline_strategy"] == "vector"


def test_uploaded_strategy_profile_stores_pipeline_strategy(client):
    created = _profile("strategy")
    repo = MagicMock()
    repo.get_profile_by_name.return_value = None
    repo.get_core_profile.return_value = None
    repo.create_profile.return_value = created
    repo.first_fabric_profile.return_value = None
    repo.count_versions.return_value = 0

    with (
        patch("rag_api.routes.uploaded_datasets._session_factory", return_value=_FakeSession),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
        patch(
            "rag_api.routes.uploaded_datasets._resolve_profile_pipeline",
            AsyncMock(return_value=("vec-pipe", "Vector", "vector")),
        ),
        patch(
            "rag_api.routes.uploaded_datasets._knowledge_product",
            AsyncMock(
                return_value={
                    "name": "Resumes",
                    "destinations": [
                        {
                            "destination_type": "vector_qdrant",
                            "enabled": True,
                            "config": {"collection_name": "kp_resumes"},
                        }
                    ],
                }
            ),
        ),
    ):
        response = client.post(
            "/api/uploaded-datasets/profiles",
            json={
                "name": "Uploaded vector suite",
                "knowledge_product_id": "kp-1",
                "profile_type": "strategy",
                "pipeline_slug": "vec-pipe",
            },
        )

    assert response.status_code == 201
    assert response.json()["profile_type"] == "strategy"
    assert repo.create_profile.call_args.kwargs["pipeline_strategy"] == "vector"


def test_strategy_presets_endpoint_exposes_strategy_defaults(client):
    response = client.get("/api/synthetic-datasets/strategy-presets")

    assert response.status_code == 200
    presets = {item["strategy"]: item for item in response.json()}
    assert {"core", "vector", "lexical", "hybrid", "self_rag", "corrective"} <= set(presets)
    assert presets["corrective"]["refusal_ratio"] == 0.3
    assert presets["vector"]["styling"]["task"]
    assert set(presets["hybrid"]["evolutions"]) >= {"multicontext", "comparative"}


def test_merge_preset_keeps_explicit_settings_and_fills_blanks():
    default_evolutions = ["multicontext", "concretizing", "constrained", "comparative"]
    merged = merge_preset_into_config(
        {"evolutions": default_evolutions, "styling": {}}, VECTOR
    )
    assert merged["evolutions"] == list(VECTOR.evolutions)
    assert merged["styling"]["task"] == VECTOR.styling["task"]

    custom = merge_preset_into_config(
        {
            "evolutions": ["concretizing"],
            "styling": {"task": "My custom task"},
        },
        VECTOR,
    )
    assert custom["evolutions"] == ["concretizing"]
    assert custom["styling"]["task"] == "My custom task"
    assert custom["styling"]["scenario"] == VECTOR.styling["scenario"]
    assert refusal_row_count(7, 0.3) == 2
    assert refusal_row_count(1, 0.3) == 0


class _ReplyModel:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)

    def generate(self, prompt: str) -> str:
        return self.replies.pop(0)

    def get_model_name(self) -> str:
        return "test-model"


def test_refusal_rows_are_marked_unanswerable():
    model = _ReplyModel(['{"questions": ["What is the candidate salary?", "What is the notice period?"]}'])
    rows, skipped = synthesize_refusal_rows(
        model,
        [ContextGroup(file_key="a.pdf", texts=["Experience: five years."])],
        needed=2,
        kind="single_turn",
        turns=0,
        profile_id="p",
        version_id="v",
        profile_type="strategy",
        target_strategy="corrective",
        capability="corrective_abstention",
    )

    assert skipped == 0
    assert len(rows) == 2
    assert all(row["metadata"]["expected_behavior"] == "refuse_or_abstain" for row in rows)
    assert all(row["expected_sources"] == [] for row in rows)
    assert all(row["reference_contexts"] == [] for row in rows)
    assert all(row["ground_truth_answer"] is None for row in rows)
    assert all(row["metadata"]["target_strategy"] == "corrective" for row in rows)


def test_multi_turn_refusal_row_keeps_earlier_answerable_turns():
    model = _ReplyModel(
        [
            '{"turns": [{"question": "How many years?", "answer": "Five."}, '
            '{"question": "What is the salary?"}]}',
            '{"supported": true, "reason": "supported"}',
        ]
    )
    rows, skipped = synthesize_refusal_rows(
        model,
        [ContextGroup(file_key="a.pdf", texts=["Experience: five years."])],
        needed=1,
        kind="multi_turn",
        turns=2,
        profile_id="p",
        version_id="v",
        profile_type="strategy",
        target_strategy="self_rag",
        capability="self_rag_grounding",
    )

    assert skipped == 0
    assert len(rows) == 1
    row = rows[0]
    assert row["question"] == "What is the salary?"
    assert row["turns"] == [
        {"role": "user", "content": "How many years?"},
        {"role": "user", "content": "What is the salary?"},
    ]
    assert row["metadata"]["expected_turns"] == [{"content": "Five."}, {"content": ""}]
    assert row["metadata"]["expected_behavior"] == "refuse_or_abstain"
    assert CORRECTIVE.refusal_ratio > 0
