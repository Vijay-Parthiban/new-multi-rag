"""How a guardrails evaluation run executed.

Revision ID: 016
Revises: 015
Create Date: 2026-11-23

A run was always the guards in isolation. The page now offers "service" (the guards on the
dataset text) and "pipeline" (the whole chat turn, read back from its traces), so the run row
records which one ran and, for a pipeline run, which assistant the turn went through.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "016"
down_revision: Union[str, None] = "015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "guardrails_eval_runs" not in set(inspector.get_table_names()):
        return
    columns = {col["name"] for col in inspector.get_columns("guardrails_eval_runs")}
    if "mode" not in columns:
        op.add_column(
            "guardrails_eval_runs",
            sa.Column("mode", sa.String(16), nullable=False, server_default="service"),
        )
    if "pipeline_slug" not in columns:
        op.add_column(
            "guardrails_eval_runs",
            sa.Column("pipeline_slug", sa.String(64), nullable=True),
        )


def downgrade() -> None:
    op.drop_column("guardrails_eval_runs", "pipeline_slug")
    op.drop_column("guardrails_eval_runs", "mode")
