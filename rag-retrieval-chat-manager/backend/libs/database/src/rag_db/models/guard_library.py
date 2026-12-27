from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag_db.models.base import Base


class GuardLibrary(Base):
    """One Git-backed guard-config repository per Knowledge Product."""

    __tablename__ = "guard_libraries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    knowledge_product_id: Mapped[str] = mapped_column(
        String, nullable=False, unique=True, index=True
    )
    knowledge_product_name: Mapped[str | None] = mapped_column(String, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    versions: Mapped[list["GuardLibraryVersion"]] = relationship(
        back_populates="library", cascade="all, delete-orphan"
    )


class GuardLibraryVersion(Base):
    """Index of one tagged guard-config snapshot and its movable active pointer."""

    __tablename__ = "guard_library_versions"
    __table_args__ = (
        UniqueConstraint("library_id", "version_no", name="uq_guard_library_version_no"),
        UniqueConstraint("library_id", "commit_sha", name="uq_guard_library_commit_sha"),
        Index(
            "uq_guard_library_active_version",
            "library_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    library_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("guard_libraries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    tag: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(200), nullable=False)
    config_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    change_summary: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    library: Mapped["GuardLibrary"] = relationship(back_populates="versions")
