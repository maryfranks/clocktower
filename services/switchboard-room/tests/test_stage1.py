"""Unit tests for Stage 1 wake-up evaluation logic and analog gauge physics."""

from __future__ import annotations

import httpx

from switchboard_room.client import MockPendulumCacheClient
from switchboard_room.config import Settings
from switchboard_room.main import create_app
from switchboard_room.models import (
    ActionResponse,
    CachedSessionState,
    InternalTickResponse,
    Span,
)
from switchboard_room.stage1 import (
    STAGE_1_TARGETS,
    evaluate_stage1_action,
    initial_gauges_for_state,
)


def _tick_response(cold_start: bool, duration_ms: int) -> InternalTickResponse:
    return InternalTickResponse(
        duration_ms=duration_ms,
        cold_start=cold_start,
        status="OK",
        message="tick recorded",
        span=Span(
            span_id="abcd1234abcd1234",
            parent_span_id=None,
            service_name="escapement-gear",
            operation_name="probe.escapement-gear",
            start_offset_ms=10,
            duration_ms=duration_ms,
            status="OK",
            attributes={"container.cold_start": cold_start},
        ),
    )


def _empty_state(session_id: str = "sess-stage1") -> CachedSessionState:
    return CachedSessionState(
        session_id=session_id,
        stage_id=1,
        warm_targets=[],
        calibrated_targets=[],
        calibration_values={},
        stage_completed=False,
    )


def test_probe_transitions_cold_to_warm_and_engage_requires_all_targets() -> None:
    state = _empty_state()

    # Initial cold baseline gauges
    baseline = initial_gauges_for_state(state)
    assert baseline.mains_tension == 0.0
    assert baseline.resonance_drag == 0.0
    assert baseline.reserve_pressure == 0.0

    # PROBE first two targets
    for target in STAGE_1_TARGETS[:2]:
        state, gauges, status, _ = evaluate_stage1_action(
            cached=state,
            action="PROBE",
            target=target,
            value=50,
            tick_resp=_tick_response(cold_start=True, duration_ms=780),
        )
        assert status == "OK"
        assert target in state.warm_targets
        assert gauges.resonance_drag >= 75.0
        assert gauges.mains_tension >= 70.0

    # ENGAGE while one target remains cold should fail with explanatory log
    state, gauges, status, log_line = evaluate_stage1_action(
        cached=state,
        action="ENGAGE",
        target="chime-regulator",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=55),
    )
    assert status == "ERROR"
    assert state.stage_completed is False
    assert "pendulum-cache" in log_line
    assert gauges.resonance_drag >= 80.0

    # PROBE final target (cold-start) then warm PROBE
    state, cold_gauges, status, _ = evaluate_stage1_action(
        cached=state,
        action="PROBE",
        target="pendulum-cache",
        value=50,
        tick_resp=_tick_response(cold_start=True, duration_ms=780),
    )
    assert status == "OK"
    assert set(STAGE_1_TARGETS).issubset(state.warm_targets)
    assert cold_gauges.resonance_drag >= 75.0
    assert cold_gauges.mains_tension >= 85.0

    state, warm_gauges, status, _ = evaluate_stage1_action(
        cached=state,
        action="PROBE",
        target="pendulum-cache",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=35),
    )
    assert status == "OK"
    assert 40.0 <= warm_gauges.mains_tension <= 65.0
    assert warm_gauges.mains_tension < cold_gauges.mains_tension
    assert warm_gauges.resonance_drag <= 20.0
    assert warm_gauges.reserve_pressure >= 75.0

    # ENGAGE succeeds once all three targets are warm
    state, engage_gauges, status, log_line = evaluate_stage1_action(
        cached=state,
        action="ENGAGE",
        target="chime-regulator",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=55),
    )
    assert status == "OK"
    assert state.stage_completed is True
    assert "synchronized" in log_line.lower()
    assert 40.0 <= engage_gauges.mains_tension <= 65.0
    assert engage_gauges.resonance_drag <= 20.0
    assert engage_gauges.reserve_pressure >= 80.0

    # RESET flushes warmup state back to cold baseline
    state, reset_gauges, status, _ = evaluate_stage1_action(
        cached=state,
        action="RESET",
        target="chime-regulator",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=20),
    )
    assert status == "OK"
    assert state.warm_targets == []
    assert state.calibrated_targets == []
    assert state.calibration_values == {}
    assert state.stage_completed is False
    assert reset_gauges.mains_tension == 0.0
    assert reset_gauges.resonance_drag == 0.0
    assert reset_gauges.reserve_pressure == 0.0


async def test_probe_persists_warm_targets_in_pendulum_cache() -> None:
    cache = MockPendulumCacheClient()
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess = await client.post("/api/session", json={})
        session_id = sess.json()["session_id"]

        for target in STAGE_1_TARGETS:
            resp = await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": target,
                    "value": 50,
                },
            )
            assert resp.status_code == 200
            ActionResponse.model_validate(resp.json())

        cached = await cache.get_state(session_id)
        assert cached is not None
        assert cached.warm_targets == list(STAGE_1_TARGETS)

        reset_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "RESET",
                "target": "chime-regulator",
                "value": 50,
            },
        )
        assert reset_resp.status_code == 200
        cached_after_reset = await cache.get_state(session_id)
        assert cached_after_reset is not None
        assert cached_after_reset.warm_targets == []
        assert cached_after_reset.stage_completed is False


def test_probe_switchboard_room_blocked_in_stage1() -> None:
    cold_state = _empty_state()
    next_state, gauges, status, log_line = evaluate_stage1_action(
        cached=cold_state,
        action="PROBE",
        target="switchboard-room",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=35),
    )
    assert status == "ERROR"
    assert next_state.warm_targets == []
    assert "chime-regulator, escapement-gear, pendulum-cache" in log_line
    assert gauges.resonance_drag == 0.0

    warm_state = CachedSessionState(
        session_id="sess-stage1",
        stage_id=1,
        warm_targets=list(STAGE_1_TARGETS),
        calibrated_targets=[],
        calibration_values={},
        stage_completed=False,
    )
    next_warm_state, warm_gauges, warm_status, warm_log = evaluate_stage1_action(
        cached=warm_state,
        action="PROBE",
        target="switchboard-room",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=35),
    )
    assert warm_status == "ERROR"
    assert next_warm_state.stage_completed is False
    assert "ENGAGE" in warm_log
    assert warm_gauges.reserve_pressure == 80.0
