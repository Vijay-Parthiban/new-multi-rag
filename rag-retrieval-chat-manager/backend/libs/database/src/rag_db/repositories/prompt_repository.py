from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from rag_db.models.prompt import PromptLibrary, PromptLibraryVersion, PromptTemplate
from rag_shared.prompt_git import PromptSnapshotTemplate


@dataclass(frozen=True)
class ResolvedPrompt:
    content: str
    template_id: uuid.UUID
    name: str | None = None
    knowledge_product_id: str | None = None
    version_id: uuid.UUID | None = None
    version_no: int | None = None
    commit_sha: str | None = None


class PromptRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, template_id: uuid.UUID) -> PromptTemplate | None:
        return self._session.get(PromptTemplate, template_id)

    def list(self) -> list[PromptTemplate]:
        stmt = select(PromptTemplate).order_by(PromptTemplate.name)
        return list(self._session.scalars(stmt).all())

    def list_for_knowledge_product(self, knowledge_product_id: str) -> list[PromptTemplate]:
        stmt = (
            select(PromptTemplate)
            .where(PromptTemplate.knowledge_product_id == knowledge_product_id)
            .order_by(PromptTemplate.name)
        )
        return list(self._session.scalars(stmt).all())

    def resolve(
        self,
        template_id: uuid.UUID,
        *,
        knowledge_product_id: str | None = None,
    ) -> ResolvedPrompt | None:
        """Resolve the active content and, when present, the active library version."""
        template = self.get(template_id)
        if template is None:
            return None
        if knowledge_product_id and template.knowledge_product_id != knowledge_product_id:
            # A library template belongs to one Knowledge Product. Legacy global rows keep
            # a NULL knowledge_product_id and stay usable by every pipeline.
            if template.knowledge_product_id is not None:
                return None
            return ResolvedPrompt(
                content=template.content,
                template_id=template.id,
                name=template.name,
                knowledge_product_id=None,
            )

        version = None
        if template.knowledge_product_id:
            version = self._session.scalars(
                select(PromptLibraryVersion)
                .join(PromptLibrary, PromptLibrary.id == PromptLibraryVersion.library_id)
                .where(
                    PromptLibrary.knowledge_product_id == template.knowledge_product_id,
                    PromptLibraryVersion.is_active.is_(True),
                )
            ).first()
        return ResolvedPrompt(
            content=template.content,
            template_id=template.id,
            name=template.name,
            knowledge_product_id=template.knowledge_product_id,
            version_id=version.id if version else None,
            version_no=version.version_no if version else None,
            commit_sha=version.commit_sha if version else None,
        )

    def replace_for_library(
        self,
        knowledge_product_id: str,
        templates: list[PromptSnapshotTemplate],
    ) -> None:
        """Materialize one snapshot as the active rows of a Knowledge Product.

        The template UUID is the identity a pipeline stores, so it is preserved
        across versions. Rows that the snapshot no longer contains are removed
        from the active cache; Git keeps their history.
        """
        wanted: set[uuid.UUID] = set()
        for item in templates:
            template_id = uuid.UUID(str(item.id))
            row = self._session.get(PromptTemplate, template_id)
            if row is None:
                row = PromptTemplate(id=template_id)
                self._session.add(row)
            elif row.knowledge_product_id not in (None, knowledge_product_id):
                raise ValueError(
                    f"prompt template {template_id} already belongs to "
                    f"knowledge product {row.knowledge_product_id}"
                )
            row.knowledge_product_id = knowledge_product_id
            row.slug = item.slug
            row.name = item.name
            row.description = item.description
            row.content = item.content
            wanted.add(template_id)
        self._session.flush()

        existing = self._session.scalars(
            select(PromptTemplate).where(
                PromptTemplate.knowledge_product_id == knowledge_product_id
            )
        ).all()
        for row in existing:
            if row.id not in wanted:
                self._session.delete(row)
        self._session.flush()
