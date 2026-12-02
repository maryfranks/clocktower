"""Stage 1 evaluation logic, Field Manual content, gauge physics, and waterfall assembly."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from switchboard_room.models import (
    CachedSessionState,
    ControlAction,
    FieldManualContent,
    GaugeReadings,
    InternalTickResponse,
    RealWorldParallel,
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

STAGE_1_MANUAL = FieldManualContent(
    stage_title="Stage 1: Wake the Tower",
    how_to_play=[
        "Select each dormant subsystem target and press PROBE to wake its container.",
        "Inspect the Trace Waterfall in Trace View to spot cold-start boot latency.",
        "Once all three subsystems are warm, press ENGAGE to synchronize the tower.",
    ],
    stage_hints=[
        "First PROBE to a dormant service incurs cold-start latency (container.cold_start = true).",
        "A second PROBE to the same target confirms warm baseline latency.",
    ],
    real_world_parallel=RealWorldParallel(
        title="Scale-to-Zero Cold Starts",
        summary=(
            "Serverless containers scale to zero when idle. The first request pays a boot "
            "penalty visible in distributed traces before settling into warm latency."
        ),
        completion_takeaway=(
            "You identified cold-start spans in the waterfall and verified warm readiness "
            "across all downstream services."
        ),
    ),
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
        return GaugeReadings(
            mains_tension=55.0,
            resonance_drag=15.0,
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
        log_line = "RESET: All subsystems returned to dormant state."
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
        log_line = tick_resp.message
    elif action == "CALIBRATE":
        if target not in calibrated_targets:
            calibrated_targets.append(target)
        calibration_values[target] = value
        warm_count = _stage1_warm_count(warm_targets)
        all_warm = warm_count == len(STAGE_1_TARGETS)
        if all_warm:
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=15.0,
                reserve_pressure=80.0,
            )
        elif warm_count > 0:
            gauges = GaugeReadings(
                mains_tension=round(30.0 + warm_count * 10.0, 1),
                resonance_drag=22.0,
                reserve_pressure=round(warm_count * 25.0, 1),
            )
        else:
            gauges = GaugeReadings(
                mains_tension=15.0,
                resonance_drag=45.0,
                reserve_pressure=0.0,
            )
        status = tick_resp.status
        log_line = f"CALIBRATE {target}: trim set to {value}."
    else:  # ENGAGE
        cold_targets = [t for t in STAGE_1_TARGETS if t not in warm_targets]
        if not cold_targets:
            stage_completed = True
            gauges = GaugeReadings(
                mains_tension=55.0,
                resonance_drag=12.0,
                reserve_pressure=85.0,
            )
            status = "OK"
            log_line = "ENGAGE: All Stage 1 subsystems warm. Tower synchronized."
        else:
            warm_count = _stage1_warm_count(warm_targets)
            gauges = GaugeReadings(
                mains_tension=30.0,
                resonance_drag=85.0,
                reserve_pressure=round(warm_count * 25.0, 1),
            )
            status = "ERROR"
            log_line = (
                "ENGAGE failed: dormant subsystems remain "
                f"({', '.join(cold_targets)}). Probe all targets first."
            )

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
    slider_value: int,
    chamber_logs: list[str],
) -> StageState:
    """Build public StageState from CachedSessionState."""
    return StageState(
        stage_id=cached.stage_id,
        stage_completed=cached.stage_completed,
        targets=list(STAGE_1_TARGETS),
        selected_target=selected_target,
        slider_value=slider_value,
        chamber_logs=chamber_logs,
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
) -> TraceWaterfall:
    """Assemble a TraceWaterfall with switchboard-room root and downstream child spans."""
    root_id = uuid4().hex[:16]
    cache_span_id = uuid4().hex[:16]
    chime_span_id = uuid4().hex[:16]
    tick_start_ms = cache_lookup_ms + 4
    chime_start_ms = tick_start_ms + tick_resp.duration_ms + 2
    total_duration_ms = chime_start_ms + chime_index_ms + 2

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
        start_offset_ms=2,
        duration_ms=cache_lookup_ms,
        status="OK",
        attributes={"cache.hit": True},
    )

    tick_attrs = dict(tick_resp.span.attributes)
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
