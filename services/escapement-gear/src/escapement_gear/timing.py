"""Stage 1 cold-start and warm-baseline timing engine for escapement-gear."""

from __future__ import annotations

import asyncio
import time

from escapement_gear.models import InternalProbeRequest, InternalTickRequest, SpanStatus


class EscapementTimingEngine:
    """Simulates container cold-start wake-up latency and warm baseline timing."""

    def __init__(
        self,
        cold_start_delay_ms: int = 750,
        warm_baseline_delay_ms: int = 35,
    ) -> None:
        self._cold_start_delay_ms = max(0, cold_start_delay_ms)
        self._warm_baseline_delay_ms = max(0, warm_baseline_delay_ms)
        self._boot_warmed = False

    async def probe(self, request: InternalProbeRequest) -> tuple[int, bool, SpanStatus, str]:
        """Execute a direct probe with real boot cold-start detection and session fallback."""
        is_process_cold = not self._boot_warmed
        self._boot_warmed = True
        cold_start = is_process_cold or not request.is_warm

        delay_ms = (
            0
            if is_process_cold
            else (self._cold_start_delay_ms if cold_start else self._warm_baseline_delay_ms)
        )
        started = time.perf_counter()
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        duration_ms = max(delay_ms, elapsed_ms) if delay_ms > 0 else max(1, elapsed_ms)

        state_label = "cold-start" if cold_start else "warm"
        return (
            duration_ms,
            cold_start,
            "OK",
            f"PROBE escapement-gear: {state_label} response recorded.",
        )

    async def tick(self, request: InternalTickRequest) -> tuple[int, bool, SpanStatus, str]:
        """Execute a timing tick, returning (duration_ms, cold_start, status, message)."""
        self._boot_warmed = True
        cold_start = request.action == "PROBE" and not request.is_warm

        delay_ms = self._cold_start_delay_ms if cold_start else self._warm_baseline_delay_ms
        started = time.perf_counter()
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        duration_ms = max(delay_ms, elapsed_ms)

        status: SpanStatus = "OK"
        message = _format_message(request, cold_start)
        return duration_ms, cold_start, status, message


def _format_message(request: InternalTickRequest, cold_start: bool) -> str:
    """Format a concise diagnostic message for the tick action."""
    if request.action == "PROBE":
        state_label = "cold-start" if cold_start else "warm"
        return f"PROBE {request.target}: {state_label} response recorded."
    if request.action == "CALIBRATE":
        return f"CALIBRATE {request.target}: trim set to {request.value}."
    if request.action == "RESET":
        return "RESET: All subsystems returned to dormant state."
    return f"ENGAGE tick on {request.target} completed."
