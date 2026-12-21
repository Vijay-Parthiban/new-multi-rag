from __future__ import annotations

import math

from eval_core.statistics import compare_run_blocks, paired_bootstrap


def test_paired_bootstrap_reports_improvement_on_matched_rows():
    baseline = {index: index / 10 for index in range(5)}
    candidate = {index: value + 0.1 for index, value in baseline.items()}

    result = paired_bootstrap(baseline, candidate, resamples=200, seed=7)

    assert result is not None
    assert result["n"] == 5
    assert math.isclose(result["delta"], 0.1, abs_tol=1e-9)
    assert result["ci95_low"] <= result["delta"] <= result["ci95_high"]
    assert 0.0 < result["p_value"] <= 1.0


def test_paired_bootstrap_uses_only_items_present_in_both_runs():
    baseline = {"a": 0.2, "b": 0.9}
    candidate = {"a": 0.5, "missing": 0.0}

    result = paired_bootstrap(baseline, candidate, resamples=50, seed=3)

    assert result is not None
    assert result["n"] == 1
    assert math.isclose(result["delta"], 0.3, abs_tol=1e-9)


def test_paired_bootstrap_returns_none_without_a_numeric_pair():
    assert paired_bootstrap({"a": 0.2}, {"b": 1.0}) is None
    assert paired_bootstrap({"a": None}, {"a": 0.5}) is None


def test_compare_run_blocks_pairs_rows_and_reports_each_stage_metric():
    baseline = {
        "row-a": {
            "retrieval": {"mrr": 0.2},
            "reranker": {},
            "generation": {"faithfulness": 0.4},
        },
        "row-b": {
            "retrieval": {"mrr": 0.7},
            "reranker": {},
            "generation": {},
        },
    }
    candidate = {
        "row-a": {
            "retrieval": {"mrr": 0.5, "recall_at_5": 0.8},
            "reranker": {},
            "generation": {"faithfulness": 0.9},
        },
        "row-c": {
            "retrieval": {"mrr": 0.9},
            "reranker": {},
            "generation": {},
        },
    }

    result = compare_run_blocks(baseline, candidate, resamples=100, seed=11)

    assert result["matched_items"] == 1
    assert result["baseline_items"] == 2
    assert result["candidate_items"] == 2
    assert result["stages"]["retrieval"]["mrr"]["n"] == 1
    assert math.isclose(result["stages"]["retrieval"]["mrr"]["delta"], 0.3)
    assert "recall_at_5" not in result["stages"]["retrieval"]
    assert math.isclose(result["stages"]["generation"]["faithfulness"]["delta"], 0.5)


def test_compare_run_blocks_returns_empty_stages_when_no_row_matches():
    result = compare_run_blocks(
        {"a": {"retrieval": {"mrr": 1.0}, "reranker": {}, "generation": {}}},
        {"b": {"retrieval": {"mrr": 0.0}, "reranker": {}, "generation": {}}},
    )

    assert result["matched_items"] == 0
    assert result["stages"] == {
        "retrieval": {},
        "reranker": {},
        "generation": {},
    }
