"""FastAPI application and internal endpoints for escapement-gear."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from fastapi import FastAPI, Request
from opentelemetry import propagate
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider

from escapement_gear.config import Settings, load_settings
from escapement_gear.models import (
    InternalProbeRequest,
    InternalProbeResponse,
    InternalTickRequest,
    InternalTickResponse,
    Span,
)
from escapement_gear.telemetry import create_tracer_provider, flush_tracer_provider
from escapement_gear.timing import EscapementTimingEngine

CLOCKTOWER_TRACEPARENT_HEADER = "x-clocktower-traceparent"


def _extract_parent_context(request: Request) -> Context:
    custom_traceparent = request.headers.get(CLOCKTOWER_TRACEPARENT_HEADER)
    carrier = {"traceparent": custom_traceparent} if custom_traceparent else dict(request.headers)
    return propagate.extract(carrier)


def create_app(
    settings: Settings | None = None,
    tracer_provider: TracerProvider | None = None,
    timing_engine: EscapementTimingEngine | None = None,
) -> FastAPI:
    """Create and configure the escapement-gear FastAPI application."""
    cfg = settings or load_settings()
    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("escapement-gear")
    engine = timing_engine or EscapementTimingEngine(
        cold_start_delay_ms=cfg.cold_start_delay_ms,
        warm_baseline_delay_ms=cfg.warm_baseline_delay_ms,
    )

    app = FastAPI(
        title="The Clock Tower — escapement-gear",
        version="0.1.0",
    )
    app.state.settings = cfg
    app.state.tracer_provider = provider
    app.state.timing_engine = engine

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/internal/probe", response_model=InternalProbeResponse)
    async def internal_probe(
        request: Request,
        body: InternalProbeRequest,
    ) -> InternalProbeResponse:
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "escapement_gear.probe",
                context=parent_ctx,
            ) as otel_span:
                duration_ms, cold_start, status, message = await engine.probe(body)
                otel_span.set_attribute("container.cold_start", cold_start)
                otel_span.set_attribute("session.id", body.session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("target.warm", True)
                otel_span.set_attribute("probe.duration_ms", duration_ms)

                span_ctx = otel_span.get_span_context()
                span_id = f"{span_ctx.span_id:016x}" if span_ctx.span_id != 0 else uuid4().hex[:16]
                span = Span(
                    span_id=span_id,
                    parent_span_id=None,
                    service_name="escapement-gear",
                    operation_name="probe.escapement-gear",
                    start_offset_ms=0,
                    duration_ms=duration_ms,
                    status=status,
                    attributes={
                        "container.cold_start": cold_start,
                        "target.warm": True,
                    },
                )
                return InternalProbeResponse(
                    duration_ms=duration_ms,
                    cold_start=cold_start,
                    status=status,
                    message=message,
                    span=span,
                )
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.post("/internal/tick", response_model=InternalTickResponse)
    async def internal_tick(request: Request, body: InternalTickRequest) -> InternalTickResponse:
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "escapement_gear.tick",
                context=parent_ctx,
            ) as otel_span:
                duration_ms, cold_start, status, message = await engine.tick(body)
                target_warm = body.is_warm or body.action == "PROBE"

                otel_span.set_attribute("container.cold_start", cold_start)
                otel_span.set_attribute("session.id", body.session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("action.type", body.action)
                otel_span.set_attribute("action.target", body.target)
                otel_span.set_attribute("action.value", body.value)
                otel_span.set_attribute("target.warm", target_warm)
                otel_span.set_attribute("tick.duration_ms", duration_ms)

                span_ctx = otel_span.get_span_context()
                span_id = f"{span_ctx.span_id:016x}" if span_ctx.span_id != 0 else uuid4().hex[:16]

                span = Span(
                    span_id=span_id,
                    parent_span_id=None,
                    service_name="escapement-gear",
                    operation_name=f"{body.action.lower()}.{body.target}",
                    start_offset_ms=0,
                    duration_ms=duration_ms,
                    status=status,
                    attributes={
                        "container.cold_start": cold_start,
                        "target.warm": target_warm,
                        "action.value": body.value,
                    },
                )

                return InternalTickResponse(
                    duration_ms=duration_ms,
                    cold_start=cold_start,
                    status=status,
                    message=message,
                    span=span,
                )
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    return app


app = create_app()
