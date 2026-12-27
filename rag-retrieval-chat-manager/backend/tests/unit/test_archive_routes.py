from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from rag_api.routes.archive import ArchiveRequest, archive_knowledge_product
from rag_api.routes.prompt_libraries import delete_archived_prompt_library
from rag_api.routes.synthetic_datasets import _permanent_delete_profile


class _Query:
    def __init__(self, items):
        self.items = items

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.items)

    def delete(self, *args, **kwargs):
        return len(self.items)


class _Session:
    def __init__(self, rows=None):
        self.rows = rows or {}
        self.deleted = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def query(self, model):
        return _Query(self.rows.get(model, []))

    def delete(self, obj):
        self.deleted.append(obj)

    def commit(self):
        self.committed = True


def _request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace())))


def test_archive_sets_timestamp_and_keeps_product_name():
    from rag_db.models.guard_library import GuardLibrary
    from rag_db.models.prompt import PromptLibrary
    from rag_db.models.synthetic_dataset import SyntheticDatasetProfile

    prompt = SimpleNamespace(archived_at=None, knowledge_product_name=None)
    guard = SimpleNamespace(archived_at=None, knowledge_product_name=None)
    profile = SimpleNamespace(archived_at=None, knowledge_product_name=None)
    session = _Session({PromptLibrary: [prompt], GuardLibrary: [guard], SyntheticDatasetProfile: [profile]})

    with patch("rag_api.routes.archive._session_factory", return_value=lambda: session):
        result = archive_knowledge_product(
            _request(), "kp-1", ArchiveRequest(knowledge_product_name="Resumes")
        )

    assert (result.prompt_libraries, result.guard_libraries, result.dataset_profiles) == (1, 1, 1)
    assert all(row.archived_at is not None for row in (prompt, guard, profile))
    assert all(row.knowledge_product_name == "Resumes" for row in (prompt, guard, profile))
    assert session.committed


def test_permanent_prompt_delete_refuses_an_active_library():
    settings = SimpleNamespace()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
    library = SimpleNamespace(id=uuid.uuid4(), archived_at=None, knowledge_product_id="kp-1")
    repo = MagicMock()
    repo.get_library.return_value = library

    with (
        patch("rag_api.routes.prompt_libraries._session_factory", return_value=lambda: _Session()),
        patch("rag_api.routes.prompt_libraries._store", return_value=MagicMock()),
        patch("rag_api.routes.prompt_libraries.PromptLibraryRepository", return_value=repo),
    ):
        with pytest.raises(HTTPException) as exc:
            delete_archived_prompt_library(request, library.id)

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "PROMPT_LIBRARY_NOT_ARCHIVED"


def test_permanent_profile_delete_removes_versions_and_archived_record():
    profile = SimpleNamespace(
        id=uuid.uuid4(),
        source="synthetic",
        archived_at=datetime.now(timezone.utc),
    )
    version = SimpleNamespace(id=uuid.uuid4())
    dataset = SimpleNamespace(id=uuid.uuid4(), storage_bucket=None, storage_key=None)
    repo = MagicMock()
    repo.get_profile.return_value = profile
    repo.list_versions.return_value = [version]
    repo.datasets_for_version.return_value = [dataset]
    session = _Session()
    eval_repo = MagicMock()

    with (
        patch("rag_api.routes.synthetic_datasets._session_factory", return_value=lambda: session),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
        patch(
            "rag_db.repositories.evaluation_repository.EvaluationRepository",
            return_value=eval_repo,
        ),
    ):
        asyncio.run(_permanent_delete_profile(SimpleNamespace(), profile.id, "synthetic"))

    eval_repo.delete_dataset.assert_called_once_with(dataset.id)
    repo.delete_version.assert_called_once_with(version.id)
    repo.delete_profile.assert_called_once_with(profile.id)
    assert session.committed


def test_permanent_profile_delete_refuses_an_active_profile():
    profile = SimpleNamespace(id=uuid.uuid4(), source="synthetic", archived_at=None)
    repo = MagicMock()
    repo.get_profile.return_value = profile

    with (
        patch("rag_api.routes.synthetic_datasets._session_factory", return_value=lambda: _Session()),
        patch(
            "rag_db.repositories.synthetic_dataset_repository.SyntheticDatasetRepository",
            return_value=repo,
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(_permanent_delete_profile(SimpleNamespace(), profile.id, "synthetic"))

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "PROFILE_NOT_ARCHIVED"
