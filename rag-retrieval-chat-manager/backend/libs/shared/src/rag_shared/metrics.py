"""OpenTelemetry metrics for the RAG stack.

Traces answer "what happened on this turn"; metrics answer "how is the deployment doing"
without scanning every span. Grafana Cloud reads OTLP metrics into Prometheus, so the
instruments here stay low-cardinality on purpose: a label is a dimension someone will group
by, never a query, a session id or a chunk id.

The module is inert when the SDK or the exporter is absent, the same rule `tracing.py`
follows: observability must never be a reason a request fails.
"""

from __future__ import annotations

import logging
import os
from typing import Any

try:
    from opentelemetry import metrics as otel_metrics
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource

    HAVE_OTEL = True
except ImportError:  # pragma: no cover - exercised only without the SDK
    HAVE_OTEL = False

from rag_shared.tracing import (
    _otel,
    _parse_otlp_headers,
    _parse_resource_attributes,
)

logger = logging.getLogger(__name__)

_meter: Any = None
_initialized = False
_instruments: dict[str, Any] = {}

# 15 s is short enough that a failing deployment shows up while someone is looking, and long
# enough that the collector batches a useful payload. The collector's own batch timeout is 5 s.
EXPORT_INTERVAL_MS = 15_000


def _signal_endpoint(base: str, signal: str) -> str:
    """The OTLP/HTTP URL for one signal, from a base or signal-specific endpoint."""
    endpoint = base.rstrip("/")
    if endpoint.endswith(f"/v1/{signal}"):
        return endpoint
    return f"{endpoint}/v1/{signal}"


def init_metrics() -> None:
    """Configure the global MeterProvider with an OTLP/HTTP exporter to the collector."""
    global _meter, _initialized
    if _initialized:
        return
    _initialized = True

    if not HAVE_OTEL:
        logger.info("OpenTelemetry metrics SDK not installed, metrics disabled")
        return

    enabled = _otel("otel_metrics_enabled", "OTEL_METRICS_ENABLED", "true") == "true"
    if not enabled:
        logger.info("OpenTelemetry metrics are disabled")
        return

    endpoint = _otel(
        "otel_exporter_otlp_endpoint", "OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel:4318"
    ).strip()
    metrics_endpoint = os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "").strip()
    target = metrics_endpoint or _signal_endpoint(endpoint, "metrics")
    headers = _parse_otlp_headers(os.getenv("OTEL_EXPORTER_OTLP_HEADERS", "").strip())

    service_name = _otel("otel_service_name", "OTEL_SERVICE_NAME", "rag-platform")
    resource_attrs = _parse_resource_attributes(os.getenv("OTEL_RESOURCE_ATTRIBUTES", ""))
    resource_attrs.setdefault("service.name", service_name)

    try:
        exporter = OTLPMetricExporter(endpoint=target, headers=headers or None)
        reader = PeriodicExportingMetricReader(
            exporter, export_interval_millis=EXPORT_INTERVAL_MS
        )
        provider = MeterProvider(
            resource=Resource.create(resource_attrs), metric_readers=[reader]
        )
        otel_metrics.set_meter_provider(provider)
        _meter = otel_metrics.get_meter(service_name)
        logger.info("OpenTelemetry metrics exporting to %s", target)
    except Exception as exc:  # noqa: BLE001 - metrics are never a startup failure
        logger.warning("OpenTelemetry metrics disabled after export setup error: %s", exc)


def configure_for_test(meter: Any) -> None:
    """Point the recorders at a supplied meter (an in-memory reader in tests)."""
    global _meter, _initialized
    _meter = meter
    _initialized = True
    _instruments.clear()


# The SDK's default boundaries top out at 10s (10 000 ms), so every turn slower than
# that lands in the +Inf bucket and `histogram_quantile` reports 10s. That is below the
# latency budgets the dashboards and alerts use, which would make a >20s alert impossible
# to fire. These advisory boundaries carry the real tail.
_HISTOGRAM_BOUNDARIES: dict[str, list[float]] = {
    # rag.chat.duration is milliseconds.
    "rag.chat.duration": [
        50, 100, 250, 500, 1000, 2000, 3000, 5000, 7500, 10000,
        15000, 20000, 30000, 45000, 60000, 90000, 120000,
    ],
    "rag.stage.duration": [
        10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000,
        20000, 30000, 60000, 120000,
    ],
    # GenAI operation duration is seconds.
    "gen_ai.client.operation.duration": [
        0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 45, 60, 90, 120,
    ],
    # Offline evaluation durations are seconds; a judged row can run for minutes.
    "eval.row.duration": [0.1, 0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200],
    "eval.run.duration": [1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600],
}


def _instrument(kind: str, name: str, *, description: str, unit: str) -> Any:
    if _meter is None:
        return None
    cached = _instruments.get(name)
    if cached is not None:
        return cached
    if kind == "histogram":
        boundaries = _HISTOGRAM_BOUNDARIES.get(name)
        instrument = _meter.create_histogram(
            name,
            description=description,
            unit=unit,
            **(
                {"explicit_bucket_boundaries_advisory": boundaries}
                if boundaries
                else {}
            ),
        )
    else:
        instrument = _meter.create_counter(name, description=description, unit=unit)
    _instruments[name] = instrument
    return instrument


def _histogram(name: str, *, description: str, unit: str = "ms") -> Any:
    return _instrument("histogram", name, description=description, unit=unit)


def _counter(name: str, *, description: str, unit: str = "1") -> Any:
    return _instrument("counter", name, description=description, unit=unit)


def _stage_total(latency_ms: dict[str, Any]) -> float | None:
    stages = [latency_ms.get(k) for k in ("retrieve", "rerank", "generate")]
    values = [float(v) for v in stages if isinstance(v, (int, float)) and v > 0]
    return sum(values) if values else None


def record_chat(
    *,
    latency_ms: dict[str, Any],
    chunks: int,
    retrieval_mode: str,
    rerank_enabled: bool,
    trace_mode: str = "prod",
) -> None:
    """One completed turn: total duration, its stages, and how many passages it used."""
    if not latency_ms:
        return
    attributes = {
        "retrieval_mode": str(retrieval_mode),
        "rerank_enabled": bool(rerank_enabled),
        "trace_mode": str(trace_mode),
    }
    total = _stage_total(latency_ms)
    if total is not None:
        histogram = _histogram(
            "rag.chat.duration", description="End-to-end chat turn duration", unit="ms"
        )
        if histogram is not None:
            histogram.record(total, attributes)

    stages = _histogram(
        "rag.stage.duration", description="Pipeline stage duration", unit="ms"
    )
    if stages is not None:
        for stage in ("retrieve", "rerank", "generate"):
            value = latency_ms.get(stage)
            if isinstance(value, (int, float)) and value > 0:
                stages.record(float(value), {**attributes, "stage": stage})

    chunk_histogram = _histogram(
        "rag.chat.chunks", description="Passages that reached the generator", unit="1"
    )
    if chunk_histogram is not None:
        chunk_histogram.record(max(0, int(chunks)), attributes)


def record_genai_tokens(
    *,
    model: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
) -> None:
    """Token counts on the OTel GenAI metric name, so AI Observability panels read them.

    `gen_ai.client.token.usage` with `gen_ai.token.type` is the convention OpenLIT and Grafana's
    GenAI dashboards query. The model is a label, never part of the name.
    """
    if input_tokens is None and output_tokens is None:
        return
    tokens = _histogram(
        "gen_ai.client.token.usage", description="Tokens per completion", unit="1"
    )
    if tokens is None:
        return
    attributes = {"gen_ai.request.model": str(model or "unknown")}
    if isinstance(input_tokens, int):
        tokens.record(input_tokens, {**attributes, "gen_ai.token.type": "input"})
    if isinstance(output_tokens, int):
        tokens.record(output_tokens, {**attributes, "gen_ai.token.type": "output"})


def record_genai_operation(
    *,
    model: str | None,
    provider: str,
    seconds: float,
    operation: str = "chat",
    error_type: str | None = None,
) -> None:
    """One completion's wall time on the GenAI operation-duration convention.

    `gen_ai.client.operation.duration` is in seconds, unlike the app's millisecond
    histograms, because that is the unit the convention and the GenAI dashboards expect.
    """
    duration = _histogram(
        "gen_ai.client.operation.duration",
        description="GenAI operation duration",
        unit="s",
    )
    if duration is None:
        return
    attributes = {
        "gen_ai.operation.name": operation,
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": str(model or "unknown"),
    }
    if error_type:
        attributes["error.type"] = error_type
    duration.record(max(0.0, float(seconds)), attributes)


def record_llm_error(*, model: str | None, kind: str) -> None:
    counter = _counter("rag.llm.errors", description="LLM failures by kind")
    if counter is not None:
        counter.add(1, {"model": str(model or "unknown"), "kind": str(kind)})


def record_guardrail_block(*, phase: str, guard: str | None) -> None:
    counter = _counter("rag.guardrail.blocks", description="Turns blocked by a guardrail")
    if counter is not None:
        counter.add(1, {"phase": str(phase), "guard": str(guard or "unknown")})


def record_eval_row(*, duration_s: float, strategy: str | None) -> None:
    histogram = _histogram(
        "eval.row.duration", description="Wall time to score one dataset row", unit="s"
    )
    if histogram is not None:
        histogram.record(max(0.0, float(duration_s)), {"strategy": str(strategy or "default")})


def record_eval_run(*, duration_s: float, rows: int, failed_rows: int) -> None:
    histogram = _histogram(
        "eval.run.duration", description="Wall time of one offline evaluation run", unit="s"
    )
    if histogram is not None:
        histogram.record(max(0.0, float(duration_s)), {"rows": str(max(0, rows))})
    if failed_rows:
        counter = _counter("eval.rows.failed", description="Rows that failed to score")
        if counter is not None:
            counter.add(int(failed_rows))


def record_judge_failures(failures: dict[str, str]) -> None:
    """One count per metric whose judge call failed, with its reason.

    Labels are the metric/reason pair, both drawn from fixed vocabularies, so this series
    stays small while still naming which stage is failing.
    """
    if not failures:
        return
    counter = _counter("eval.judge.failures", description="Judge calls that failed")
    if counter is None:
        return
    for metric, reason in failures.items():
        counter.add(1, {"metric": str(metric), "reason": str(reason)})
