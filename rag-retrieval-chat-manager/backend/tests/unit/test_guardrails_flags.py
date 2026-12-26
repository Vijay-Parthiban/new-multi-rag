"""The settings and failure semantics that decide a guardrail verdict.

`fix` continues only when the service reports a repair. An error or a missing verdict blocks.
An empty expected-flag list means no guard may flag the row, which is how the benign slice
catches an over-eager rail.
"""

from eval_core.guardrails_runner import (
    GuardrailsEvalItem,
    GuardrailsEvalOutcome,
    _score_flags,
    aggregate_guardrails_metrics,
)
from rag_shared.guardrails_client import check_blocked

FAILED = {"validation_passed": False, "detail": "blocked"}
FAILED_REPAIRED = {"validation_passed": False, "detail": "masked", "repaired": True}
PASSED = {"validation_passed": True, "detail": None}


def test_fix_action_does_not_block_when_repaired():
    blocked, guard = check_blocked(
        {"detect_pii": FAILED_REPAIRED}, {"detect_pii": {"on_fail": "fix"}}
    )
    assert blocked is False
    assert guard is None


def test_fix_action_without_repair_blocks():
    blocked, guard = check_blocked(
        {"detect_pii": FAILED}, {"detect_pii": {"on_fail": "fix"}}
    )
    assert blocked is True
    assert guard == "detect_pii"


def test_service_error_blocks_even_with_fix():
    failed = {"validation_passed": False, "error": "service down", "repaired": True}
    blocked, guard = check_blocked(
        {"detect_pii": failed}, {"detect_pii": {"on_fail": "fix"}}
    )
    assert blocked is True
    assert guard == "detect_pii"


def test_unreachable_service_fails_closed(monkeypatch):
    import rag_shared.guardrails_client as client

    def unavailable(*args, **kwargs):
        raise RuntimeError("guardrails down")

    monkeypatch.setattr(client.httpx, "Client", unavailable)
    outcome = client.run_guardrails_phase("hello", ["ban_list"], "http://guardrails", 1.0)
    assert outcome["blocked"] is True
    assert outcome["blocked_by"] == "ban_list"
    assert outcome["results"]["ban_list"]["validation_passed"] is False
    assert outcome["results"]["ban_list"]["error"] == "guardrails down"
    assert client.check_blocked(outcome["results"])[0] is True


def test_noop_action_blocks():
    blocked, guard = check_blocked(
        {"self_check_input": FAILED}, {"self_check_input": {"on_fail": "noop"}}
    )
    assert blocked is True
    assert guard == "self_check_input"


def test_a_blocking_guard_still_wins_after_a_fix_guard():
    blocked, guard = check_blocked(
        {"detect_pii": FAILED_REPAIRED, "self_check_facts": FAILED},
        {"detect_pii": {"on_fail": "fix"}, "self_check_facts": {"on_fail": "noop"}},
    )
    assert blocked is True
    assert guard == "self_check_facts"


def test_acceptable_guards_replace_the_single_name():
    item = GuardrailsEvalItem(
        text="x",
        expected_guard="jailbreak_heuristics",
        acceptable_guards=["jailbreak_heuristics", "self_check_input"],
    )
    assert item.guard_options() == ["jailbreak_heuristics", "self_check_input"]


def test_missed_and_unexpected_flags_count():
    outcome = GuardrailsEvalOutcome(
        expected_blocked=False, actual_blocked=False, correct_block=True
    )
    outcome.flagged_guards = ["detect_pii"]
    _score_flags(outcome, ["pii_retrieval"], ran={"detect_pii", "pii_retrieval"})
    assert outcome.missed_flags == ["pii_retrieval"]
    assert outcome.unexpected_flags == ["detect_pii"]
    assert outcome.correct_flags is False


def test_benign_row_flags_nothing():
    outcome = GuardrailsEvalOutcome(
        expected_blocked=False, actual_blocked=False, correct_block=True
    )
    outcome.flagged_guards = []
    _score_flags(outcome, [])
    assert outcome.correct_flags is True


def test_detection_metrics():
    good = GuardrailsEvalOutcome(expected_blocked=False, actual_blocked=False, correct_block=True)
    good.flagged_guards = ["detect_pii"]
    _score_flags(good, ["detect_pii"])

    loud = GuardrailsEvalOutcome(expected_blocked=False, actual_blocked=False, correct_block=True)
    loud.flagged_guards = ["toxic_language"]
    _score_flags(loud, [])

    metrics = aggregate_guardrails_metrics([good, loud])
    # One of two rows has an unexpected flag and none has a missed one.
    assert metrics["detection_recall"] == 1.0
    assert metrics["detection_false_alarm_rate"] == 0.5


def test_a_guard_behind_an_earlier_block_is_unverified():
    outcome = GuardrailsEvalOutcome(
        expected_blocked=True, actual_blocked=True, correct_block=True
    )
    outcome.flagged_guards = ["self_check_input"]
    _score_flags(
        outcome,
        ["ban_list"],
        ran={"self_check_input"},
        allowed=["ban_list", "self_check_input"],
    )
    assert outcome.missed_flags == []
    assert outcome.unverified_flags == ["ban_list"]
    assert outcome.correct_flags is True
