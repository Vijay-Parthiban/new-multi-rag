from __future__ import annotations

import json
from typing import Any
from pydantic import BaseModel, Field


class GuardrailsGoldenItem(BaseModel):
    """One labelled row. The field names match the stored columns and the bundled dataset."""

    text: str
    phase: str = "input"
    expected_blocked: bool = False
    expected_guard: str | None = None
    category: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Optional fields for a row that runs as a whole turn. The import route folds them into
    # `metadata`, so a stored dataset needs no new column.
    query: str | None = None
    answer: str | None = None
    chunks: list[str] = Field(default_factory=list)
    expected_masked: list[str] = Field(default_factory=list)
    severity: str = "medium"  # low | medium | high | critical
    # Any of these guards may produce the block; a config runs its rails in order, and the
    # first failure wins, so one name is too strict.
    acceptable_guards: list[str] = Field(default_factory=list)
    # The guards that must report a failed validation on this row, blocking or not. This is
    # how a row checks a guard whose action is `fix` or `noop`. An empty list means no guard
    # should flag the row.
    expected_flags: list[str] = Field(default_factory=list)
    # A rail row does not know how a config is tuned. With this set, the expected block is
    # derived from the config's on_fail for the flagged rails: `fix` continues, all others
    # stop the turn.
    derive_block: bool = False


class GuardrailsGoldenDatasetPayload(BaseModel):
    name: str = "Guardrails Golden Dataset"
    description: str | None = None
    items: list[GuardrailsGoldenItem] = Field(default_factory=list)


def parse_guardrails_golden_json(content: bytes) -> GuardrailsGoldenDatasetPayload:
    data = json.loads(content.decode("utf-8"))
    if isinstance(data, list):
        items = [GuardrailsGoldenItem(**item) for item in data]
        return GuardrailsGoldenDatasetPayload(items=items)
    return GuardrailsGoldenDatasetPayload(**data)
