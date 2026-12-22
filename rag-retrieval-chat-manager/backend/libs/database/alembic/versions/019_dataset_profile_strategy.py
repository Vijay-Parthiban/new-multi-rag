"""Core and strategy-specific dataset profiles.

Revision ID: 019
Revises: 018
Create Date: 2026-12-21

A profile is either the one shared Core benchmark for a Knowledge Product and author, or a
strategy-specific profile linked to one pipeline of that product. Existing profiles are
migrated to ``strategy`` when they already carry a pipeline link; unlinked rows become
the product's Core profile. The pipeline's RAG strategy is snapshotted on the profile so
the Synthetic Datasets page can prefill the strategy-aware generation preset.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "019"
down_revision: Union[str, None] = "018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "synthetic_dataset_profiles" not in set(inspector.get_table_names()):
        return

    columns = {column["name"] for column in inspector.get_columns("synthetic_dataset_profiles")}
    if "profile_type" not in columns:
        op.add_column(
            "synthetic_dataset_profiles",
            sa.Column(
                "profile_type",
                sa.String(),
                nullable=False,
                server_default="core",
            ),
        )
    if "pipeline_strategy" not in columns:
        op.add_column(
            "synthetic_dataset_profiles",
            sa.Column("pipeline_strategy", sa.String(), nullable=True),
        )

    # Existing profiles with a pipeline are strategy profiles; unlinked profiles become
    # Core. If an older deployment has more than one unlinked profile for a product, keep
    # the oldest as Core and leave the rest as strategy so the unique index can be created.
    op.execute(
        """
        update synthetic_dataset_profiles
        set profile_type = case
            when pipeline_slug is not null and pipeline_slug <> '' then 'strategy'
            else 'core'
        end
        """
    )
    op.execute(
        """
        with ranked as (
            select id,
                   row_number() over (
                       partition by knowledge_product_id, source
                       order by created_at asc, id asc
                   ) as rn
            from synthetic_dataset_profiles
            where profile_type = 'core'
        )
        update synthetic_dataset_profiles p
        set profile_type = 'strategy'
        from ranked r
        where p.id = r.id and r.rn > 1
        """
    )
    op.execute(
        "create unique index if not exists uq_synthetic_profile_core "
        "on synthetic_dataset_profiles (knowledge_product_id, source) "
        "where profile_type = 'core'"
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "synthetic_dataset_profiles" not in set(inspector.get_table_names()):
        return

    op.execute("drop index if exists uq_synthetic_profile_core")
    columns = {column["name"] for column in inspector.get_columns("synthetic_dataset_profiles")}
    if "pipeline_strategy" in columns:
        op.drop_column("synthetic_dataset_profiles", "pipeline_strategy")
    if "profile_type" in columns:
        op.drop_column("synthetic_dataset_profiles", "profile_type")
