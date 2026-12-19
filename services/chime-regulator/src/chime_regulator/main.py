"""FastAPI application and internal trace indexing endpoints for chime-regulator."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import redis.asyncio as redis_async
from fastapi import FastAPI, Request
from opentelemetry import propagate
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider

from chime_regulator.config import Settings, load_settings
from chime_regulator.models import (
    InternalProbeRequest,
    InternalProbeResponse,
    Span,
    TracesResponse,
    TraceWaterfall,
)
from chime_regulator.telemetry import create_tracer_provider, flush_tracer_provider
from chime_regulator.trace_store import RedisTraceStore, TraceStore

CLOCKTOWER_TRACEPARENT_HEADER = "x-clocktower-traceparent"


def _extract_parent_context(request: Request) -> Context:
    custom_traceparent = request.headers.get(CLOCKTOWER_TRACEPARENT_HEADER)
    carrier = {"traceparent": custom_traceparent} if custom_traceparent else dict(request.headers)
    return propagate.extract(carrier)


def create_app(
    settings: Settings | None = None,
    trace_store: TraceStore | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    """Create and configure the chime-regulator FastAPI application."""
    cfg = settings or load_settings()
    redis_client: redis_async.Redis | None = None
    if trace_store is None:
        redis_client = redis_async.from_url(  # type: ignore[no-untyped-call]
            cfg.redis_url,
            decode_responses=False,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        store: TraceStore = RedisTraceStore(
            client=redis_client,
            max_traces=cfg.trace_history_limit,
            ttl_seconds=cfg.trace_ttl_seconds,
        )
    else:
        store = trace_store

    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("chime-regulator")
    boot_warmed = False

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if redis_client is not None:
                await redis_client.aclose()

    app = FastAPI(
        title="The Clock Tower — chime-regulator",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.trace_store = store
    app.state.tracer_provider = provider

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/internal/probe", response_model=InternalProbeResponse)
    async def internal_probe(
        body: InternalProbeRequest,
        request: Request,
    ) -> InternalProbeResponse:
        nonlocal boot_warmed
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "chime_regulator.probe",
                context=parent_ctx,
            ) as otel_span:
                is_process_cold = not boot_warmed
                boot_warmed = True
                cold_start = is_process_cold or not body.is_warm

                delay_ms = (
                    0
                    if is_process_cold
                    else (
                        max(0, cfg.cold_start_delay_ms)
                        if cold_start
                        else max(0, cfg.warm_baseline_delay_ms)
                    )
                )
                started = time.perf_counter()
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                duration_ms = max(delay_ms, elapsed_ms) if delay_ms > 0 else max(1, elapsed_ms)

                otel_span.set_attribute("container.cold_start", cold_start)
                otel_span.set_attribute("session.id", body.session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("target.warm", True)
                otel_span.set_attribute("probe.duration_ms", duration_ms)

                span_ctx = otel_span.get_span_context()
                span_id = f"{span_ctx.span_id:016x}" if span_ctx.span_id != 0 else uuid4().hex[:16]
                state_label = "cold-start" if cold_start else "warm"
                span = Span(
                    span_id=span_id,
                    parent_span_id=None,
                    service_name="chime-regulator",
                    operation_name="probe.chime-regulator",
                    start_offset_ms=0,
                    duration_ms=duration_ms,
                    status="OK",
                    attributes={
                        "container.cold_start": cold_start,
                        "target.warm": True,
                    },
                )
                return InternalProbeResponse(
                    duration_ms=duration_ms,
                    cold_start=cold_start,
                    status="OK",
                    message=f"PROBE chime-regulator: {state_label} response recorded.",
                    span=span,
                )
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.post("/internal/traces/{session_id}", response_model=TracesResponse)
    async def record_trace(
        session_id: str,
        body: TraceWaterfall,
        request: Request,
    ) -> TracesResponse:
        nonlocal boot_warmed
        boot_warmed = True
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "chime_regulator.record_trace",
                context=parent_ctx,
            ) as otel_span:
                otel_span.set_attribute("session.id", session_id)
                otel_span.set_attribute("trace.id", body.trace_id)
                otel_span.set_attribute("action.type", body.action)
                otel_span.set_attribute("action.target", body.target)
                indexed = await store.append_trace(session_id, body)
                otel_span.set_attribute("trace.indexed", indexed)
                traces = await store.get_traces(session_id)
                return TracesResponse(session_id=session_id, traces=traces[:5])
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.get("/internal/traces/{session_id}", response_model=TracesResponse)
    async def get_traces(session_id: str, request: Request) -> TracesResponse:
        nonlocal boot_warmed
        boot_warmed = True
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "chime_regulator.get_traces",
                context=parent_ctx,
            ) as otel_span:
                otel_span.set_attribute("session.id", session_id)
                traces = await store.get_traces(session_id)
                return TracesResponse(session_id=session_id, traces=traces[:5])
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    return app


app = create_app()
