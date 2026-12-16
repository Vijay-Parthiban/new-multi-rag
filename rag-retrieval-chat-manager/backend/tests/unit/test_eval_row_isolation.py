"""Each evaluation row owns its request config and conversation history."""

from __future__ import annotations

from types import SimpleNamespace

from eval_core.runner import GoldenItem, GoldenItemEvaluator
from rag_core import PipelineConfig, SessionTurn
from rag_shared.config import Settings


class _FakePipeline:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def chat(self, query: str, *, config: PipelineConfig, **_kwargs):
        self.calls.append((query, [turn.content for turn in config.history]))
        return SimpleNamespace(answer="ok")


class _FakeMemory:
    def __init__(self) -> None:
        self._sessions: dict[str, list[SessionTurn]] = {}

    def load(self, session_id: str) -> list[SessionTurn]:
        return list(self._sessions.get(session_id, []))

    def append(self, session_id: str, turns) -> None:
        self._sessions.setdefault(session_id, []).extend(turns)

    def clear(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


def test_evaluate_item_isolates_config_and_clears_history_between_rows():
    pipeline = _FakePipeline()
    evaluator = GoldenItemEvaluator(Settings(ragas_enabled=False), pipeline=pipeline)

    def fake_score(_result, _item, _k_values, _judge_model, generated_turns=None):
        return SimpleNamespace(generated_turns=generated_turns or [])

    evaluator._score = fake_score
    base_config = PipelineConfig(
        history=[SessionTurn(role="user", content="stale")]
    )
    single = GoldenItem(
        question="standalone",
        ground_truth_answer=None,
        expected_sources=[],
    )
    multi = GoldenItem(
        question="follow-up",
        ground_truth_answer=None,
        expected_sources=[],
        turns=[
            {"role": "user", "content": "first turn"},
            {"role": "assistant", "content": "ignored"},
            {"role": "user", "content": "follow-up"},
        ],
    )

    evaluator.evaluate_item(single, base_config)
    evaluator.evaluate_item(multi, base_config, session_memory=_FakeMemory())
    evaluator.evaluate_item(single, base_config)

    assert pipeline.calls == [
        ("standalone", []),
        ("first turn", []),
        ("follow-up", ["first turn", "ok"]),
        ("standalone", []),
    ]
    # The shared worker config is never mutated by a row.
    assert [turn.content for turn in base_config.history] == ["stale"]
