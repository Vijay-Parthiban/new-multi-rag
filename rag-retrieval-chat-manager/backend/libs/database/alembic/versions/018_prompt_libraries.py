"""Git-backed prompt libraries beneath prompt templates.

Revision ID: 018
Revises: 017
Create Date: 2026-12-15

``prompt_libraries`` binds one bare Git repository to a Knowledge Product.
``prompt_library_versions`` indexes each immutable ``v<N>`` commit tag and holds
the one active pointer per library. ``prompt_templates`` stays the active
materialized content read by the chat path; its new knowledge-product scope and
slug let a library version replace only that product's rows.

Legacy global templates keep ``knowledge_product_id = NULL``. Their global name
uniqueness is replaced by one unique name per Knowledge Product (or global
scope), and a slug is unique within a product once it is scoped.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "018"
down_revision: Union[str, None] = "017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(inspector, table: str) -> bool:
    return table in set(inspector.get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "prompt_templates"):
        columns = {col["name"] for col in inspector.get_columns("prompt_templates")}
        if "knowledge_product_id" not in columns:
            op.add_column(
                "prompt_templates",
                sa.Column("knowledge_product_id", sa.String(), nullable=True),
            )
        if "slug" not in columns:
            op.add_column("prompt_templates", sa.Column("slug", sa.String(128), nullable=True))

        # The old global unique name index becomes a per-product index. Inspect both
        # indexes and constraints because migration 003 created the index from the model.
        index_names = {index["name"] for index in inspector.get_indexes("prompt_templates")}
        for constraint in inspector.get_unique_constraints("prompt_templates"):
            if constraint.get("column_names") == ["name"]:
                op.drop_constraint(
                    constraint["name"], "prompt_templates", type_="unique"
                )
        for index in inspector.get_indexes("prompt_templates"):
            if index.get("unique") and index.get("column_names") == ["name"]:
                op.drop_index(index["name"], table_name="prompt_templates")

        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_prompt_template_kp_name "
            "ON prompt_templates (COALESCE(knowledge_product_id, ''), name)"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_prompt_template_kp_slug "
            "ON prompt_templates (knowledge_product_id, slug) "
            "WHERE knowledge_product_id IS NOT NULL AND slug IS NOT NULL"
        )
        if "ix_prompt_templates_knowledge_product_id" not in index_names:
            op.create_index(
                "ix_prompt_templates_knowledge_product_id",
                "prompt_templates",
                ["knowledge_product_id"],
            )

    if not _table_exists(inspector, "prompt_libraries"):
        op.create_table(
            "prompt_libraries",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("knowledge_product_id", sa.String(), nullable=False),
            sa.Column("knowledge_product_name", sa.String(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index(
            "ix_prompt_libraries_knowledge_product_id",
            "prompt_libraries",
            ["knowledge_product_id"],
            unique=True,
        )

    if not _table_exists(inspector, "prompt_library_versions"):
        op.create_table(
            "prompt_library_versions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("library_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("commit_sha", sa.String(40), nullable=False),
            sa.Column("tag", sa.String(32), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("author", sa.String(200), nullable=False),
            sa.Column("template_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "change_summary",
                postgresql.JSONB(),
                nullable=False,
                server_default="{}",
            ),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["library_id"],
                ["prompt_libraries.id"],
                name="fk_prompt_library_versions_library_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "library_id", "version_no", name="uq_prompt_library_version_no"
            ),
            sa.UniqueConstraint(
                "library_id", "commit_sha", name="uq_prompt_library_commit_sha"
            ),
        )
        op.create_index(
            "ix_prompt_library_versions_library_id",
            "prompt_library_versions",
            ["library_id"],
        )
        op.create_index(
            "uq_prompt_library_active_version",
            "prompt_library_versions",
            ["library_id"],
            unique=True,
            postgresql_where=sa.text("is_active"),
        )

    if _table_exists(inspector, "chat_pipeline_traces"):
        columns = {col["name"] for col in inspector.get_columns("chat_pipeline_traces")}
        if "prompt_template_id" not in columns:
            op.add_column(
                "chat_pipeline_traces",
                sa.Column("prompt_template_id", postgresql.UUID(as_uuid=True), nullable=True),
            )
        if "prompt_version_no" not in columns:
            op.add_column(
                "chat_pipeline_traces",
                sa.Column("prompt_version_no", sa.Integer(), nullable=True),
            )
        if "prompt_commit_sha" not in columns:
            op.add_column(
                "chat_pipeline_traces",
                sa.Column("prompt_commit_sha", sa.String(40), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "chat_pipeline_traces"):
        columns = {col["name"] for col in inspector.get_columns("chat_pipeline_traces")}
        for name in ("prompt_commit_sha", "prompt_version_no", "prompt_template_id"):
            if name in columns:
                op.drop_column("chat_pipeline_traces", name)

    if _table_exists(inspector, "prompt_library_versions"):
        op.drop_index(
            "uq_prompt_library_active_version", table_name="prompt_library_versions"
        )
        op.drop_index(
            "ix_prompt_library_versions_library_id", table_name="prompt_library_versions"
        )
        op.drop_table("prompt_library_versions")

    if _table_exists(inspector, "prompt_libraries"):
        op.drop_index(
            "ix_prompt_libraries_knowledge_product_id", table_name="prompt_libraries"
        )
        op.drop_table("prompt_libraries")

    if _table_exists(inspector, "prompt_templates"):
        index_names = {index["name"] for index in inspector.get_indexes("prompt_templates")}
        for name in (
            "uq_prompt_template_kp_name",
            "uq_prompt_template_kp_slug",
            "ix_prompt_templates_knowledge_product_id",
        ):
            if name in index_names:
                op.drop_index(name, table_name="prompt_templates")
        columns = {col["name"] for col in inspector.get_columns("prompt_templates")}
        if "slug" in columns:
            op.drop_column("prompt_templates", "slug")
        if "knowledge_product_id" in columns:
            op.drop_column("prompt_templates", "knowledge_product_id")
        if "ix_prompt_templates_name" not in index_names:
            op.create_index(
                "ix_prompt_templates_name", "prompt_templates", ["name"], unique=True
            )
