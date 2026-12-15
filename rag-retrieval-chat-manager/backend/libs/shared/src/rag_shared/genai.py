"""GenAI client spans and metrics for model calls.

One completion is one CLIENT span on the OpenTelemetry GenAI semantic conventions:
`gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, plus the response
model, finish reasons and token usage once the call returns. The matching metrics use the
GenAI names (`gen_ai.client.operation.duration`, `gen_ai.client.token.usage`), which is
what Grafana's AI Observability dashboards query.

The span carries no prompt or answer text: that lives on the pipeline's turn span, where
the collector's Grafana pipeline redacts it before export.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlparse

from rag_shared.metrics import record_genai_operation

try:
    from opentelemetry import trace
    HAVE_OTEL = True
except ImportError:  # pragma: no cover - the API is a declared dependency
    trace = None
    HAVE_OTEL = False

PROVIDER = "openai"


class _NoopSpan:
    """Stands in for a span when the OpenTelemetry API is not installed."""

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def record_exception(self, exception: BaseException) -> None:
        return None


def _server_attributes(span: Any, base_url: str | None) -> None:
    if not base_url:
        return
    parsed = urlparse(base_url)
    if parsed.hostname:
        span.set_attribute("server.address", parsed.hostname)
    if parsed.port:
        span.set_attribute("server.port", parsed.port)


@contextmanager
def llm_span(
    *,
    model: str,
    provider: str = PROVIDER,
    operation: str = "chat",
    base_url: str | None = None,
) -> Iterator[Any]:
    """A CLIENT span around one completion, with its duration metric recorded on exit."""
    started = time.perf_counter()
    error_type: str | None = None
    if not HAVE_OTEL:
        try:
            yield _NoopSpan()
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            record_genai_operation(
                model=model,
                provider=provider,
                seconds=time.perf_counter() - started,
                operation=operation,
                error_type=error_type,
            )
        return

    # Imported lazily: the tracer's initialisation reads the OTLP settings.
    from rag_shared.tracing import get_tracer

    span = get_tracer().start_span(f"{operation} {model}", kind=trace.SpanKind.CLIENT)
    with trace.use_span(span, end_on_exit=True):
        span.set_attribute("gen_ai.operation.name", operation)
        span.set_attribute("gen_ai.provider.name", provider)
        span.set_attribute("gen_ai.request.model", model)
        _server_attributes(span, base_url)
        try:
            yield span
        except Exception as exc:
            error_type = type(exc).__name__
            span.set_attribute("error.type", error_type)
            span.record_exception(exc)
            raise
        finally:
            record_genai_operation(
                model=model,
                provider=provider,
                seconds=time.perf_counter() - started,
                operation=operation,
                error_type=error_type,
            )
