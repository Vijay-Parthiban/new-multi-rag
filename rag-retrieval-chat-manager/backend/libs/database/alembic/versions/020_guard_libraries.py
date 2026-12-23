"""Git-backed guard config libraries per Knowledge Product.

Revision ID: 020
Revises: 019
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "020"
down_revision: Union[str, None] = "019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(inspector, table: str) -> bool:
    return table in set(inspector.get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "guardrails_configs"):
        columns = {col["name"] for col in inspector.get_columns("guardrails_configs")}
        if "knowledge_product_id" not in columns:
            op.add_column(
                "guardrails_configs",
                sa.Column("knowledge_product_id", sa.String(), nullable=True),
            )
        if "slug" not in columns:
            op.add_column(
                "guardrails_configs",
                sa.Column("slug", sa.String(128), nullable=True),
            )
        indexes = {index["name"] for index in inspector.get_indexes("guardrails_configs")}
        if "ix_guardrails_configs_knowledge_product_id" not in indexes:
            op.create_index(
                "ix_guardrails_configs_knowledge_product_id",
                "guardrails_configs",
                ["knowledge_product_id"],
            )

    if not _table_exists(inspector, "guard_libraries"):
        op.create_table(
            "guard_libraries",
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
            "ix_guard_libraries_knowledge_product_id",
            "guard_libraries",
            ["knowledge_product_id"],
            unique=True,
        )

    if not _table_exists(inspector, "guard_library_versions"):
        op.create_table(
            "guard_library_versions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("library_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("commit_sha", sa.String(40), nullable=False),
            sa.Column("tag", sa.String(32), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("author", sa.String(200), nullable=False),
            sa.Column("config_count", sa.Integer(), nullable=False, server_default="0"),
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
                ["guard_libraries.id"],
                name="fk_guard_library_versions_library_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "library_id", "version_no", name="uq_guard_library_version_no"
            ),
            sa.UniqueConstraint(
                "library_id", "commit_sha", name="uq_guard_library_commit_sha"
            ),
        )
        op.create_index(
            "ix_guard_library_versions_library_id",
            "guard_library_versions",
            ["library_id"],
        )
        op.create_index(
            "uq_guard_library_active_version",
            "guard_library_versions",
            ["library_id"],
            unique=True,
            postgresql_where=sa.text("is_active"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _table_exists(inspector, "guard_library_versions"):
        op.drop_table("guard_library_versions")
    if _table_exists(inspector, "guard_libraries"):
        op.drop_table("guard_libraries")
    if _table_exists(inspector, "guardrails_configs"):
        columns = {col["name"] for col in inspector.get_columns("guardrails_configs")}
        indexes = {index["name"] for index in inspector.get_indexes("guardrails_configs")}
        if "ix_guardrails_configs_knowledge_product_id" in indexes:
            op.drop_index(
                "ix_guardrails_configs_knowledge_product_id",
                table_name="guardrails_configs",
            )
        if "slug" in columns:
            op.drop_column("guardrails_configs", "slug")
        if "knowledge_product_id" in columns:
            op.drop_column("guardrails_configs", "knowledge_product_id")
