"""Field Manual content and Chamber View operational logs."""

from __future__ import annotations

from pydantic import BaseModel

from switchboard_room.models import (
    FieldManualContent,
    RealWorldParallel,
    SubsystemTarget,
)

HOW_TO_PLAY: list[str] = [
    ("Cycle through the active downstream mechanisms using the PREV and NEXT target selector."),
    (
        "Set numeric calibration values with the notched 0–100 slider (step 5), then "
        "press CALIBRATE to apply the setting."
    ),
    ("Press PROBE to dispatch a read-only diagnostic pulse across the relay console."),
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
    stage_subtitle="Bringing a forgotten harbor landmark back to life.",
    premise=(
        "You have been brought in to recommission the harbor master-clock tower, whose iron door "
        "has been bolted shut since automated radio signals replaced the noon time-ball decades "
        "ago. Inside, thick dust coats the bolted steel switchboard, salt air hangs in the "
        "stairwell, and the heavy weight-cables hang motionless in the dark shaft below. The "
        "Harbor Commission wants the tower restored as a working civic landmark ahead of the "
        "centennial shipping season, though the original calibration logs are gone and the brass "
        "dial faces have oxidized beyond reading. Only the re-energized relay console before "
        "you—and its electrical trace monitor—can tell you what is happening inside the "
        "machinery."
    ),
    objective=(
        "Wake the three dormant downstream mechanisms (pendulum-cache, escapement-gear, and "
        "chime-regulator), inspect the trace monitor for the escapement-gear cold-start beat "
        "offset, calibrate escapement-gear to match that offset, and engage the master-clock "
        "relays to restore power to the harbor time-ball circuit."
    ),
    how_to_play=HOW_TO_PLAY,
    stage_hints=[
        (
            "Cycle through the three dormant mechanisms (pendulum-cache, escapement-gear, "
            "chime-regulator) using PREV and NEXT, and send a PROBE pulse to wake each "
            "relay from cold dormancy."
        ),
        (
            "The first PROBE on a cold mechanism incurs startup drag and spikes "
            "RESONANCE DRAG on the console—switch to Trace View and expand the span to "
            "see container.cold_start = true explaining the latency spike."
        ),
        (
            "On the cold-start PROBE span for escapement-gear in Trace View, inspect its "
            "attributes to read escapement.beat_offset."
        ),
        (
            "Select escapement-gear, set the notched 0–100 slider to match "
            "escapement.beat_offset from Trace View, and press CALIBRATE before throwing "
            "ENGAGE."
        ),
        (
            "Watch RESERVE PRESSURE step upward as each mechanism comes online; throwing "
            "ENGAGE before all three are warm and escapement-gear is calibrated trips an "
            "ERROR span instead of energizing the harbor time-ball circuit."
        ),
    ],
    real_world_parallel=RealWorldParallel(
        title="Scale-to-Zero Cold Starts & Distributed Tracing",
        summary=(
            "When a service wakes from idle or fails before aggregate dashboards exist, metrics "
            "alone can hide what is happening inside a single request. Distributed traces capture "
            "the exact path and timing across coupled services, making per-request bottlenecks "
            "visible. On scale-to-zero platforms such as Cloud Run, the first request to an idle "
            "service triggers container boot, runtime initialization, and connection setup, "
            "producing a sharp cold-start latency spike before subsequent requests settle into "
            "warm, baseline performance."
        ),
        completion_takeaway=(
            "Probing each mechanism to clear cold-start drag and reading escapement.beat_offset "
            "from the trace waterfall confirmed both readiness and alignment before the "
            "master-clock circuit was energized. Distinguishing one-time initialization overhead "
            "from genuine service degradation—and pulling exact parameters from span "
            "attributes—prevents false incident escalations and blind guesswork. In production, "
            "teams use trace evidence like container.cold_start and custom attributes to decide "
            "whether a latency spike calls for code remediation, calibration, or keeping a warm "
            "minimum-instance pool on critical paths."
        ),
    ),
)


class StageChamberLogs(BaseModel):
    """Backend-only Chamber View operational log templates for a stage."""

    session_init: list[str]
    reset: str
    engage_success: str


STAGE_1_LOGS = StageChamberLogs(
    session_init=[
        "CHAMBER ONLINE: Harbor master-clock switchboard energized. Downstream relays dormant.",
        (
            "OPERATOR BRIEF: Probe each dormant mechanism with PREV/NEXT, inspect Trace View "
            "for escapement trim data, and calibrate before ENGAGE."
        ),
    ],
    reset=(
        "RESET: Stage 1 verification and calibration state cleared. Re-probe all three "
        "mechanisms and recalibrate escapement-gear before engaging."
    ),
    engage_success=(
        "ENGAGE: All Stage 1 mechanisms verified warm and escapement trim synchronized. "
        "Harbor time-ball circuit energized."
    ),
)

CHAMBER_TRACE_INDEXER_DEGRADED_LOG = (
    "WARNING: Chime relay recorder degraded; trace snapshot was not indexed."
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
        "Verify the cold-start probe span in Trace View before ENGAGE."
    )


def format_engage_failed_log(cold_targets: list[SubsystemTarget]) -> str:
    """Format the Chamber View operational log when ENGAGE fails due to dormant targets."""
    remaining = ", ".join(cold_targets)
    return (
        f"ENGAGE FAILED: Dormant mechanisms remain ({remaining}). "
        "Probe all targets and inspect Trace View before engaging."
    )


def format_engage_uncalibrated_log() -> str:
    """Format the Chamber View operational log when ENGAGE fails due to missing trim."""
    return (
        "ENGAGE FAILED: Escapement trim uncalibrated. "
        "Inspect the escapement-gear cold-start probe span in Trace View and recalibrate "
        "before engaging."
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
