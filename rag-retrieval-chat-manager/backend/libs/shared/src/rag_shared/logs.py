"""OTLP log export, with the same collector route as traces and metrics.

Every process log line is also sent to the collector's `/v1/logs`, where the collector's
`logs` pipeline forwards it to Grafana (and debug). The SDK's `LoggingHandler` stamps the
active trace and span ids onto the record, so Grafana can jump from a log line to its
trace.

Prompts and answers are not logged as a rule. The filter still redacts the two shapes that
do leak in practice - bearer tokens and `api_key`/`password` pairs - and truncates an
over-long message so one stack trace cannot carry a document into the log backend.
"""

from __future__ import annotations

import logging
import os
import re

from rag_shared.tracing import _otel, _parse_otlp_headers, _parse_resource_attributes

logger = logging.getLogger(__name__)

MAX_LOG_CHARS = 8000

_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization:\s*bearer\s+)\S+"),
    re.compile(r"(?i)((?:api[_-]?key|token|password)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}\]]+"),
)

_initialized = False
_provider = None


def logs_endpoint(endpoint: str) -> str:
    """Normalize an OTLP base URL or a logs URL to a `/v1/logs` HTTP endpoint."""
    base = endpoint.rstrip("/")
    if base.endswith("/v1/logs"):
        return base
    return f"{base}/v1/logs"


def redact(message: str) -> str:
    """Redact credentials and truncate an over-long message."""
    text = message
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(r"\1[redacted]", text)
    if len(text) > MAX_LOG_CHARS:
        text = text[:MAX_LOG_CHARS] + "… [truncated]"
    return text


class RedactingFilter(logging.Filter):
    """Runs before the OTel handler formats a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken %-format is the handler's problem, not ours
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = None
        return True


def init_logs() -> None:
    """Attach an OTLP log handler to the root logger once per process.

    Inert when `OTEL_LOGS_ENABLED` is false or the log exporter is not installed: a log
    backend must never be able to stop the service from starting.
    """
    global _initialized, _provider
    if _initialized:
        return
    if _otel("otel_logs_enabled", "OTEL_LOGS_ENABLED", "true").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return

    try:
        from opentelemetry._logs import set_logger_provider
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource
    except ImportError as exc:  # pragma: no cover - the SDK is a declared dependency
        logger.warning("OTLP log export disabled: %s", exc)
        return

    endpoint = _otel(
        "otel_exporter_otlp_endpoint", "OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel:4318"
    ).strip()
    target = logs_endpoint(os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "").strip() or endpoint)
    service_name = _otel("otel_service_name", "OTEL_SERVICE_NAME", "rag-platform")
    exporter = OTLPLogExporter(
        endpoint=target,
        headers=_parse_otlp_headers(os.getenv("OTEL_EXPORTER_OTLP_HEADERS", "")),
    )
    resource_attrs = _parse_resource_attributes(os.getenv("OTEL_RESOURCE_ATTRIBUTES", ""))
    resource_attrs.setdefault("service.name", service_name)
    provider = LoggerProvider(resource=Resource.create(resource_attrs))
    provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
    set_logger_provider(provider)

    handler = LoggingHandler(level=logging.NOTSET, logger_provider=provider)
    handler.addFilter(RedactingFilter())
    logging.getLogger().addHandler(handler)
    _provider = provider
    _initialized = True
