"""OpenTelemetry setup and synchronous span flushing for escapement-gear."""

from __future__ import annotations

import logging

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from escapement_gear.config import Settings

logger = logging.getLogger(__name__)


def create_tracer_provider(settings: Settings) -> TracerProvider:
    """Initialize an OpenTelemetry TracerProvider with optional OTLP/HTTP export."""
    resource = Resource.create({"service.name": settings.otel_service_name})
    provider = TracerProvider(resource=resource)

    endpoint = settings.otel_exporter_otlp_endpoint
    if endpoint or settings.honeycomb_api_key:
        headers: dict[str, str] = {}
        if settings.honeycomb_api_key:
            headers["x-honeycomb-team"] = settings.honeycomb_api_key
            endpoint = endpoint or "https://api.honeycomb.io/v1/traces"
        exporter = OTLPSpanExporter(endpoint=endpoint, headers=headers or None)
        provider.add_span_processor(BatchSpanProcessor(exporter))

    return provider


def flush_tracer_provider(provider: TracerProvider, timeout_millis: int = 1500) -> None:
    """Synchronously flush pending spans with a bounded timeout so Cloud Run does not hang."""
    try:
        provider.force_flush(timeout_millis=timeout_millis)
    except Exception:
        logger.warning("Failed to flush OpenTelemetry TracerProvider", exc_info=True)
