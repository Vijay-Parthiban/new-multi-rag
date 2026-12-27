"""Persisted archive timestamps for records linked to a deleted Knowledge Product.

Revision ID: 021
Revises: 020
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "021"
down_revision: Union[str, None] = "020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_archived_at(table: str) -> None:
    inspector = sa.inspect(op.get_bind())
    if table not in set(inspector.get_table_names()):
        return
    columns = {column["name"] for column in inspector.get_columns(table)}
    if "archived_at" not in columns:
        op.add_column(table, sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def upgrade() -> None:
    for table in ("prompt_libraries", "guard_libraries", "synthetic_dataset_profiles"):
        _add_archived_at(table)


def downgrade() -> None:
    for table in ("synthetic_dataset_profiles", "guard_libraries", "prompt_libraries"):
        inspector = sa.inspect(op.get_bind())
        if table not in set(inspector.get_table_names()):
            continue
        columns = {column["name"] for column in inspector.get_columns(table)}
        if "archived_at" in columns:
            op.drop_column(table, "archived_at")
