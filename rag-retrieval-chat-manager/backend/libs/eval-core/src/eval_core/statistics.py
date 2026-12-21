"""Small, pure statistics for paired offline evaluation comparisons.

A run is usually compared with a baseline over the same dataset rows. Comparing two aggregate
means without using the row pairing throws away the pairing and hides whether the difference is
larger than row-to-row noise. The bootstrap below resamples matched rows and reports a 95%
interval for the paired mean difference; the sign-flip permutation gives a two-sided p-value.
No SciPy dependency is needed for the paired metric comparison.
"""

from __future__ import annotations

import math
import random
from collections.abc import Hashable, Mapping
from statistics import mean
from typing import Any

STAGES = ("retrieval", "reranker", "generation")
METRIC_STAGE_FIELDS = (
    ("retrieval", "retrieval"),
    ("reranker", "reranker"),
    ("generation", "generation"),
)


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def _percentile(ordered: list[float], q: float) -> float:
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[min(rank - 1, len(ordered) - 1)]


def paired_bootstrap(
    baseline: Mapping[Hashable, float],
    candidate: Mapping[Hashable, float],
    *,
    resamples: int = 2000,
    seed: int = 0,
) -> dict[str, Any] | None:
    """Paired mean difference (candidate - baseline) with a bootstrap CI and sign-flip p.

    Only items present in both mappings are paired. `None` is returned when there is no
    matched numeric pair, so a comparison never invents a zero delta.
    """
    common = sorted(
        (key for key in set(baseline) & set(candidate)),
        key=lambda item: str(item),
    )
    pairs = []
    for key in common:
        a = _finite_number(baseline.get(key))
        b = _finite_number(candidate.get(key))
        if a is not None and b is not None:
            pairs.append((a, b))
    if not pairs:
        return None

    n = len(pairs)
    deltas = [b - a for a, b in pairs]
    baseline_mean = mean(a for a, _ in pairs)
    candidate_mean = mean(b for _, b in pairs)
    observed = mean(deltas)

    rng = random.Random(seed)
    samples: list[float] = []
    for _ in range(max(1, int(resamples))):
        sampled = [deltas[rng.randrange(n)] for _ in range(n)]
        samples.append(mean(sampled))
    samples.sort()
    ci_low = _percentile(samples, 0.025)
    ci_high = _percentile(samples, 0.975)

    # A paired sign-flip permutation tests the null that the difference is centred at zero.
    count = 0
    observed_abs = abs(observed)
    for _ in range(max(1, int(resamples))):
        flipped = mean(d if rng.random() < 0.5 else -d for d in deltas)
        if abs(flipped) >= observed_abs:
            count += 1
    p_value = (count + 1) / (max(1, int(resamples)) + 1)

    return {
        "n": n,
        "baseline_mean": baseline_mean,
        "candidate_mean": candidate_mean,
        "delta": observed,
        "ci95_low": ci_low,
        "ci95_high": ci_high,
        "p_value": p_value,
    }


def _stage_rows(
    rows: Mapping[Hashable, Mapping[str, Any]],
    attribute: str,
) -> dict[Hashable, Mapping[str, Any]]:
    out: dict[Hashable, Mapping[str, Any]] = {}
    for item_id, row in rows.items():
        block = row.get(attribute)
        if isinstance(block, Mapping):
            out[item_id] = block
    return out


def compare_run_blocks(
    baseline: Mapping[Hashable, Mapping[str, Any]],
    candidate: Mapping[Hashable, Mapping[str, Any]],
    *,
    resamples: int = 2000,
    seed: int = 0,
) -> dict[str, Any]:
    """Compare two runs' per-row metric blocks, paired by dataset item id.

    `baseline` and `candidate` map a dataset item id to a dict with keys
    `retrieval`, `reranker`, `generation` holding the stored metric blocks. Only metrics
    numeric in the same matched item in both runs are compared.
    """
    baseline_ids = set(baseline)
    candidate_ids = set(candidate)
    matched = sorted(baseline_ids & candidate_ids, key=str)
    stages: dict[str, dict[str, dict[str, Any]]] = {}
    for stage, attribute in METRIC_STAGE_FIELDS:
        base_stage = _stage_rows({key: baseline[key] for key in matched}, attribute)
        cand_stage = _stage_rows({key: candidate[key] for key in matched}, attribute)
        keys: set[str] = set()
        for item_id in matched:
            for block in (base_stage.get(item_id), cand_stage.get(item_id)):
                if isinstance(block, Mapping):
                    keys.update(
                        str(key)
                        for key, value in block.items()
                        if _finite_number(value) is not None
                    )
        stage_results: dict[str, dict[str, Any]] = {}
        for key in sorted(keys):
            base_values = {
                item_id: value
                for item_id, block in base_stage.items()
                if (value := _finite_number(block.get(key))) is not None
            }
            cand_values = {
                item_id: value
                for item_id, block in cand_stage.items()
                if (value := _finite_number(block.get(key))) is not None
            }
            stats = paired_bootstrap(base_values, cand_values, resamples=resamples, seed=seed)
            if stats is not None:
                stage_results[key] = stats
        stages[stage] = stage_results
    return {
        "matched_items": len(matched),
        "baseline_items": len(baseline_ids),
        "candidate_items": len(candidate_ids),
        "stages": stages,
    }
