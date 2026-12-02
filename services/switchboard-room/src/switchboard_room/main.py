"""FastAPI application, public gateway endpoints, and session orchestration."""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import uuid4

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
    CHAMBER_SESSION_INIT_LOGS,
    CHAMBER_TRACE_INDEXER_DEGRADED_LOG,
    format_session_resumed_log,
    format_stage_advanced_log,
)
from switchboard_room.models import (
    ActionRequest,
    ActionResponse,
    CachedSessionState,
    InternalTickRequest,
    InternalTickResponse,
    SessionRequest,
    SessionResponse,
    TracesResponse,
    TraceWaterfall,
)
from switchboard_room.stage1 import (
    STAGE_1_TARGETS,
    assemble_waterfall,
    build_stage_state,
    evaluate_stage1_action,
    initial_gauges_for_state,
)
from switchboard_room.telemetry import (
    create_tracer_provider,
    flush_tracer_provider,
    record_gauge_attributes,
    strip_gauge_attributes,
)

logger = logging.getLogger(__name__)


async def _get_cached_state(
    cache: PendulumCacheClient,
    session_id: str,
) -> CachedSessionState | None:
    """Fetch session state from pendulum-cache, mapping HTTP errors to 502/504."""
    try:
        return await cache.get_state(session_id)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Upstream pendulum-cache request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail="Upstream pendulum-cache request failed",
        ) from exc


async def _set_cached_state(
    cache: PendulumCacheClient,
    session_id: str,
    state: CachedSessionState,
) -> CachedSessionState:
    """Persist session state to pendulum-cache, mapping HTTP errors to 502/504."""
    try:
        return await cache.set_state(session_id, state)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Upstream pendulum-cache request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail="Upstream pendulum-cache request failed",
        ) from exc


async def _tick_escapement(
    escapement: EscapementGearClient,
    request: InternalTickRequest,
) -> InternalTickResponse:
    """Invoke escapement-gear /internal/tick, mapping HTTP errors to 502/504."""
    try:
        return await escapement.tick(request)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Upstream escapement-gear request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail="Upstream escapement-gear request failed",
        ) from exc


def _mark_trace_indexer_degraded(waterfall: TraceWaterfall) -> TraceWaterfall:
    """Mark the chime-regulator child span as ERROR when trace indexing degrades."""
    updated_spans = [
        span.model_copy(
            update={
                "status": "ERROR",
                "attributes": {**span.attributes, "trace.indexed": False},
            }
        )
        if span.service_name == "chime-regulator"
        else span
        for span in waterfall.spans
    ]
    return waterfall.model_copy(update={"spans": updated_spans})


def _build_cache_client(cfg: Settings) -> PendulumCacheClient:
    if cfg.pendulum_cache_mode == "mock":
        return MockPendulumCacheClient()
    return HttpPendulumCacheClient(
        base_url=cfg.pendulum_cache_url,
        auth_provider=OidcAuthHeaderProvider(env=cfg.env),
        timeout_seconds=cfg.downstream_timeout_seconds,
    )


def _build_escapement_client(cfg: Settings) -> EscapementGearClient:
    if cfg.escapement_gear_mode == "mock":
        return MockEscapementGearClient()
    return HttpEscapementGearClient(
        base_url=cfg.escapement_gear_url,
        auth_provider=OidcAuthHeaderProvider(env=cfg.env),
        timeout_seconds=cfg.downstream_timeout_seconds,
    )


def _build_chime_client(cfg: Settings) -> ChimeRegulatorClient:
    if cfg.chime_regulator_mode == "mock":
        return MockChimeRegulatorClient()
    return HttpChimeRegulatorClient(
        base_url=cfg.chime_regulator_url,
        auth_provider=OidcAuthHeaderProvider(env=cfg.env),
        timeout_seconds=cfg.downstream_timeout_seconds,
    )


def create_app(
    settings: Settings | None = None,
    cache_client: PendulumCacheClient | None = None,
    escapement_client: EscapementGearClient | None = None,
    chime_client: ChimeRegulatorClient | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    """Create and configure the switchboard-room FastAPI application."""
    cfg = settings or load_settings()
    cache = cache_client or _build_cache_client(cfg)
    escapement = escapement_client or _build_escapement_client(cfg)
    chime = chime_client or _build_chime_client(cfg)
    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("switchboard-room")

    app = FastAPI(
        title="The Clock Tower — switchboard-room",
        version="0.1.0",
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
                existing = (
                    await _get_cached_state(cache, req.session_id)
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
                    await _set_cached_state(cache, session_id, cached)
                    logs = list(CHAMBER_SESSION_INIT_LOGS)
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
                        await _set_cached_state(cache, cached.session_id, cached)
                        logs = [format_stage_advanced_log(cached.stage_id)]

                gauges = initial_gauges_for_state(cached)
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
                        slider_value=50,
                        chamber_logs=logs,
                    ),
                    gauges=gauges,
                    recent_traces=stripped_traces,
                )
        finally:
            flush_tracer_provider(provider)

    @app.post("/api/action", response_model=ActionResponse)
    async def execute_action(body: ActionRequest) -> ActionResponse:
        try:
            with tracer.start_as_current_span("switchboard.action") as otel_span:
                otel_span.set_attribute("session.id", body.session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("action.type", body.action)
                otel_span.set_attribute("action.target", body.target)
                otel_span.set_attribute("action.value", body.value)

                cached = await _get_cached_state(cache, body.session_id)
                if cached is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Session '{body.session_id}' not found",
                    )

                is_warm = body.target in cached.warm_targets
                tick_resp = await _tick_escapement(
                    escapement,
                    InternalTickRequest(
                        session_id=body.session_id,
                        stage_id=body.stage_id,
                        action=body.action,
                        target=body.target,
                        value=body.value,
                        is_warm=is_warm,
                    ),
                )

                updated_cached, gauges, status, log_line = evaluate_stage1_action(
                    cached=cached,
                    action=body.action,
                    target=body.target,
                    value=body.value,
                    tick_resp=tick_resp,
                )
                await _set_cached_state(cache, body.session_id, updated_cached)

                span_ctx = otel_span.get_span_context()
                trace_id = f"{span_ctx.trace_id:032x}" if span_ctx.trace_id != 0 else uuid4().hex
                waterfall = assemble_waterfall(
                    trace_id=trace_id,
                    action=body.action,
                    target=body.target,
                    status=status,
                    gauges=gauges,
                    tick_resp=tick_resp,
                )
                record_gauge_attributes(otel_span, gauges, waterfall)

                chamber_logs = [log_line]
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

                state = build_stage_state(
                    cached=updated_cached,
                    selected_target=body.target,
                    slider_value=body.value,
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
            flush_tracer_provider(provider)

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
                    cached = await _get_cached_state(cache, session_id)
                    if cached is None:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Session '{session_id}' not found",
                        )

                stripped_traces = [strip_gauge_attributes(trace) for trace in resp.traces[:5]]
                return TracesResponse(session_id=resp.session_id, traces=stripped_traces)
        finally:
            flush_tracer_provider(provider)

    return app


app = create_app()
