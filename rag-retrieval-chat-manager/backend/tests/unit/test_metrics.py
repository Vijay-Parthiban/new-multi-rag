from __future__ import annotations

import pytest

from rag_shared import metrics


class FakeHistogram:
    def __init__(self) -> None:
        self.records: list[tuple[float, dict]] = []

    def record(self, value, attributes=None) -> None:
        self.records.append((value, dict(attributes or {})))


class FakeCounter:
    def __init__(self) -> None:
        self.adds: list[tuple[int, dict]] = []

    def add(self, value, attributes=None) -> None:
        self.adds.append((value, dict(attributes or {})))


class FakeMeter:
    def __init__(self) -> None:
        self.histograms: dict[str, FakeHistogram] = {}
        self.counters: dict[str, FakeCounter] = {}
        self.histogram_kwargs: dict[str, dict] = {}

    def create_histogram(self, name, **kwargs):
        self.histogram_kwargs[name] = kwargs
        return self.histograms.setdefault(name, FakeHistogram())

    def create_counter(self, name, **_kwargs):
        return self.counters.setdefault(name, FakeCounter())


@pytest.fixture()
def meter():
    fake = FakeMeter()
    metrics.configure_for_test(fake)
    yield fake
    metrics.configure_for_test(None)


def test_chat_records_total_stages_and_chunks(meter):
    metrics.record_chat(
        latency_ms={"retrieve": 10, "rerank": 20, "generate": 30},
        chunks=5,
        retrieval_mode="hybrid",
        rerank_enabled=False,
        trace_mode="prod",
    )

    total = meter.histograms["rag.chat.duration"].records
    assert total == [(60, {"retrieval_mode": "hybrid", "rerank_enabled": False, "trace_mode": "prod"})]

    stages = meter.histograms["rag.stage.duration"].records
    assert [value for value, _ in stages] == [10, 20, 30]
    assert [attrs["stage"] for _, attrs in stages] == ["retrieve", "rerank", "generate"]

    assert meter.histograms["rag.chat.chunks"].records[0][0] == 5


def test_latency_histograms_cover_the_tail(meter):
    metrics.record_chat(
        latency_ms={"generate": 30000},
        chunks=1,
        retrieval_mode="hybrid",
        rerank_enabled=False,
    )

    boundaries = meter.histogram_kwargs["rag.chat.duration"][
        "explicit_bucket_boundaries_advisory"
    ]
    assert 60000 in boundaries
    assert boundaries[-1] >= 120000


def test_chat_without_latency_records_nothing(meter):
    metrics.record_chat(
        latency_ms={},
        chunks=3,
        retrieval_mode="dense",
        rerank_enabled=True,
    )

    assert meter.histograms == {}


def test_tokens_use_the_genai_conventions(meter):
    metrics.record_genai_tokens(model="cc-deepseek-v4-flash", input_tokens=120, output_tokens=40)

    records = meter.histograms["gen_ai.client.token.usage"].records
    assert (120, {"gen_ai.request.model": "cc-deepseek-v4-flash", "gen_ai.token.type": "input"}) in records
    assert (40, {"gen_ai.request.model": "cc-deepseek-v4-flash", "gen_ai.token.type": "output"}) in records


def test_genai_operation_duration_is_seconds(meter):
    metrics.record_genai_operation(model="m", provider="openai", seconds=0.25)

    assert meter.histograms["gen_ai.client.operation.duration"].records == [
        (
            0.25,
            {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "openai",
                "gen_ai.request.model": "m",
            },
        )
    ]


def test_failed_genai_operation_carries_the_error_type(meter):
    metrics.record_genai_operation(
        model="m", provider="openai", seconds=1.5, error_type="APITimeoutError"
    )

    _, attributes = meter.histograms["gen_ai.client.operation.duration"].records[0]
    assert attributes["error.type"] == "APITimeoutError"


def test_missing_token_counts_are_not_recorded_as_zero(meter):
    metrics.record_genai_tokens(model="m", input_tokens=None, output_tokens=None)

    assert meter.histograms == {}


def test_guardrail_block_is_counted_with_phase_and_guard(meter):
    metrics.record_guardrail_block(phase="input", guard="ban_list")

    assert meter.counters["rag.guardrail.blocks"].adds == [
        (1, {"phase": "input", "guard": "ban_list"})
    ]


def test_eval_run_records_duration_and_failed_rows(meter):
    metrics.record_eval_row(duration_s=12.5, strategy="hybrid")
    metrics.record_eval_run(duration_s=90.0, rows=3, failed_rows=1)

    assert meter.histograms["eval.row.duration"].records[0] == (12.5, {"strategy": "hybrid"})
    assert meter.histograms["eval.run.duration"].records[0] == (90.0, {"rows": "3"})
    assert meter.counters["eval.rows.failed"].adds == [(1, {})]


def test_a_clean_run_adds_no_failed_row(meter):
    metrics.record_eval_run(duration_s=10.0, rows=2, failed_rows=0)

    assert "eval.rows.failed" not in meter.counters


def test_judge_failures_are_counted_per_metric(meter):
    metrics.record_judge_failures(
        {"context_recall": "judge_timeout", "faithfulness": "judge_error"}
    )

    adds = meter.counters["eval.judge.failures"].adds
    assert (1, {"metric": "context_recall", "reason": "judge_timeout"}) in adds
    assert (1, {"metric": "faithfulness", "reason": "judge_error"}) in adds


def test_recorders_are_no_ops_without_a_meter():
    metrics.configure_for_test(None)

    metrics.record_chat(
        latency_ms={"retrieve": 1},
        chunks=1,
        retrieval_mode="dense",
        rerank_enabled=False,
    )
    metrics.record_genai_tokens(model="m", input_tokens=1, output_tokens=1)
    metrics.record_eval_run(duration_s=1.0, rows=1, failed_rows=0)
    metrics.record_judge_failures({"x": "judge_error"})


def test_signal_endpoint_appends_once():
    assert metrics._signal_endpoint("http://otel:4318", "metrics") == "http://otel:4318/v1/metrics"
    assert (
        metrics._signal_endpoint("http://otel:4318/v1/metrics", "metrics")
        == "http://otel:4318/v1/metrics"
    )
