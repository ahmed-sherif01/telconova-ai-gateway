import logging
import os
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from common.logging import configure_logging
from common.request_id import RequestIdMiddleware

logger = logging.getLogger(__name__)

_EXCLUDED_URLS = "healthz,readyz,metrics"


def setup_telemetry(service: str, app: Any | None = None, log_level: str | None = None) -> None:
    """Configure JSON logs, tracing and log export for one service.

    OTLP export is enabled only when OTEL_EXPORTER_OTLP_ENDPOINT is set, so unit tests and
    local runs work without a collector. Request and response bodies are never captured.
    """
    configure_logging(service, log_level or os.environ.get("LOG_LEVEL", "INFO"))
    resource = Resource.create({"service.name": service})
    provider = TracerProvider(resource=resource)
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")

    if endpoint:
        from opentelemetry._logs import set_logger_provider
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.logging.handler import LoggingHandler
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        log_provider = LoggerProvider(resource=resource)
        log_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        set_logger_provider(log_provider)
        logging.getLogger().addHandler(LoggingHandler(logger_provider=log_provider))

    trace.set_tracer_provider(provider)

    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

    HTTPXClientInstrumentor().instrument()  # type: ignore[no-untyped-call]

    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        app.add_middleware(RequestIdMiddleware)
        FastAPIInstrumentor.instrument_app(app, excluded_urls=_EXCLUDED_URLS)

    logger.info("telemetry configured", extra={"otlp_export": bool(endpoint)})
