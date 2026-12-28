"""Versioned guardrails dataset profiles and uploaded files.

Revision ID: 022
Revises: 021
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "022"
down_revision: Union[str, None] = "021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_table("guardrails_dataset_profiles"):
        op.create_table(
            "guardrails_dataset_profiles",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.UniqueConstraint("name", name="uq_guardrails_dataset_profiles_name"),
        )

    if not _has_table("guardrails_dataset_versions"):
        op.create_table(
            "guardrails_dataset_versions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default="empty"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.ForeignKeyConstraint(
                ["profile_id"],
                ["guardrails_dataset_profiles.id"],
                name="fk_guardrails_dataset_versions_profile_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("profile_id", "version_no", name="uq_guardrails_version_no"),
        )
        op.create_index(
            "ix_guardrails_dataset_versions_profile_id",
            "guardrails_dataset_versions",
            ["profile_id"],
        )

    if not _has_table("guardrails_golden_datasets"):
        return

    existing = _columns("guardrails_golden_datasets")
    columns = [
        ("profile_id", sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=True)),
        ("version_id", sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=True)),
        ("storage_bucket", sa.Column("storage_bucket", sa.String(), nullable=True)),
        ("storage_key", sa.Column("storage_key", sa.String(), nullable=True)),
        ("original_filename", sa.Column("original_filename", sa.String(), nullable=True)),
        ("source_format", sa.Column("source_format", sa.String(), nullable=True)),
        ("row_count", sa.Column("row_count", sa.Integer(), nullable=True)),
    ]
    for name, column in columns:
        if name not in existing:
            op.add_column("guardrails_golden_datasets", column)

    if "profile_id" not in existing:
        op.create_foreign_key(
            "fk_guardrails_golden_datasets_profile_id",
            "guardrails_golden_datasets",
            "guardrails_dataset_profiles",
            ["profile_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(
            "ix_guardrails_golden_datasets_profile_id",
            "guardrails_golden_datasets",
            ["profile_id"],
        )
    if "version_id" not in existing:
        op.create_foreign_key(
            "fk_guardrails_golden_datasets_version_id",
            "guardrails_golden_datasets",
            "guardrails_dataset_versions",
            ["version_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(
            "ix_guardrails_golden_datasets_version_id",
            "guardrails_golden_datasets",
            ["version_id"],
        )


def downgrade() -> None:
    if _has_table("guardrails_golden_datasets"):
        existing = _columns("guardrails_golden_datasets")
        if "version_id" in existing:
            op.drop_index(
                "ix_guardrails_golden_datasets_version_id",
                table_name="guardrails_golden_datasets",
            )
            op.drop_constraint(
                "fk_guardrails_golden_datasets_version_id",
                "guardrails_golden_datasets",
                type_="foreignkey",
            )
            op.drop_column("guardrails_golden_datasets", "version_id")
        if "profile_id" in existing:
            op.drop_index(
                "ix_guardrails_golden_datasets_profile_id",
                table_name="guardrails_golden_datasets",
            )
            op.drop_constraint(
                "fk_guardrails_golden_datasets_profile_id",
                "guardrails_golden_datasets",
                type_="foreignkey",
            )
            op.drop_column("guardrails_golden_datasets", "profile_id")
        for name in (
            "storage_bucket",
            "storage_key",
            "original_filename",
            "source_format",
            "row_count",
        ):
            if name in existing:
                op.drop_column("guardrails_golden_datasets", name)

    if _has_table("guardrails_dataset_versions"):
        op.drop_index(
            "ix_guardrails_dataset_versions_profile_id",
            table_name="guardrails_dataset_versions",
        )
        op.drop_table("guardrails_dataset_versions")

    if _has_table("guardrails_dataset_profiles"):
        op.drop_table("guardrails_dataset_profiles")
