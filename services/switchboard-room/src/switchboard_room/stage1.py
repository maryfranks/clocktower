"""Stage 1 evaluation logic, gauge physics, and waterfall assembly."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

from switchboard_room.field_manual import (
    STAGE_1_LOGS,
    STAGE_1_MANUAL,
    format_calibrate_log,
    format_engage_failed_log,
    format_engage_uncalibrated_log,
    format_probe_log,
    format_switchboard_probe_blocked_log,
)
from switchboard_room.models import (
    AttributeValue,
    CachedSessionState,
    ControlAction,
    GaugeReadings,
    InternalTickResponse,
    Span,
    SpanStatus,
    StageState,
    SubsystemTarget,
    TraceWaterfall,
)

STAGE_1_TARGETS: list[SubsystemTarget] = [
    "chime-regulator",
    "escapement-gear",
    "pendulum-cache",
]

STAGE_1_DISPLAY_TARGETS: list[SubsystemTarget] = [
    "switchboard-room",
    "chime-regulator",
    "escapement-gear",
    "pendulum-cache",
]

STAGE_1_TRIM_TARGET: SubsystemTarget = "escapement-gear"


def stage1_beat_offset_for_session(session_id: str) -> int:
    """Derive a deterministic Stage 1 escapement beat offset (0-100, step 5) for a session."""
    digest = hashlib.sha256(f"stage1:escapement:{session_id}".encode()).digest()
    candidates = [step for step in range(0, 101, 5) if step != 50]
    return candidates[digest[0] % len(candidates)]


def _stage1_trim_satisfied(
    session_id: str,
    calibrated_targets: list[SubsystemTarget],
    calibration_values: dict[str, int],
) -> bool:
    """Return True when escapement-gear is calibrated to the session's trace beat offset."""
    expected = stage1_beat_offset_for_session(session_id)
    return (
        STAGE_1_TRIM_TARGET in calibrated_targets
        and calibration_values.get(STAGE_1_TRIM_TARGET) == expected
    )


def _stage1_warm_count(warm_targets: list[SubsystemTarget]) -> int:
    """Count how many required Stage 1 targets are currently warm."""
    return sum(1 for target in STAGE_1_TARGETS if target in warm_targets)


def initial_gauges_for_state(cached: CachedSessionState) -> GaugeReadings:
    """Compute baseline analog gauge readings from a CachedSessionState."""
    if cached.stage_completed:
        return GaugeReadings(
            mains_tension=55.0,
            resonance_drag=12.0,
            reserve_pressure=85.0,
        )
    warm_count = _stage1_warm_count(cached.warm_targets)
    if warm_count == 0:
        return GaugeReadings(
            mains_tension=0.0,
            resonance_drag=0.0,
            reserve_pressure=0.0,
        )
    if warm_count == len(STAGE_1_TARGETS):
        trim_matched = _stage1_trim_satisfied(
            cached.session_id, cached.calibrated_targets, cached.calibration_values
        )
        return GaugeReadings(
            mains_tension=55.0,
            resonance_drag=12.0 if trim_matched else 28.0,
            reserve_pressure=80.0,
        )
    return GaugeReadings(
        mains_tension=round(35.0 + warm_count * 10.0, 1),
        resonance_drag=18.0,
        reserve_pressure=round(warm_count * 25.0, 1),
    )


def evaluate_stage1_action(
    cached: CachedSessionState,
    action: ControlAction,
    target: SubsystemTarget,
    value: int,
    tick_resp: InternalTickResponse,
) -> tuple[CachedSessionState, GaugeReadings, SpanStatus, str]:
    """Apply Stage 1 rules to cached state and return (new_state, gauges, status, log_line)."""
    warm_targets = list(cached.warm_targets)
    calibrated_targets = list(cached.calibrated_targets)
    calibration_values = dict(cached.calibration_values)
    stage_completed = cached.stage_completed

    if action == "RESET":
        warm_targets = []
        calibrated_targets = []
        calibration_values = {}
        stage_completed = False
        gauges = GaugeReadings(
            mains_tension=0.0,
            resonance_drag=0.0,
            reserve_pressure=0.0,
        )
        status: SpanStatus = "OK"
        log_line = STAGE_1_LOGS.reset
    elif action == "PROBE" and target == "switchboard-room":
        cold_targets = [t for t in STAGE_1_TARGETS if t not in warm_targets]
        gauges = initial_gauges_for_state(cached)
        status = "ERROR"
        log_line = format_switchboard_probe_blocked_log(cold_targets)
    elif action == "PROBE":
        if target in STAGE_1_TARGETS and target not in warm_targets:
            warm_targets.append(target)
        warm_count = _stage1_warm_count(warm_targets)
        all_warm = warm_count == len(STAGE_1_TARGETS)
        if tick_resp.cold_start:
            gauges = GaugeReadings(
                mains_tension=round(min(100.0, 65.0 + warm_count * 10.0), 1),
                resonance_drag=82.0,
                reserve_pressure=round(min(100.0, warm_count * 25.0), 1),
            )
        elif all_warm:
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=15.0,
                reserve_pressure=80.0,
            )
        else:
            gauges = GaugeReadings(
                mains_tension=round(35.0 + warm_count * 10.0, 1),
                resonance_drag=18.0,
                reserve_pressure=round(warm_count * 25.0, 1),
            )
        status = tick_resp.status
        log_line = format_probe_log(
            target=target,
            cold_start=tick_resp.cold_start,
            duration_ms=tick_resp.duration_ms,
            warm_count=warm_count,
            total_targets=len(STAGE_1_TARGETS),
        )
    elif action == "CALIBRATE":
        if target not in calibrated_targets:
            calibrated_targets.append(target)
        calibration_values[target] = value
        trim_matched = _stage1_trim_satisfied(
            cached.session_id, calibrated_targets, calibration_values
        )
        warm_count = _stage1_warm_count(warm_targets)
        all_warm = warm_count == len(STAGE_1_TARGETS)
        if all_warm and trim_matched:
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=12.0,
                reserve_pressure=80.0,
            )
        elif all_warm:
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=28.0,
                reserve_pressure=80.0,
            )
        elif warm_count > 0:
            gauges = GaugeReadings(
                mains_tension=round(30.0 + warm_count * 10.0, 1),
                resonance_drag=22.0 if trim_matched else 32.0,
                reserve_pressure=round(warm_count * 25.0, 1),
            )
        else:
            gauges = GaugeReadings(
                mains_tension=15.0,
                resonance_drag=45.0,
                reserve_pressure=0.0,
            )
        status = tick_resp.status
        log_line = format_calibrate_log(target=target, value=value)
    else:  # ENGAGE
        cold_targets = [t for t in STAGE_1_TARGETS if t not in warm_targets]
        trim_matched = _stage1_trim_satisfied(
            cached.session_id, calibrated_targets, calibration_values
        )
        if not cold_targets and trim_matched:
            stage_completed = True
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=12.0,
                reserve_pressure=85.0,
            )
            status = "OK"
            log_line = STAGE_1_LOGS.engage_success
        elif cold_targets:
            warm_count = _stage1_warm_count(warm_targets)
            gauges = GaugeReadings(
                mains_tension=30.0,
                resonance_drag=85.0,
                reserve_pressure=round(warm_count * 25.0, 1),
            )
            status = "ERROR"
            log_line = format_engage_failed_log(cold_targets=cold_targets)
        else:
            gauges = GaugeReadings(
                mains_tension=45.0,
                resonance_drag=78.0,
                reserve_pressure=80.0,
            )
            status = "ERROR"
            log_line = format_engage_uncalibrated_log()

    updated_state = CachedSessionState(
        session_id=cached.session_id,
        stage_id=cached.stage_id,
        warm_targets=warm_targets,
        calibrated_targets=calibrated_targets,
        calibration_values=calibration_values,
        stage_completed=stage_completed,
    )
    return updated_state, gauges, status, log_line


def build_stage_state(
    cached: CachedSessionState,
    selected_target: SubsystemTarget,
    slider_value: int | None = None,
    chamber_logs: list[str] | None = None,
) -> StageState:
    """Build public StageState from CachedSessionState."""
    resolved_slider_value = (
        cached.calibration_values.get(selected_target, 50) if slider_value is None else slider_value
    )
    return StageState(
        stage_id=cached.stage_id,
        stage_completed=cached.stage_completed,
        targets=list(STAGE_1_DISPLAY_TARGETS),
        warm_targets=list(cached.warm_targets),
        calibrated_targets=list(cached.calibrated_targets),
        calibration_values=dict(cached.calibration_values),
        selected_target=selected_target,
        slider_value=resolved_slider_value,
        chamber_logs=chamber_logs if chamber_logs is not None else [],
        manual=STAGE_1_MANUAL,
    )


def assemble_waterfall(
    trace_id: str,
    action: ControlAction,
    target: SubsystemTarget,
    status: SpanStatus,
    gauges: GaugeReadings,
    tick_resp: InternalTickResponse,
    cache_lookup_ms: int = 8,
    chime_index_ms: int = 6,
    cache_start_offset_ms: int = 2,
    tick_start_offset_ms: int | None = None,
    chime_start_offset_ms: int | None = None,
    extra_tick_attributes: dict[str, AttributeValue] | None = None,
) -> TraceWaterfall:
    """Assemble a TraceWaterfall with switchboard-room root and downstream child spans."""
    root_id = uuid4().hex[:16]
    cache_span_id = uuid4().hex[:16]
    chime_span_id = uuid4().hex[:16]
    tick_start_ms = (
        tick_start_offset_ms
        if tick_start_offset_ms is not None
        else cache_start_offset_ms + cache_lookup_ms + 2
    )
    chime_start_ms = (
        chime_start_offset_ms
        if chime_start_offset_ms is not None
        else tick_start_ms + tick_resp.duration_ms + 2
    )
    total_duration_ms = max(
        tick_start_ms + tick_resp.duration_ms,
        chime_start_ms + chime_index_ms,
    )

    root_span = Span(
        span_id=root_id,
        parent_span_id=None,
        service_name="switchboard-room",
        operation_name=f"POST /api/action ({action})",
        start_offset_ms=0,
        duration_ms=total_duration_ms,
        status=status,
        attributes={
            "action.type": action,
            "action.target": target,
            "gauge.mains_tension": gauges.mains_tension,
            "gauge.mains_tension.raw": gauges.mains_tension,
            "gauge.resonance_drag": gauges.resonance_drag,
            "gauge.resonance_drag.spike_ms": tick_resp.duration_ms if tick_resp.cold_start else 0,
        },
    )

    cache_span = Span(
        span_id=cache_span_id,
        parent_span_id=root_id,
        service_name="pendulum-cache",
        operation_name="GET /internal/state",
        start_offset_ms=cache_start_offset_ms,
        duration_ms=cache_lookup_ms,
        status="OK",
        attributes={"cache.hit": True},
    )

    tick_attrs = dict(tick_resp.span.attributes)
    if extra_tick_attributes:
        tick_attrs.update(extra_tick_attributes)
    tick_attrs["gauge.reserve_pressure"] = gauges.reserve_pressure
    tick_attrs["gauge.mains_tension.overload_pct"] = max(0.0, gauges.mains_tension - 80.0)

    tick_span = tick_resp.span.model_copy(
        update={
            "parent_span_id": root_id,
            "start_offset_ms": tick_start_ms,
            "status": status,
            "attributes": tick_attrs,
        }
    )

    chime_span = Span(
        span_id=chime_span_id,
        parent_span_id=root_id,
        service_name="chime-regulator",
        operation_name="POST /internal/traces",
        start_offset_ms=chime_start_ms,
        duration_ms=chime_index_ms,
        status="OK",
        attributes={"trace.indexed": True},
    )

    return TraceWaterfall(
        trace_id=trace_id,
        timestamp=datetime.now(UTC),
        action=action,
        target=target,
        total_duration_ms=total_duration_ms,
        status=status,
        spans=[root_span, cache_span, tick_span, chime_span],
    )
