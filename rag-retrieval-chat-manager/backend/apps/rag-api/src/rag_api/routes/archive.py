"""Internal endpoint that archives records linked to a deleted Knowledge Product."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request
from pydantic import BaseModel
from rag_db.models.guard_library import GuardLibrary
from rag_db.models.guardrails import GuardrailsConfig
from rag_db.models.prompt import PromptLibrary, PromptTemplate
from rag_db.models.synthetic_dataset import SyntheticDatasetProfile
from rag_shared.config import Settings

router = APIRouter(prefix="/api/internal/knowledge-products", tags=["internal-archive"])


class ArchiveRequest(BaseModel):
    knowledge_product_name: str | None = None


class ArchiveResult(BaseModel):
    knowledge_product_id: str
    prompt_libraries: int
    guard_libraries: int
    dataset_profiles: int


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _session_factory(settings: Settings):
    from rag_db.services.database import get_session_factory

    return get_session_factory(settings)


@router.post("/{knowledge_product_id}/archive", response_model=ArchiveResult)
def archive_knowledge_product(
    request: Request, knowledge_product_id: str, body: ArchiveRequest | None = None
) -> ArchiveResult:
    """Move linked prompt libraries, guard libraries and dataset profiles to Archived."""
    name = ((body.knowledge_product_name if body else None) or "").strip() or None
    now = datetime.now(timezone.utc)

    with _session_factory(_settings(request))() as db:
        prompt_libraries = (
            db.query(PromptLibrary)
            .filter(
                PromptLibrary.knowledge_product_id == knowledge_product_id,
                PromptLibrary.archived_at.is_(None),
            )
            .all()
        )
        guard_libraries = (
            db.query(GuardLibrary)
            .filter(
                GuardLibrary.knowledge_product_id == knowledge_product_id,
                GuardLibrary.archived_at.is_(None),
            )
            .all()
        )
        dataset_profiles = (
            db.query(SyntheticDatasetProfile)
            .filter(
                SyntheticDatasetProfile.knowledge_product_id == knowledge_product_id,
                SyntheticDatasetProfile.archived_at.is_(None),
            )
            .all()
        )
        for library in prompt_libraries:
            library.archived_at = now
            if name:
                library.knowledge_product_name = library.knowledge_product_name or name
        for library in guard_libraries:
            library.archived_at = now
            if name:
                library.knowledge_product_name = library.knowledge_product_name or name
        for profile in dataset_profiles:
            profile.archived_at = now
            if name:
                profile.knowledge_product_name = profile.knowledge_product_name or name

        # Active materialized caches are derived from the Git-backed archives.
        db.query(PromptTemplate).filter(
            PromptTemplate.knowledge_product_id == knowledge_product_id
        ).delete(synchronize_session=False)
        db.query(GuardrailsConfig).filter(
            GuardrailsConfig.knowledge_product_id == knowledge_product_id
        ).delete(synchronize_session=False)
        db.commit()

        return ArchiveResult(
            knowledge_product_id=knowledge_product_id,
            prompt_libraries=len(prompt_libraries),
            guard_libraries=len(guard_libraries),
            dataset_profiles=len(dataset_profiles),
        )
