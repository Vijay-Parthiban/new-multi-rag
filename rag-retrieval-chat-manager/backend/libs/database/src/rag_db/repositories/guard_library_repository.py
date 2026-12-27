from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from rag_db.models.guard_library import GuardLibrary, GuardLibraryVersion
from rag_shared.prompt_git import GitVersionInfo


class GuardLibraryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_library(self, library_id: uuid.UUID) -> None:
        key = int.from_bytes(library_id.bytes[:8], "big") & 0x7FFFFFFFFFFFFFFF
        self._session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    def get_library(self, library_id: uuid.UUID) -> GuardLibrary | None:
        return self._session.get(GuardLibrary, library_id)

    def get_library_by_knowledge_product(self, knowledge_product_id: str) -> GuardLibrary | None:
        stmt = select(GuardLibrary).where(
            GuardLibrary.knowledge_product_id == knowledge_product_id
        )
        return self._session.scalars(stmt).first()

    def list_libraries(
        self,
        *,
        knowledge_product_id: str | None = None,
        archived: bool = False,
    ) -> list[GuardLibrary]:
        stmt = select(GuardLibrary).order_by(GuardLibrary.created_at.asc())
        if archived:
            stmt = stmt.where(GuardLibrary.archived_at.is_not(None))
        else:
            stmt = stmt.where(GuardLibrary.archived_at.is_(None))
        if knowledge_product_id:
            stmt = stmt.where(GuardLibrary.knowledge_product_id == knowledge_product_id)
        return list(self._session.scalars(stmt).all())

    def create_library(self, **fields: Any) -> GuardLibrary:
        library = GuardLibrary(**fields)
        self._session.add(library)
        self._session.flush()
        return library

    def list_versions(self, library_id: uuid.UUID) -> list[GuardLibraryVersion]:
        stmt = (
            select(GuardLibraryVersion)
            .where(GuardLibraryVersion.library_id == library_id)
            .order_by(GuardLibraryVersion.version_no.desc())
        )
        return list(self._session.scalars(stmt).all())

    def get_version(self, version_id: uuid.UUID) -> GuardLibraryVersion | None:
        return self._session.get(GuardLibraryVersion, version_id)

    def get_version_for_commit(
        self, library_id: uuid.UUID, commit_sha: str
    ) -> GuardLibraryVersion | None:
        stmt = select(GuardLibraryVersion).where(
            GuardLibraryVersion.library_id == library_id,
            GuardLibraryVersion.commit_sha == commit_sha,
        )
        return self._session.scalars(stmt).first()

    def get_active_version(self, library_id: uuid.UUID) -> GuardLibraryVersion | None:
        stmt = select(GuardLibraryVersion).where(
            GuardLibraryVersion.library_id == library_id,
            GuardLibraryVersion.is_active.is_(True),
        )
        return self._session.scalars(stmt).first()

    def next_version_no(self, library_id: uuid.UUID) -> int:
        highest = self._session.scalar(
            select(func.max(GuardLibraryVersion.version_no)).where(
                GuardLibraryVersion.library_id == library_id
            )
        )
        return int(highest or 0) + 1

    def create_version(self, **fields: Any) -> GuardLibraryVersion:
        version = GuardLibraryVersion(**fields)
        self._session.add(version)
        self._session.flush()
        return version

    def update_version(
        self, version_id: uuid.UUID, **fields: Any
    ) -> GuardLibraryVersion | None:
        version = self.get_version(version_id)
        if version is None:
            return None
        for key, value in fields.items():
            if hasattr(version, key):
                setattr(version, key, value)
        self._session.flush()
        return version

    def activate_version(self, version_id: uuid.UUID) -> GuardLibraryVersion | None:
        version = self.get_version(version_id)
        if version is None:
            return None
        self._session.query(GuardLibraryVersion).filter(
            GuardLibraryVersion.library_id == version.library_id,
            GuardLibraryVersion.id != version.id,
        ).update({GuardLibraryVersion.is_active: False}, synchronize_session=False)
        self._session.flush()
        version.is_active = True
        self._session.flush()
        return version

    def reconcile_versions(
        self, library_id: uuid.UUID, git_versions: list[GitVersionInfo]
    ) -> int:
        rows = self.list_versions(library_id)
        by_number = {row.version_no: row for row in rows}
        known_commits = {row.commit_sha for row in rows}
        changed = 0
        for info in git_versions:
            row = by_number.get(info.version_no)
            if row is not None:
                if row.commit_sha == info.commit_sha:
                    continue
                row.commit_sha = info.commit_sha
                row.tag = info.tag
                row.message = info.message
                row.author = info.author
                row.config_count = info.template_count
                row.change_summary = info.change_summary or {}
                changed += 1
                continue
            if info.commit_sha in known_commits:
                continue
            self._session.add(
                GuardLibraryVersion(
                    library_id=library_id,
                    version_no=info.version_no,
                    commit_sha=info.commit_sha,
                    tag=info.tag,
                    message=info.message,
                    author=info.author,
                    config_count=info.template_count,
                    change_summary=info.change_summary or {},
                    is_active=False,
                    created_at=info.created_at,
                )
            )
            by_number[info.version_no] = None  # type: ignore[assignment]
            known_commits.add(info.commit_sha)
            changed += 1
        if changed:
            self._session.flush()
        return changed
