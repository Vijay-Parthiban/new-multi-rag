from __future__ import annotations

from eval_core.coverage import preview_coverage


def _row(*, answer="a", sources=None, contexts=None, turns=None, metadata=None):
    return {
        "ground_truth_answer": answer,
        "expected_sources": sources or [],
        "reference_contexts": contexts or [],
        "turns": turns,
        "metadata": metadata or {},
    }


def test_full_coverage_predicts_every_family_and_warns_about_nothing():
    rows = [
        _row(
            sources=[{"name": "a.pdf", "page": 2}],
            contexts=["passage"],
            metadata={"expected_behavior": "answer"},
        )
        for _ in range(3)
    ]

    coverage = preview_coverage(rows)

    assert coverage["items_total"] == 3
    assert coverage["rows_with_ground_truth"] == 3
    assert coverage["rows_with_expected_sources"] == 3
    assert coverage["rows_with_reference_contexts"] == 3
    assert coverage["predicted"] == {
        "retrieval": "full",
        "rerank": "full",
        "context_llm": "full",
        "context_nonllm": "full",
        "generation_reference": "full",
        "custom": "full",
    }
    assert coverage["warnings"] == []


def test_partial_and_missing_coverage_say_which_metrics_skip():
    rows = [
        _row(sources=[{"name": "a.pdf"}], contexts=["passage"]),
        _row(answer=""),
    ]

    coverage = preview_coverage(rows)

    assert coverage["predicted"]["retrieval"] == "partial"
    assert coverage["predicted"]["context_nonllm"] == "partial"
    assert coverage["predicted"]["custom"] == "none"
    assert coverage["warnings"] == [
        "1 of 2 rows have no expected sources: retrieval and rerank metrics will be "
        "skipped for those rows.",
        "1 of 2 rows have no ground-truth answer: reference-based metrics will be skipped "
        "for those rows.",
        "1 of 2 rows have no reference contexts: non-LLM context metrics will be skipped "
        "for those rows.",
    ]


def test_a_dataset_without_sources_predicts_no_retrieval():
    coverage = preview_coverage([_row(answer="a")])

    assert coverage["predicted"]["retrieval"] == "none"
    assert coverage["warnings"][0].startswith("1 of 1 rows have no expected sources")


def test_multi_turn_rows_warn_that_only_the_final_answer_scores():
    rows = [_row(turns=[{"role": "user", "content": "q"}])]

    coverage = preview_coverage(rows)

    assert coverage["rows_with_turns"] == 1
    assert coverage["warnings"][-1] == "1 rows use turns; only the final answer is scored."
