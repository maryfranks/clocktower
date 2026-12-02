"""Stage 1 Field Manual content and diegetic Chamber View operational logs."""

from __future__ import annotations

from switchboard_room.models import (
    FieldManualContent,
    RealWorldParallel,
    SubsystemTarget,
)

STAGE_1_MANUAL = FieldManualContent(
    stage_title="Stage 1: Wake the Tower",
    how_to_play=[
        (
            "Use the PREV and NEXT target selector to cycle through the three downstream "
            "subsystems: chime-regulator, escapement-gear, and pendulum-cache."
        ),
        (
            "Press PROBE to dispatch a diagnostic ping to the selected subsystem and wake its "
            "dormant container."
        ),
        (
            "Switch the CRT mode toggle between Chamber View (operational log feed) and Trace "
            "View (distributed span waterfall) to inspect boot duration and span attributes."
        ),
        (
            "Once all three subsystems are warm and the analog gauges settle into steady idle "
            "bands, press ENGAGE to synchronize the tower."
        ),
        (
            "Use RESET at any time to flush warm state and return all subsystems to dormant "
            "cold-start conditions."
        ),
    ],
    stage_hints=[
        (
            "Initial PROBE requests to a dormant target incur container cold-start latency "
            "(container.cold_start = true) and spike RESONANCE DRAG."
        ),
        (
            "A follow-up PROBE to an already-warm target drops span duration to baseline and "
            "lowers RESONANCE DRAG into the steady idle band."
        ),
        (
            "Monitor RESERVE PRESSURE as you wake each subsystem; it rises in steps until all "
            "three targets report warm readiness."
        ),
        (
            "Pressing ENGAGE while any target remains dormant returns an ERROR span and logs "
            "the remaining cold subsystems in Chamber View."
        ),
    ],
    real_world_parallel=RealWorldParallel(
        title="Scale-to-Zero Cold Starts",
        summary=(
            "Serverless platforms such as Cloud Run scale idle containers down to zero instances "
            "to conserve resources. The first request after idle triggers container "
            "initialization, runtime startup, and connection setup, producing a visible "
            "cold-start tail latency spike in distributed traces before subsequent requests "
            "settle into warm baseline performance."
        ),
        completion_takeaway=(
            "All three clockwork services transitioned from cold-start initialization to warm "
            "baseline latency. In production systems, distributed trace waterfalls and span "
            "attributes (container.cold_start) separate one-time boot overhead from steady-state "
            "service latency."
        ),
    ),
)

CHAMBER_SESSION_INIT_LOGS: tuple[str, ...] = (
    "CHAMBER ONLINE: Stage 1 initialized. All downstream subsystems are dormant.",
    "OPERATOR BRIEF: Select each target with PREV/NEXT and press PROBE to wake containers.",
)

CHAMBER_TRACE_INDEXER_DEGRADED_LOG = (
    "WARNING: Trace indexer degraded; span snapshot was not persisted."
)

CHAMBER_RESET_LOG = "RESET: All subsystems returned to dormant state. Warmup counters cleared."

CHAMBER_ENGAGE_SUCCESS_LOG = "ENGAGE: All Stage 1 subsystems verified warm. Tower synchronized."


def format_session_resumed_log(
    stage_id: int,
    warm_count: int,
    total_targets: int,
    stage_completed: bool,
) -> str:
    """Format the Chamber View operational log when resuming an existing session."""
    if stage_completed:
        return f"CHAMBER RESUMED: Stage {stage_id} synchronized and ready to advance."
    return f"CHAMBER RESUMED: Stage {stage_id} active. Warmup {warm_count}/{total_targets}."


def format_stage_advanced_log(stage_id: int) -> str:
    """Format the Chamber View operational log when advancing to a new stage."""
    return f"STAGE ADVANCE: Stage {stage_id} initialized."


def format_probe_log(
    target: SubsystemTarget,
    cold_start: bool,
    duration_ms: int,
    warm_count: int,
    total_targets: int,
) -> str:
    """Format the Chamber View operational log for a Stage 1 PROBE action."""
    if cold_start:
        return (
            f"PROBE {target}: cold-start boot completed in {duration_ms}ms "
            f"(container.cold_start = true). Warmup {warm_count}/{total_targets}."
        )
    return (
        f"PROBE {target}: warm baseline verified in {duration_ms}ms. "
        f"Warmup {warm_count}/{total_targets}."
    )


def format_calibrate_log(target: SubsystemTarget, value: int) -> str:
    """Format the Chamber View operational log for a Stage 1 CALIBRATE action."""
    return (
        f"CALIBRATE {target}: trim notch set to {value}. "
        "Stage 1 requires PROBE warmup before ENGAGE."
    )


def format_engage_failed_log(cold_targets: list[SubsystemTarget]) -> str:
    """Format the Chamber View operational log when ENGAGE fails due to dormant targets."""
    remaining = ", ".join(cold_targets)
    return (
        f"ENGAGE FAILED: Dormant subsystems remain ({remaining}). "
        "Probe all targets before engaging."
    )
