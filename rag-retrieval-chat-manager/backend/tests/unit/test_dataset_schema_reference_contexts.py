from __future__ import annotations

from eval_core.dataset_schema import (
    dataset_items_to_jsonl,
    parse_golden_dataset_jsonl,
    parse_golden_dataset_payload,
)


def test_a_legacy_reference_context_becomes_the_field_and_the_metadata_mirror():
    payload = parse_golden_dataset_payload(
        {
            "name": "Resumes",
            "items": [
                {
                    "question": "Who approved it?",
                    "reference_context": "The board approved it.\n\nIt passed on 1 May.",
                }
            ],
        }
    )

    item = payload.items[0]
    assert item.reference_contexts == ["The board approved it.", "It passed on 1 May."]
    assert item.metadata["reference_context"] == "The board approved it.\n\nIt passed on 1 May."


def test_both_frameworks_spellings_land_in_the_field():
    for key in ("reference_context", "context", "reference_contexts"):
        value = ["one passage", "two passages"] if key == "reference_contexts" else "one passage"
        item = parse_golden_dataset_payload(
            {"name": "x", "items": [{"question": "q", key: value}]}
        ).items[0]
        assert item.reference_contexts == ["one passage"] + (
            ["two passages"] if key == "reference_contexts" else []
        ), key


def test_a_no_reference_marker_leaves_the_row_without_contexts():
    item = parse_golden_dataset_payload(
        {"name": "x", "items": [{"question": "q", "reference_context": "NONE - no provision"}]}
    ).items[0]

    assert item.reference_contexts == []
    assert "reference_context" not in item.metadata


def test_the_canonical_jsonl_round_trips_contexts():
    first = parse_golden_dataset_payload(
        {
            "name": "x",
            "items": [{"question": "q", "reference_contexts": ["a", "b"]}],
        }
    )
    file = dataset_items_to_jsonl([item.model_dump() for item in first.items])
    second = parse_golden_dataset_jsonl(file, name="x")

    assert second.items[0].reference_contexts == ["a", "b"]
