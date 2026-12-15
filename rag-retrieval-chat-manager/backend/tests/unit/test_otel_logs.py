from __future__ import annotations

import logging

from rag_shared import logs


def test_bearer_token_is_redacted():
    text = logs.redact("Authorization: Bearer abc123.def")

    assert "abc123.def" not in text
    assert "[redacted]" in text


def test_key_value_secrets_are_redacted():
    text = logs.redact('api_key="sk-secret" token=abc123 password=hunter2')

    assert "sk-secret" not in text
    assert "abc123" not in text
    assert "hunter2" not in text


def test_long_message_is_truncated():
    text = logs.redact("x" * (logs.MAX_LOG_CHARS + 500))

    assert len(text) < logs.MAX_LOG_CHARS + 100
    assert text.endswith("[truncated]")


def test_filter_rewrites_the_record_in_place():
    record = logging.LogRecord(
        "rag", logging.INFO, __file__, 1, "upstream said token=%s", ("sk-leaked",), None
    )

    logs.RedactingFilter().filter(record)

    assert "sk-leaked" not in record.getMessage()
    assert record.args is None


def test_logs_endpoint_appends_once():
    assert logs.logs_endpoint("http://otel:4318") == "http://otel:4318/v1/logs"
    assert (
        logs.logs_endpoint("http://otel:4318/v1/logs")
        == "http://otel:4318/v1/logs"
    )


def test_init_logs_is_inert_when_disabled(monkeypatch):
    monkeypatch.setenv("OTEL_LOGS_ENABLED", "false")

    logs.init_logs()

    assert logs._initialized is False
