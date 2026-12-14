"""Stage 1 Field Manual content and diegetic Chamber View operational logs."""

from __future__ import annotations

from switchboard_room.models import (
    FieldManualContent,
    RealWorldParallel,
    SubsystemTarget,
)

HOW_TO_PLAY: list[str] = [
    "Cycle through the active downstream mechanisms using the PREV and NEXT target selector.",
    (
        "Set numeric calibration values with the notched 0–100 slider (step 5), then "
        "press CALIBRATE to apply the setting."
    ),
    "Press PROBE to dispatch a read-only diagnostic pulse across the relay console.",
    (
        "Flip the CRT mode switch between Chamber View (relay log feed) and Trace View "
        "(distributed span waterfall), and use SELECT / EXPAND to inspect individual "
        "span details."
    ),
    (
        "Throw ENGAGE once the active mechanisms satisfy stage conditions and the analog "
        "gauges settle into nominal bands."
    ),
    (
        "Use RESET at any time to vent fault states and restore active mechanisms to "
        "baseline conditions."
    ),
]

STAGE_1_MANUAL = FieldManualContent(
    stage_title="Stage 1: Wake the Tower",
    how_to_play=HOW_TO_PLAY,
    stage_hints=[
        (
            "The harbor master-clock tower has stood mothballed for decades, leaving its "
            "analog dial plates corroded beyond reading. Select each dormant mechanism "
            "(pendulum-cache, escapement-gear, chime-regulator) one by one with PREV and "
            "NEXT, then press PROBE to bring its relay online."
        ),
        (
            "Waking a dormant mechanism incurs initial startup drag (container.cold_start "
            "= true) and spikes RESONANCE DRAG on the console."
        ),
        (
            "Send a second PROBE to an already-warm mechanism to verify smooth steady-state "
            "response and watch RESONANCE DRAG settle into its low idle band."
        ),
        (
            "Watch RESERVE PRESSURE climb in steps as each of the three mechanisms comes "
            "online; throwing ENGAGE while any mechanism remains cold trips an ERROR span "
            "instead of synchronizing the harbor time-ball relays."
        ),
    ],
    real_world_parallel=RealWorldParallel(
        title="Scale-to-Zero Cold Starts & Distributed Tracing",
        summary=(
            "Production services often fail or slow down before dashboards are instrumented "
            "or when aggregate metrics hide request-level behavior. Distributed traces "
            "record the exact path and timing of a single request across coupled services, "
            "making hidden bottlenecks visible. On serverless platforms such as Cloud Run, "
            "idle containers scale down to zero instances to conserve resources; the first "
            "request after idle triggers container initialization, runtime startup, and "
            "connection setup, producing a sharp cold-start tail-latency spike before "
            "subsequent requests settle into warm baseline performance."
        ),
        completion_takeaway=(
            "All three clockwork services transitioned from cold-start initialization to warm "
            "baseline latency. In production systems, inspecting distributed trace "
            "waterfalls alongside structured span attributes (such as container.cold_start) "
            "isolates one-time boot overhead from steady-state application latency without "
            "relying on guesswork or pre-built dashboards."
        ),
    ),
)

CHAMBER_SESSION_INIT_LOGS: tuple[str, ...] = (
    "CHAMBER ONLINE: Harbor master-clock switchboard energized. Downstream relays dormant.",
    "OPERATOR BRIEF: Select each dormant mechanism with PREV/NEXT and press PROBE to wake.",
)

CHAMBER_TRACE_INDEXER_DEGRADED_LOG = (
    "WARNING: Chime relay recorder degraded; trace snapshot was not indexed."
)

CHAMBER_RESET_LOG = (
    "RESET: Downstream mechanisms returned to dormant state. Warmup counters cleared."
)

CHAMBER_ENGAGE_SUCCESS_LOG = (
    "ENGAGE: All Stage 1 mechanisms verified warm. Master-clock relays synchronized."
)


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
            f"PROBE {target}: cold-start relay initialization completed in {duration_ms}ms. "
            f"Warmup {warm_count}/{total_targets}."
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
        f"ENGAGE FAILED: Dormant mechanisms remain ({remaining}). "
        "Probe all targets before engaging."
    )


def format_switchboard_probe_blocked_log(cold_targets: list[SubsystemTarget]) -> str:
    """Format the Stage 1 Chamber View log when probing switchboard-room directly."""
    if cold_targets:
        remaining = ", ".join(cold_targets)
        return (
            "PROBE switchboard-room: Switchboard already online; system-wide probe "
            f"unavailable while dormant mechanisms remain ({remaining})."
        )
    return (
        "PROBE switchboard-room: Switchboard already online and all downstream mechanisms "
        "are warm. Press ENGAGE to synchronize Stage 1."
    )
