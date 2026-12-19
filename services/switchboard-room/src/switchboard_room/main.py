"""FastAPI application, public gateway endpoints, and session orchestration."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager, nullcontext
from typing import Annotated
from uuid import uuid4
from weakref import WeakValueDictionary

import httpx
from fastapi import Body, FastAPI, HTTPException
from opentelemetry.sdk.trace import TracerProvider

from switchboard_room.auth import OidcAuthHeaderProvider
from switchboard_room.client import (
    ChimeRegulatorClient,
    EscapementGearClient,
    HttpChimeRegulatorClient,
    HttpEscapementGearClient,
    HttpPendulumCacheClient,
    MockChimeRegulatorClient,
    MockEscapementGearClient,
    MockPendulumCacheClient,
    PendulumCacheClient,
)
from switchboard_room.config import Settings, load_settings
from switchboard_room.field_manual import (
    CHAMBER_TRACE_INDEXER_DEGRADED_LOG,
    STAGE_1_LOGS,
    format_session_resumed_log,
    format_stage_advanced_log,
)
from switchboard_room.models import (
    ActionRequest,
    ActionResponse,
    AttributeValue,
    CachedSessionState,
    InternalProbeRequest,
    InternalTickRequest,
    InternalTickResponse,
    SessionRequest,
    SessionResponse,
    TracesResponse,
    TraceWaterfall,
)
from switchboard_room.stage1 import (
    STAGE_1_TARGETS,
    STAGE_1_TRIM_TARGET,
    assemble_waterfall,
    build_stage_state,
    evaluate_stage1_action,
    initial_gauges_for_state,
    stage1_beat_offset_for_session,
)
from switchboard_room.telemetry import (
    create_tracer_provider,
    flush_tracer_provider,
    record_gauge_attributes,
    strip_gauge_attributes,
)

logger = logging.getLogger(__name__)


class _SessionLockRegistry:
    """Per-session asyncio locks held only while requests are in flight."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def get(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id] = lock
        return lock


async def _call_upstream[T](service_name: str, coro: Awaitable[T]) -> T:
    """Await a downstream service call, mapping httpx timeout/transport errors to 504/502."""
    try:
        return await coro
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Upstream {service_name} request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Upstream {service_name} request failed",
        ) from exc


def _mark_trace_indexer_degraded(waterfall: TraceWaterfall) -> TraceWaterfall:
    """Mark the chime-regulator trace indexing span as ERROR when trace indexing degrades."""
    updated_spans = [
        span.model_copy(
            update={
                "status": "ERROR",
                "attributes": {**span.attributes, "trace.indexed": False},
            }
        )
        if span.service_name == "chime-regulator" and span.operation_name == "POST /internal/traces"
        else span
        for span in waterfall.spans
    ]
    return waterfall.model_copy(update={"spans": updated_spans})


def _update_chime_span_timing(waterfall: TraceWaterfall, chime_index_ms: int) -> TraceWaterfall:
    """Update the returned trace indexing span and root total_duration_ms with measured latency."""
    updated_spans = [
        span.model_copy(update={"duration_ms": chime_index_ms})
        if span.service_name == "chime-regulator" and span.operation_name == "POST /internal/traces"
        else span
        for span in waterfall.spans
    ]
    total_duration_ms = max(
        span.start_offset_ms + span.duration_ms
        for span in updated_spans
        if span.parent_span_id is not None
    )
    updated_spans = [
        span.model_copy(update={"duration_ms": total_duration_ms})
        if span.parent_span_id is None
        else span
        for span in updated_spans
    ]
    return waterfall.model_copy(
        update={
            "total_duration_ms": total_duration_ms,
            "spans": updated_spans,
        }
    )


def _build_cache_client(
    cfg: Settings,
    auth_provider: OidcAuthHeaderProvider,
    http_client: httpx.AsyncClient | None,
) -> PendulumCacheClient:
    if cfg.pendulum_cache_mode == "mock":
        return MockPendulumCacheClient()
    return HttpPendulumCacheClient(
        base_url=cfg.pendulum_cache_url,
        auth_provider=auth_provider,
        timeout_seconds=cfg.downstream_timeout_seconds,
        http_client=http_client,
    )


def _build_escapement_client(
    cfg: Settings,
    auth_provider: OidcAuthHeaderProvider,
    http_client: httpx.AsyncClient | None,
) -> EscapementGearClient:
    if cfg.escapement_gear_mode == "mock":
        return MockEscapementGearClient()
    return HttpEscapementGearClient(
        base_url=cfg.escapement_gear_url,
        auth_provider=auth_provider,
        timeout_seconds=cfg.downstream_timeout_seconds,
        http_client=http_client,
    )


def _build_chime_client(
    cfg: Settings,
    auth_provider: OidcAuthHeaderProvider,
    http_client: httpx.AsyncClient | None,
) -> ChimeRegulatorClient:
    if cfg.chime_regulator_mode == "mock":
        return MockChimeRegulatorClient()
    return HttpChimeRegulatorClient(
        base_url=cfg.chime_regulator_url,
        auth_provider=auth_provider,
        timeout_seconds=cfg.downstream_timeout_seconds,
        http_client=http_client,
    )


def create_app(
    settings: Settings | None = None,
    cache_client: PendulumCacheClient | None = None,
    escapement_client: EscapementGearClient | None = None,
    chime_client: ChimeRegulatorClient | None = None,
    tracer_provider: TracerProvider | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Create and configure the switchboard-room FastAPI application."""
    cfg = settings or load_settings()
    needs_http_client = http_client is None and (
        (cache_client is None and cfg.pendulum_cache_mode != "mock")
        or (escapement_client is None and cfg.escapement_gear_mode != "mock")
        or (chime_client is None and cfg.chime_regulator_mode != "mock")
    )
    owned_http_client = (
        httpx.AsyncClient(timeout=cfg.downstream_timeout_seconds) if needs_http_client else None
    )
    shared_http_client = http_client or owned_http_client
    auth_provider = OidcAuthHeaderProvider(env=cfg.env)

    cache = cache_client or _build_cache_client(cfg, auth_provider, shared_http_client)
    escapement = escapement_client or _build_escapement_client(
        cfg, auth_provider, shared_http_client
    )
    chime = chime_client or _build_chime_client(cfg, auth_provider, shared_http_client)
    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("switchboard-room")
    session_locks = _SessionLockRegistry()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned_http_client is not None:
                await owned_http_client.aclose()

    app = FastAPI(
        title="The Clock Tower — switchboard-room",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.cache_client = cache
    app.state.escapement_client = escapement
    app.state.chime_client = chime
    app.state.tracer_provider = provider

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/session", response_model=SessionResponse)
    async def create_or_resume_session(
        body: Annotated[SessionRequest | None, Body()] = None,
    ) -> SessionResponse:
        req = body or SessionRequest()
        try:
            with tracer.start_as_current_span("switchboard.session") as otel_span:
                async with (
                    session_locks.get(req.session_id)
                    if req.session_id is not None
                    else nullcontext()
                ):
                    existing = (
                        await _call_upstream("pendulum-cache", cache.get_state(req.session_id))
                        if req.session_id is not None
                        else None
                    )
                    if existing is None:
                        session_id = req.session_id or f"sess-{uuid4().hex[:12]}"
                        cached = CachedSessionState(
                            session_id=session_id,
                            stage_id=1,
                            warm_targets=[],
                            calibrated_targets=[],
                            calibration_values={},
                            stage_completed=False,
                        )
                        await _call_upstream("pendulum-cache", cache.set_state(session_id, cached))
                        logs = list(STAGE_1_LOGS.session_init)
                    else:
                        cached = existing
                        warm_count = sum(
                            1 for target in STAGE_1_TARGETS if target in cached.warm_targets
                        )
                        logs = [
                            format_session_resumed_log(
                                stage_id=cached.stage_id,
                                warm_count=warm_count,
                                total_targets=len(STAGE_1_TARGETS),
                                stage_completed=cached.stage_completed,
                            )
                        ]
                        if req.advance_stage and cached.stage_completed and cached.stage_id < 5:
                            cached = CachedSessionState(
                                session_id=cached.session_id,
                                stage_id=cached.stage_id + 1,
                                warm_targets=[],
                                calibrated_targets=[],
                                calibration_values={},
                                stage_completed=False,
                            )
                            await _call_upstream(
                                "pendulum-cache", cache.set_state(cached.session_id, cached)
                            )
                            logs = [format_stage_advanced_log(cached.stage_id)]

                gauges = initial_gauges_for_state(cached)
                if existing is None:
                    recent_traces: list[TraceWaterfall] = []
                else:
                    try:
                        traces_resp = await chime.get_traces(cached.session_id)
                        recent_traces = traces_resp.traces[:5]
                    except httpx.HTTPError:
                        logger.warning(
                            "Failed to fetch recent traces from chime-regulator for session %s; "
                            "degrading gracefully",
                            cached.session_id,
                            exc_info=True,
                        )
                        recent_traces = []

                otel_span.set_attribute("session.id", cached.session_id)
                otel_span.set_attribute("stage.id", cached.stage_id)
                record_gauge_attributes(otel_span, gauges)
                stripped_traces = [strip_gauge_attributes(trace) for trace in recent_traces]

                return SessionResponse(
                    session_id=cached.session_id,
                    state=build_stage_state(
                        cached=cached,
                        selected_target="chime-regulator",
                        chamber_logs=logs,
                    ),
                    gauges=gauges,
                    recent_traces=stripped_traces,
                )
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.post("/api/action", response_model=ActionResponse)
    async def execute_action(body: ActionRequest) -> ActionResponse:
        try:
            with tracer.start_as_current_span("switchboard.action") as otel_span:
                otel_span.set_attribute("session.id", body.session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("action.type", body.action)
                otel_span.set_attribute("action.target", body.target)
                otel_span.set_attribute("action.value", body.value)

                async with session_locks.get(body.session_id):
                    action_started = time.perf_counter()
                    cache_start_offset_ms = max(
                        0, int(round((time.perf_counter() - action_started) * 1000))
                    )
                    cache_started = time.perf_counter()
                    cached = await _call_upstream(
                        "pendulum-cache", cache.get_state(body.session_id)
                    )
                    cache_lookup_ms = max(
                        1, int(round((time.perf_counter() - cache_started) * 1000))
                    )
                    if cached is None:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Session '{body.session_id}' not found",
                        )

                    is_warm = (
                        body.target == "switchboard-room" or body.target in cached.warm_targets
                    )
                    target_start_offset_ms = max(
                        cache_start_offset_ms + cache_lookup_ms,
                        int(round((time.perf_counter() - action_started) * 1000)),
                    )
                    target_started = time.perf_counter()
                    if body.action == "PROBE" and body.target in STAGE_1_TARGETS:
                        probe_req = InternalProbeRequest(
                            session_id=body.session_id,
                            stage_id=body.stage_id,
                            is_warm=is_warm,
                        )
                        if body.target == "pendulum-cache":
                            probe_resp = await _call_upstream(
                                "pendulum-cache", cache.probe(probe_req)
                            )
                        elif body.target == "chime-regulator":
                            probe_resp = await _call_upstream(
                                "chime-regulator", chime.probe(probe_req)
                            )
                        else:
                            probe_resp = await _call_upstream(
                                "escapement-gear", escapement.probe(probe_req)
                            )
                        measured_target_ms = max(
                            1, int(round((time.perf_counter() - target_started) * 1000))
                        )
                        target_duration_ms = max(probe_resp.duration_ms, measured_target_ms)
                        tick_resp = InternalTickResponse(
                            duration_ms=target_duration_ms,
                            cold_start=probe_resp.cold_start,
                            status=probe_resp.status,
                            message=probe_resp.message,
                            span=probe_resp.span.model_copy(
                                update={"duration_ms": target_duration_ms}
                            ),
                        )
                    else:
                        tick_resp = await _call_upstream(
                            "escapement-gear",
                            escapement.tick(
                                InternalTickRequest(
                                    session_id=body.session_id,
                                    stage_id=body.stage_id,
                                    action=body.action,
                                    target=body.target,
                                    value=body.value,
                                    is_warm=is_warm,
                                )
                            ),
                        )

                    updated_cached, gauges, status, log_line = evaluate_stage1_action(
                        cached=cached,
                        action=body.action,
                        target=body.target,
                        value=body.value,
                        tick_resp=tick_resp,
                    )
                    await _call_upstream(
                        "pendulum-cache", cache.set_state(body.session_id, updated_cached)
                    )

                span_ctx = otel_span.get_span_context()
                trace_id = f"{span_ctx.trace_id:032x}" if span_ctx.trace_id != 0 else uuid4().hex
                chime_start_offset_ms = max(
                    target_start_offset_ms + tick_resp.duration_ms,
                    int(round((time.perf_counter() - action_started) * 1000)),
                )
                extra_tick_attributes: dict[str, AttributeValue] | None = None
                if (
                    body.action == "PROBE"
                    and body.target == STAGE_1_TRIM_TARGET
                    and tick_resp.cold_start
                ):
                    extra_tick_attributes = {
                        "escapement.beat_offset": stage1_beat_offset_for_session(body.session_id)
                    }
                waterfall = assemble_waterfall(
                    trace_id=trace_id,
                    action=body.action,
                    target=body.target,
                    status=status,
                    gauges=gauges,
                    tick_resp=tick_resp,
                    cache_lookup_ms=cache_lookup_ms,
                    cache_start_offset_ms=cache_start_offset_ms,
                    tick_start_offset_ms=target_start_offset_ms,
                    chime_start_offset_ms=chime_start_offset_ms,
                    extra_tick_attributes=extra_tick_attributes,
                )
                record_gauge_attributes(otel_span, gauges, waterfall)

                chamber_logs = [log_line]
                chime_started = time.perf_counter()
                try:
                    await chime.record_trace(body.session_id, waterfall)
                except httpx.HTTPError:
                    logger.warning(
                        "Failed to index trace in chime-regulator for session %s; "
                        "degrading gracefully",
                        body.session_id,
                        exc_info=True,
                    )
                    chamber_logs.append(CHAMBER_TRACE_INDEXER_DEGRADED_LOG)
                    waterfall = _mark_trace_indexer_degraded(waterfall)
                chime_index_ms = max(1, int(round((time.perf_counter() - chime_started) * 1000)))
                waterfall = _update_chime_span_timing(waterfall, chime_index_ms)

                state = build_stage_state(
                    cached=updated_cached,
                    selected_target=body.target,
                    chamber_logs=chamber_logs,
                )
                stripped_trace = strip_gauge_attributes(waterfall)
                return ActionResponse(
                    session_id=body.session_id,
                    state=state,
                    gauges=gauges,
                    latest_trace=stripped_trace,
                )
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.get("/api/traces/{session_id}", response_model=TracesResponse)
    async def get_traces(session_id: str) -> TracesResponse:
        try:
            with tracer.start_as_current_span("switchboard.traces") as otel_span:
                otel_span.set_attribute("session.id", session_id)
                try:
                    resp = await chime.get_traces(session_id)
                except httpx.HTTPError:
                    logger.warning(
                        "Failed to fetch traces from chime-regulator for session %s; "
                        "degrading gracefully",
                        session_id,
                        exc_info=True,
                    )
                    return TracesResponse(session_id=session_id, traces=[])

                if not resp.traces:
                    cached = await _call_upstream("pendulum-cache", cache.get_state(session_id))
                    if cached is None:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Session '{session_id}' not found",
                        )

                stripped_traces = [strip_gauge_attributes(trace) for trace in resp.traces[:5]]
                return TracesResponse(session_id=resp.session_id, traces=stripped_traces)
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    return app


app = create_app()
