from __future__ import annotations

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from rag_shared.genai import llm_span


@pytest.fixture()
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr("rag_shared.tracing.get_tracer", lambda: tracer)
    yield exporter
    provider.shutdown()


def test_completion_span_is_a_client_span_with_genai_attributes(spans):
    with llm_span(model="cc-deepseek-v4-flash", base_url="http://litellm:4000") as span:
        span.set_attribute("gen_ai.response.model", "cc-deepseek-v4-flash")

    (recorded,) = spans.get_finished_spans()
    attributes = dict(recorded.attributes)
    assert recorded.name == "chat cc-deepseek-v4-flash"
    assert recorded.kind is SpanKind.CLIENT
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.provider.name"] == "openai"
    assert attributes["gen_ai.request.model"] == "cc-deepseek-v4-flash"
    assert attributes["gen_ai.response.model"] == "cc-deepseek-v4-flash"
    assert attributes["server.address"] == "litellm"
    assert attributes["server.port"] == 4000


def test_failure_marks_the_span_and_reraises(spans):
    with pytest.raises(RuntimeError, match="deadline"):
        with llm_span(model="m"):
            raise RuntimeError("deadline")

    (recorded,) = spans.get_finished_spans()
    assert dict(recorded.attributes)["error.type"] == "RuntimeError"
    assert recorded.status.is_ok is False


def test_no_prompt_or_answer_is_put_on_the_span(spans):
    with llm_span(model="m"):
        pass

    (recorded,) = spans.get_finished_spans()
    attributes = dict(recorded.attributes)
    assert "input.value" not in attributes
    assert "output.value" not in attributes
