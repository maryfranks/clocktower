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
    stage1_beat_offset_for_session,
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

    # ENGAGE while all targets are warm but escapement-gear is uncalibrated should fail
    expected_offset = stage1_beat_offset_for_session(state.session_id)
    assert 0 <= expected_offset <= 100
    assert expected_offset % 5 == 0
    assert expected_offset != 50

    state, uncal_gauges, status, uncal_log = evaluate_stage1_action(
        cached=state,
        action="ENGAGE",
        target="chime-regulator",
        value=50,
        tick_resp=_tick_response(cold_start=False, duration_ms=55),
    )
    assert status == "ERROR"
    assert state.stage_completed is False
    assert "trace view" in uncal_log.lower()
    assert str(expected_offset) not in uncal_log
    assert uncal_gauges.resonance_drag >= 75.0

    # CALIBRATE with wrong value does not satisfy the Stage 1 trim requirement
    wrong_offset = (expected_offset + 5) if expected_offset < 100 else 0
    state, wrong_gauges, status, wrong_cal_log = evaluate_stage1_action(
        cached=state,
        action="CALIBRATE",
        target="escapement-gear",
        value=wrong_offset,
        tick_resp=_tick_response(cold_start=False, duration_ms=40),
    )
    assert status == "OK"
    assert str(expected_offset) not in wrong_cal_log
    assert wrong_gauges.resonance_drag > 20.0

    state, _, status, _ = evaluate_stage1_action(
        cached=state,
        action="ENGAGE",
        target="chime-regulator",
        value=wrong_offset,
        tick_resp=_tick_response(cold_start=False, duration_ms=55),
    )
    assert status == "ERROR"
    assert state.stage_completed is False

    # CALIBRATE with the trace-derived offset settles gauges and unlocks ENGAGE
    state, matched_gauges, status, matched_cal_log = evaluate_stage1_action(
        cached=state,
        action="CALIBRATE",
        target="escapement-gear",
        value=expected_offset,
        tick_resp=_tick_response(cold_start=False, duration_ms=40),
    )
    assert status == "OK"
    assert matched_gauges.resonance_drag < wrong_gauges.resonance_drag
    assert matched_gauges.resonance_drag <= 15.0
    assert "trace view" in matched_cal_log.lower()

    # ENGAGE succeeds once all three targets are warm and escapement-gear is calibrated
    state, engage_gauges, status, log_line = evaluate_stage1_action(
        cached=state,
        action="ENGAGE",
        target="chime-regulator",
        value=expected_offset,
        tick_resp=_tick_response(cold_start=False, duration_ms=55),
    )
    assert status == "OK"
    assert state.stage_completed is True
    assert "energized" in log_line.lower()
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


async def test_stage1_trace_gated_calibrate_flow_and_no_log_leak() -> None:
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess = await client.post("/api/session", json={})
        assert sess.status_code == 200
        session_id = sess.json()["session_id"]
        expected_offset = stage1_beat_offset_for_session(session_id)

        for line in sess.json()["state"]["chamber_logs"]:
            assert "beat_offset" not in line
            assert str(expected_offset) not in line

        # Cold-start PROBE all three targets; only escapement-gear emits escapement.beat_offset
        discovered_offset: int | None = None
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
            body = resp.json()
            for line in body["state"]["chamber_logs"]:
                assert "beat_offset" not in line
                assert str(expected_offset) not in line
            spans = body["latest_trace"]["spans"]
            for span in spans:
                assert not any(k.startswith("gauge.") for k in span["attributes"])
            probe_span = next(s for s in spans if s["operation_name"] == f"probe.{target}")
            if target == "escapement-gear":
                assert "escapement.beat_offset" in probe_span["attributes"]
                discovered_offset = probe_span["attributes"]["escapement.beat_offset"]
                assert isinstance(discovered_offset, int)
                assert 0 <= discovered_offset <= 100
                assert discovered_offset % 5 == 0
                assert discovered_offset == expected_offset
            else:
                assert "escapement.beat_offset" not in probe_span["attributes"]

        assert discovered_offset is not None

        # Warm PROBE on escapement-gear does not emit escapement.beat_offset
        warm_probe = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
            },
        )
        assert warm_probe.status_code == 200
        warm_span = next(
            s
            for s in warm_probe.json()["latest_trace"]["spans"]
            if s["operation_name"] == "probe.escapement-gear"
        )
        assert warm_span["attributes"]["container.cold_start"] is False
        assert "escapement.beat_offset" not in warm_span["attributes"]

        # GET /api/traces returns the cold-start span with escapement.beat_offset and no gauge.*
        traces_resp = await client.get(f"/api/traces/{session_id}")
        assert traces_resp.status_code == 200
        traces = traces_resp.json()["traces"]
        for trace in traces:
            for span in trace["spans"]:
                assert not any(k.startswith("gauge.") for k in span["attributes"])
        cold_esc_trace = next(
            t
            for t in traces
            if t["action"] == "PROBE"
            and t["target"] == "escapement-gear"
            and any(
                s["operation_name"] == "probe.escapement-gear"
                and s["attributes"].get("container.cold_start") is True
                for s in t["spans"]
            )
        )
        cold_esc_span = next(
            s for s in cold_esc_trace["spans"] if s["operation_name"] == "probe.escapement-gear"
        )
        assert cold_esc_span["attributes"]["escapement.beat_offset"] == discovered_offset

        # ENGAGE before CALIBRATE fails with ERROR and diegetic Trace View hint
        early_engage = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "ENGAGE",
                "target": "chime-regulator",
                "value": 50,
            },
        )
        assert early_engage.status_code == 200
        early_body = early_engage.json()
        assert early_body["state"]["stage_completed"] is False
        assert early_body["latest_trace"]["status"] == "ERROR"
        assert any("trace view" in line.lower() for line in early_body["state"]["chamber_logs"])
        for line in early_body["state"]["chamber_logs"]:
            assert str(discovered_offset) not in line

        # CALIBRATE using the trace-derived value allows ENGAGE to succeed
        cal_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": discovered_offset,
            },
        )
        assert cal_resp.status_code == 200
        assert cal_resp.json()["latest_trace"]["status"] == "OK"

        engage_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "ENGAGE",
                "target": "chime-regulator",
                "value": discovered_offset,
            },
        )
        assert engage_resp.status_code == 200
        assert engage_resp.json()["state"]["stage_completed"] is True
        assert engage_resp.json()["latest_trace"]["status"] == "OK"

        # RESET clears calibration state so re-engaging fails until re-probed & re-calibrated
        reset_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "RESET",
                "target": "escapement-gear",
                "value": 50,
            },
        )
        assert reset_resp.status_code == 200
        reset_state = reset_resp.json()["state"]
        assert reset_state["warm_targets"] == []
        assert reset_state["calibrated_targets"] == []
        assert reset_state["calibration_values"] == {}
        assert reset_state["stage_completed"] is False

        for target in STAGE_1_TARGETS:
            await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": target,
                    "value": 50,
                },
            )

        re_engage = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "ENGAGE",
                "target": "chime-regulator",
                "value": 50,
            },
        )
        assert re_engage.status_code == 200
        assert re_engage.json()["state"]["stage_completed"] is False
        assert re_engage.json()["latest_trace"]["status"] == "ERROR"
