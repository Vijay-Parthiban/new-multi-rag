from __future__ import annotations

import math
from types import SimpleNamespace

from rag_db.repositories.evaluation_repository import (
    _mean_coverage_percentiles,
    judge_health,
)


def test_a_mean_carries_its_standard_error_and_interval():
    block = _mean_coverage_percentiles([0.0, 1.0], "mrr")

    assert block["mean_mrr"] == 0.5
    assert math.isclose(block["stderr_mrr"], math.sqrt(0.5 / 2), rel_tol=1e-9)
    assert math.isclose(block["ci95_low_mrr"], 0.5 - 1.96 * block["stderr_mrr"])
    assert math.isclose(block["ci95_high_mrr"], 0.5 + 1.96 * block["stderr_mrr"])


def test_one_row_has_a_mean_but_no_interval():
    block = _mean_coverage_percentiles([0.7], "hit_at_1")

    assert block == {"mean_hit_at_1": 0.7}


def test_a_timing_still_carries_percentiles():
    block = _mean_coverage_percentiles([10.0, 20.0, 30.0], "retrieve_ms")

    assert block["mean_retrieve_ms"] == 20.0
    assert block["p50_retrieve_ms"] == 20.0
    assert block["p95_retrieve_ms"] == 30.0


def _item(retrieval=None, generation=None):
    return SimpleNamespace(
        retrieval_metrics=retrieval or {},
        rerank_metrics={},
        generation_metrics=generation or {},
    )


def test_judge_health_counts_failed_calls_and_the_share_of_judge_metrics():
    items = [
        _item(
            retrieval={
                "mrr": 1.0,
                "context_precision": 0.5,
                "skipped": {"context_recall": "judge_timeout"},
            },
            generation={"skipped": {"faithfulness": "judge_error"}},
        )
    ]
    coverage = {"retrieval": {"mrr": 1, "context_precision": 1}, "reranker": {}, "generation": {}}

    health = judge_health(items, coverage)

    assert health["judge_failures"] == 2
    # Two failures over one scored judge metric (context_precision).
    assert math.isclose(health["judge_error_rate"], 2 / 3)


def test_judge_health_ignores_input_skips():
    items = [
        _item(
            retrieval={"skipped": {"context_recall": "no_reference"}},
        )
    ]

    health = judge_health(items, {"retrieval": {}, "reranker": {}, "generation": {}})

    assert health == {"judge_failures": 0, "judge_error_rate": None}
