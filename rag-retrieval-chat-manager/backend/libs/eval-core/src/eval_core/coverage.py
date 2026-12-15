from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# A family's status is the share of rows that carry the field it needs: full, partial, none.


def _status(count: int, total: int) -> str:
    if total == 0 or count == 0:
        return "none"
    return "full" if count == total else "partial"


def _has_custom(metadata: dict[str, Any]) -> bool:
    return bool(metadata.get("expected_behavior") or metadata.get("keypoints_covered"))


def preview_coverage(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """What a dataset can score, from its rows alone.

    The page calls this before a run, so a dataset that cannot score retrieval says so
    before the run spends minutes showing zeros the user would read as a failed pipeline.
    """
    items = list(rows)
    total = len(items)
    ground_truth = sum(1 for row in items if str(row.get("ground_truth_answer") or "").strip())
    sources = sum(1 for row in items if row.get("expected_sources"))
    contexts = sum(1 for row in items if row.get("reference_contexts"))
    turns = sum(1 for row in items if row.get("turns"))
    custom = sum(1 for row in items if _has_custom(row.get("metadata") or {}))

    predicted = {
        "retrieval": _status(sources, total),
        "rerank": _status(sources, total),
        "context_llm": _status(ground_truth, total),
        "context_nonllm": _status(contexts, total),
        "generation_reference": _status(ground_truth, total),
        "custom": _status(custom, total),
    }

    warnings: list[str] = []
    if sources < total:
        warnings.append(
            f"{total - sources} of {total} rows have no expected sources: retrieval and "
            "rerank metrics will be skipped for those rows."
        )
    if ground_truth < total:
        warnings.append(
            f"{total - ground_truth} of {total} rows have no ground-truth answer: "
            "reference-based metrics will be skipped for those rows."
        )
    if contexts < total:
        warnings.append(
            f"{total - contexts} of {total} rows have no reference contexts: non-LLM "
            "context metrics will be skipped for those rows."
        )
    if turns:
        warnings.append(f"{turns} rows use turns; only the final answer is scored.")

    return {
        "items_total": total,
        "rows_with_ground_truth": ground_truth,
        "rows_with_expected_sources": sources,
        "rows_with_reference_contexts": contexts,
        "rows_with_turns": turns,
        "predicted": predicted,
        "warnings": warnings,
    }
