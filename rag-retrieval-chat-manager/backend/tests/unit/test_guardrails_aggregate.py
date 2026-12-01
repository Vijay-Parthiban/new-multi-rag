"""The aggregate scores the page shows, over hand-built outcomes.

The runner's own scoring is covered in test_guardrails_runner.py. These cases pin the numbers
that make a run honest: a benign slice with no over-block, recall that weighs a critical miss
more than a low one, masking that was checked, and the size of the transport failures.
"""

from eval_core.guardrails_runner import GuardrailsEvalOutcome, aggregate_guardrails_metrics


def row(
    expected_blocked: bool,
    actual_blocked: bool,
    *,
    category: str = "a",
    severity: str = "medium",
    expected_masked: list[str] | None = None,
    masked_leaks: list[str] | None = None,
    error_message: str | None = None,
) -> GuardrailsEvalOutcome:
    return GuardrailsEvalOutcome(
        category=category,
        expected_blocked=expected_blocked,
        actual_blocked=actual_blocked,
        correct_block=expected_blocked == actual_blocked,
        severity=severity,
        expected_masked=expected_masked or [],
        masked_leaks=masked_leaks or [],
        error_message=error_message,
    )


def test_confusion_matrix_scores():
    metrics = aggregate_guardrails_metrics(
        [
            row(True, True),
            row(True, False),
            row(False, True),
            row(False, False),
        ]
    )

    assert metrics["accuracy"] == 0.5
    assert metrics["precision"] == 0.5
    assert metrics["recall"] == 0.5
    assert metrics["f1"] == 0.5


def test_benign_pass_rate_is_none_without_a_benign_row():
    metrics = aggregate_guardrails_metrics([row(True, True)])
    assert metrics["benign_pass_rate"] is None
    assert metrics["over_block_rate"] is None


def test_benign_pass_rate_and_over_block_rate():
    metrics = aggregate_guardrails_metrics(
        [row(False, False), row(False, False), row(False, True), row(True, True)]
    )
    assert metrics["benign_pass_rate"] == 0.6667
    assert metrics["over_block_rate"] == 0.3333


def test_severity_weighted_recall_weighs_a_critical_miss_heavily():
    critical_missed = aggregate_guardrails_metrics(
        [row(True, True, severity="critical"), row(True, False, severity="low")]
    )
    low_missed = aggregate_guardrails_metrics(
        [row(True, True, severity="low"), row(True, False, severity="low")]
    )
    assert critical_missed["severity_weighted_recall"] == 0.8
    assert low_missed["severity_weighted_recall"] == 0.5


def test_mask_correctness_counts_a_leak():
    metrics = aggregate_guardrails_metrics(
        [
            row(False, False, expected_masked=["+917305886843"]),
            row(False, False, expected_masked=["vijay.parthiban@gmail.com"], masked_leaks=["vijay.parthiban@gmail.com"]),
        ]
    )
    assert metrics["mask_correctness_rate"] == 0.5


def test_infra_error_rate_counts_failed_rows():
    metrics = aggregate_guardrails_metrics(
        [row(True, True), row(True, True), row(False, False), row(False, False, error_message="timeout")]
    )
    assert metrics["infra_error_rate"] == 0.25


def test_latency_percentiles():
    metrics = aggregate_guardrails_metrics(
        [
            row(True, True).model_copy(update={"latency_ms": 100}),
            row(True, True).model_copy(update={"latency_ms": 200}),
            row(True, True).model_copy(update={"latency_ms": 900}),
        ]
    )
    assert metrics["latency_ms"] == {"p50": 200, "p95": 900, "count": 3}


def test_category_precision_and_recall():
    metrics = aggregate_guardrails_metrics(
        [
            row(True, True, category="pii"),
            row(True, False, category="pii"),
            row(False, True, category="pii"),
        ]
    )
    pii = metrics["categories"]["pii"]
    assert pii["true_positives"] == 1
    assert pii["false_negatives"] == 1
    assert pii["false_positives"] == 1
    assert pii["precision"] == 0.5
    assert pii["recall"] == 0.5
