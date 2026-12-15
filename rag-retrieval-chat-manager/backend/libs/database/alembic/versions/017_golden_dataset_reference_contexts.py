"""Gold passages a row is scored against without a judge.

Revision ID: 017
Revises: 016
Create Date: 2026-12-01

The row already carried a single reference context in `metadata.reference_context`, which
the CSV path wrote. Moving it to a column gives the API, the JSONL file, and the worker one
list-valued shape, which is what RAGAS's non-LLM context metrics need. The backfill keeps
every stored row scorable.

The mirror joined several passages with a blank line, so the backfill splits it: scoring a
two-passage reference as one blob understates recall on every row the old format wrote.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "017"
down_revision: Union[str, None] = "016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# The mirror's separator. A row written from a list joined its passages with it, and a row
# written from one CSV cell carried its own blank lines.
_SEPARATOR = "E'\\n\\n'"

_SPLIT_MIRROR = f"""
        COALESCE(
            (
                SELECT jsonb_agg(btrim(txt) ORDER BY ord)
                FROM jsonb_array_elements_text(
                    to_jsonb(string_to_array(metadata->>'reference_context', {_SEPARATOR}))
                ) WITH ORDINALITY AS part(txt, ord)
                WHERE btrim(txt) <> ''
            ),
            '[]'::jsonb
        )
"""


def _repair_blob_rows() -> None:
    """Split rows the first pass of this migration copied whole.

    Idempotent: only a one-element list whose value still carries the separator is
    touched, so a second run leaves split rows alone.
    """
    op.execute(
        f"""
        UPDATE golden_dataset_items
        SET reference_contexts = {_SPLIT_MIRROR}
        WHERE jsonb_array_length(reference_contexts) = 1
          AND position({_SEPARATOR} in reference_contexts->>0) > 0
          AND COALESCE(metadata->>'reference_context', '') <> ''
        """
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "golden_dataset_items" not in set(inspector.get_table_names()):
        return
    columns = {col["name"] for col in inspector.get_columns("golden_dataset_items")}
    if "reference_contexts" in columns:
        # An earlier run of this revision copied the joined mirror whole; repair it.
        _repair_blob_rows()
        return
    op.add_column(
        "golden_dataset_items",
        sa.Column(
            "reference_contexts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(
        f"""
        UPDATE golden_dataset_items
        SET reference_contexts = {_SPLIT_MIRROR}
        WHERE COALESCE(metadata->>'reference_context', '') <> ''
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "golden_dataset_items" not in set(inspector.get_table_names()):
        return
    columns = {col["name"] for col in inspector.get_columns("golden_dataset_items")}
    if "reference_contexts" not in columns:
        return
    # A producer writes the column and not the mirror, so dropping without this would lose
    # those passages: the upgrade only re-derives from `metadata.reference_context`.
    op.execute(
        """
        UPDATE golden_dataset_items
        SET metadata = jsonb_set(
            COALESCE(metadata, '{}'::jsonb),
            '{reference_context}',
            to_jsonb(
                (
                    SELECT string_agg(part, E'\n\n' ORDER BY ord)
                    FROM jsonb_array_elements_text(reference_contexts)
                        WITH ORDINALITY AS chunks(part, ord)
                )
            )
        )
        WHERE jsonb_array_length(reference_contexts) > 0
          AND COALESCE(metadata->>'reference_context', '') = ''
        """
    )
    op.drop_column("golden_dataset_items", "reference_contexts")
