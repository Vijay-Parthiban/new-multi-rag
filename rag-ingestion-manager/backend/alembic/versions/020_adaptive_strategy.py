"""Add the adaptive strategy and per-pipeline strategy configuration.

Adaptive RAG routes a query to direct answer, single-step retrieval, or
multi-step retrieval. It is an assistant reasoning pattern, so it belongs on
the same enum as ``self_rag`` and ``corrective``. The strategy configuration
column stores the small set of strategy-specific knobs (relevance threshold,
self-reflection revisions, adaptive router settings).

Revision ID: 020_adaptive_strategy
Revises: 019_image_vision_strategy
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "020_adaptive_strategy"
down_revision: Union[str, None] = "019_image_vision_strategy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text("ALTER TYPE rag_strategy ADD VALUE IF NOT EXISTS 'adaptive'"))
    op.execute(
        "ALTER TABLE pipelines ADD COLUMN IF NOT EXISTS strategy_config JSONB"
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("ALTER TABLE pipelines DROP COLUMN IF EXISTS strategy_config")
    # PostgreSQL cannot drop an enum value in place; the unused label is harmless.
