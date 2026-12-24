"""Add structured to the ingestion rag_strategy enum."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "021_structured_strategy"
down_revision: Union[str, None] = "020_adaptive_strategy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(sa.text("ALTER TYPE rag_strategy ADD VALUE IF NOT EXISTS 'structured'"))


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value in place.
    pass
