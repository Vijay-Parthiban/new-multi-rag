"""Read API for the active prompt templates a pipeline can attach.

Prompt authoring, history, and activation now live in ``prompt-libraries`` so every write
is a Git commit. The old direct mutation routes are retained only to return a clear 410 for
callers that still post to them; listing and reading remain for the Chat page's template
picker and for existing pipeline references.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from rag_db.repositories.prompt_library_repository import PromptLibraryRepository
from rag_db.repositories.prompt_repository import PromptRepository
from rag_db.services.database import get_session_factory
from rag_shared.config import Settings, get_settings

router = APIRouter(prefix="/prompt-templates", tags=["prompt-templates"])


class PromptTemplateResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    content: str
    knowledge_product_id: str | None = None
    slug: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PromptTemplateListResponse(BaseModel):
    count: int
    items: list[PromptTemplateResponse]


def _to_response(template) -> PromptTemplateResponse:
    return PromptTemplateResponse(
        id=template.id,
        name=template.name,
        description=template.description,
        content=template.content,
        knowledge_product_id=template.knowledge_product_id,
        slug=template.slug,
        created_at=template.created_at,
        updated_at=template.updated_at,
    )


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "PROMPT_TEMPLATE_NOT_FOUND", "message": "Prompt template not found."},
    )


def _moved():
    return HTTPException(
        status_code=410,
        detail={
            "code": "PROMPT_TEMPLATE_USE_LIBRARIES",
            "message": "Prompt templates are versioned in a prompt library. Use /api/prompt-libraries.",
        },
    )


@router.get("", response_model=PromptTemplateListResponse)
def list_prompt_templates(
    knowledge_product_id: str | None = Query(None),
    settings: Settings = Depends(get_settings),
) -> PromptTemplateListResponse:
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = PromptRepository(db)
        if knowledge_product_id:
            libraries = PromptLibraryRepository(db).get_library_by_knowledge_product(
                knowledge_product_id
            )
            if libraries is not None:
                active = (
                    PromptLibraryRepository(db).get_active_version(libraries.id)
                    if libraries.archived_at is None
                    else None
                )
                templates = (
                    repo.list_for_knowledge_product(knowledge_product_id) if active else []
                )
            else:
                # A product that has not opened a prompt library keeps its legacy global
                # templates usable; once a library exists, only its active version appears.
                templates = [
                    template for template in repo.list() if template.knowledge_product_id is None
                ]
        else:
            templates = repo.list()
        items = [_to_response(t) for t in templates]
    return PromptTemplateListResponse(count=len(items), items=items)


@router.get("/{template_id}", response_model=PromptTemplateResponse)
def get_prompt_template(
    template_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> PromptTemplateResponse:
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = PromptRepository(db)
        template = repo.get(template_id)
        if not template:
            raise _not_found()
        return _to_response(template)


@router.post("", status_code=410)
def create_prompt_template() -> None:
    raise _moved()


@router.put("/{template_id}", status_code=410)
def update_prompt_template(template_id: uuid.UUID) -> None:
    raise _moved()


@router.delete("/{template_id}", status_code=410)
def delete_prompt_template(template_id: uuid.UUID) -> None:
    raise _moved()
