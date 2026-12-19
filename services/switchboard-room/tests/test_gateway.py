"""Integration tests for switchboard-room public endpoints using httpx.AsyncClient."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from switchboard_room.client import (
    MockChimeRegulatorClient,
    MockEscapementGearClient,
    MockPendulumCacheClient,
)
from switchboard_room.config import Settings
from switchboard_room.main import create_app
from switchboard_room.models import (
    ActionResponse,
    CachedSessionState,
    InternalProbeRequest,
    InternalProbeResponse,
    InternalTickRequest,
    InternalTickResponse,
    SessionRequest,
    SessionResponse,
    TracesResponse,
)


@pytest.fixture
def span_exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def async_client(span_exporter: InMemorySpanExporter) -> httpx.AsyncClient:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        tracer_provider=provider,
    )
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_health_returns_200(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_create_session_with_empty_body(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        response = await client.post("/api/session")

    assert response.status_code == 200
    parsed = SessionResponse.model_validate(response.json())
    assert parsed.session_id.startswith("sess-")
    assert parsed.state.stage_id == 1
    assert parsed.state.stage_completed is False
    assert parsed.state.targets == [
        "switchboard-room",
        "chime-regulator",
        "escapement-gear",
        "pendulum-cache",
    ]
    assert parsed.state.slider_value % 5 == 0
    assert parsed.gauges.mains_tension == 0.0
    assert parsed.recent_traces == []


async def test_stage1_actions_probe_calibrate_engage_reset(
    async_client: httpx.AsyncClient,
) -> None:
    async with async_client as client:
        session_resp = await client.post("/api/session", json={"session_id": None})
        session_id = session_resp.json()["session_id"]

        # ENGAGE before all targets are warm should return ERROR span and incomplete stage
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
        early_parsed = ActionResponse.model_validate(early_engage.json())
        assert early_parsed.state.stage_completed is False
        assert early_parsed.latest_trace.status == "ERROR"

        # PROBE all three Stage 1 targets
        beat_offset: int | None = None
        for target in ("chime-regulator", "escapement-gear", "pendulum-cache"):
            probe_resp = await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": target,
                    "value": 50,
                },
            )
            assert probe_resp.status_code == 200
            probe_parsed = ActionResponse.model_validate(probe_resp.json())
            assert probe_parsed.latest_trace.action == "PROBE"
            assert probe_parsed.latest_trace.target == target
            assert probe_parsed.latest_trace.status == "OK"
            if target == "escapement-gear":
                esc_span = next(
                    s
                    for s in probe_parsed.latest_trace.spans
                    if s.operation_name == "probe.escapement-gear"
                )
                raw_offset = esc_span.attributes["escapement.beat_offset"]
                assert isinstance(raw_offset, int)
                beat_offset = raw_offset

        assert beat_offset is not None

        # CALIBRATE action conforms to ActionResponse using the trace-derived beat offset
        calibrate_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": beat_offset,
            },
        )
        assert calibrate_resp.status_code == 200
        cal_parsed = ActionResponse.model_validate(calibrate_resp.json())
        assert cal_parsed.latest_trace.action == "CALIBRATE"
        assert cal_parsed.state.slider_value == beat_offset

        # ENGAGE after all targets are warm and calibrated completes Stage 1
        engage_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "ENGAGE",
                "target": "chime-regulator",
                "value": beat_offset,
            },
        )
        assert engage_resp.status_code == 200
        engage_parsed = ActionResponse.model_validate(engage_resp.json())
        assert engage_parsed.state.stage_completed is True
        assert engage_parsed.latest_trace.status == "OK"

        # RESET returns stage_completed to False and zeroes gauges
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
        reset_parsed = ActionResponse.model_validate(reset_resp.json())
        assert reset_parsed.state.stage_completed is False
        assert reset_parsed.gauges.mains_tension == 0.0


async def test_get_traces_returns_up_to_5_newest_first(
    async_client: httpx.AsyncClient,
) -> None:
    async with async_client as client:
        session_resp = await client.post("/api/session", json={})
        session_id = session_resp.json()["session_id"]

        for idx in range(6):
            target = "chime-regulator" if idx % 2 == 0 else "escapement-gear"
            action = "PROBE" if idx < 5 else "CALIBRATE"
            resp = await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": action,
                    "target": target,
                    "value": 50,
                },
            )
            assert resp.status_code == 200

        traces_resp = await client.get(f"/api/traces/{session_id}")

    assert traces_resp.status_code == 200
    parsed = TracesResponse.model_validate(traces_resp.json())
    assert parsed.session_id == session_id
    assert len(parsed.traces) == 5
    assert parsed.traces[0].action == "CALIBRATE"


async def test_unknown_session_returns_404(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        action_resp = await client.post(
            "/api/action",
            json={
                "session_id": "nonexistent-session",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
                "value": 50,
            },
        )
        traces_resp = await client.get("/api/traces/nonexistent-session")

    assert action_resp.status_code == 404
    assert traces_resp.status_code == 404


async def test_action_request_rejects_invalid_slider_step(
    async_client: httpx.AsyncClient,
) -> None:
    async with async_client as client:
        resp = await client.post(
            "/api/action",
            json={
                "session_id": "any",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
                "value": 42,
            },
        )

    assert resp.status_code == 422


async def test_advance_stage_on_completed_stage_increments_and_resets_cache() -> None:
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
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        session_resp = await client.post("/api/session", json={"session_id": None})
        session_id = session_resp.json()["session_id"]

        beat_offset: int | None = None
        for target in ("chime-regulator", "escapement-gear", "pendulum-cache"):
            probe_resp = await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": target,
                    "value": 50,
                },
            )
            assert probe_resp.status_code == 200
            if target == "escapement-gear":
                esc_span = next(
                    s
                    for s in probe_resp.json()["latest_trace"]["spans"]
                    if s["operation_name"] == "probe.escapement-gear"
                )
                beat_offset = esc_span["attributes"]["escapement.beat_offset"]

        assert isinstance(beat_offset, int)

        cal_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": beat_offset,
            },
        )
        assert cal_resp.status_code == 200

        engage_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "ENGAGE",
                "target": "chime-regulator",
                "value": beat_offset,
            },
        )
        assert engage_resp.status_code == 200
        assert engage_resp.json()["state"]["stage_completed"] is True

        advance_resp = await client.post(
            "/api/session",
            json={"session_id": session_id, "advance_stage": True},
        )

    assert advance_resp.status_code == 200
    parsed = SessionResponse.model_validate(advance_resp.json())
    assert parsed.session_id == session_id
    assert parsed.state.stage_id == 2
    assert parsed.state.stage_completed is False
    assert parsed.state.chamber_logs == ["STAGE ADVANCE: Stage 2 initialized."]
    assert parsed.gauges.mains_tension == 0.0
    assert parsed.gauges.resonance_drag == 0.0
    assert parsed.gauges.reserve_pressure == 0.0

    cached = await cache.get_state(session_id)
    assert cached is not None
    assert cached.stage_id == 2
    assert cached.stage_completed is False
    assert cached.warm_targets == []
    assert cached.calibrated_targets == []
    assert cached.calibration_values == {}


@pytest.mark.parametrize("stage_id", [1, 2, 3, 4])
async def test_advance_stage_from_incomplete_stage_does_not_mutate_state(stage_id: int) -> None:
    cache = MockPendulumCacheClient()
    initial = CachedSessionState(
        session_id="sess-incomplete",
        stage_id=stage_id,
        warm_targets=["chime-regulator"],
        calibrated_targets=["chime-regulator"],
        calibration_values={"chime-regulator": 65},
        stage_completed=False,
    )
    await cache.set_state(initial.session_id, initial)

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/session",
            json={"session_id": initial.session_id, "advance_stage": True},
        )

    assert resp.status_code == 200
    parsed = SessionResponse.model_validate(resp.json())
    assert parsed.state.stage_id == stage_id
    assert parsed.state.stage_completed is False

    cached = await cache.get_state(initial.session_id)
    assert cached == initial


async def test_advance_stage_at_stage_5_does_not_advance_beyond_5() -> None:
    cache = MockPendulumCacheClient()
    initial = CachedSessionState(
        session_id="sess-stage5",
        stage_id=5,
        warm_targets=["chime-regulator", "escapement-gear", "pendulum-cache"],
        calibrated_targets=["pendulum-cache"],
        calibration_values={"pendulum-cache": 80},
        stage_completed=True,
    )
    await cache.set_state(initial.session_id, initial)

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/session",
            json={"session_id": initial.session_id, "advance_stage": True},
        )

    assert resp.status_code == 200
    parsed = SessionResponse.model_validate(resp.json())
    assert parsed.state.stage_id == 5
    assert parsed.state.stage_completed is True

    cached = await cache.get_state(initial.session_id)
    assert cached == initial


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "sess-no-advance"},
        {"session_id": "sess-no-advance", "advance_stage": False},
    ],
)
async def test_session_with_advance_stage_false_or_omitted_does_not_mutate(
    payload: dict[str, object],
) -> None:
    cache = MockPendulumCacheClient()
    initial = CachedSessionState(
        session_id="sess-no-advance",
        stage_id=2,
        warm_targets=["chime-regulator", "escapement-gear"],
        calibrated_targets=["escapement-gear"],
        calibration_values={"escapement-gear": 45},
        stage_completed=True,
    )
    await cache.set_state(initial.session_id, initial)

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post("/api/session", json=payload)

    assert resp.status_code == 200
    parsed = SessionResponse.model_validate(resp.json())
    assert parsed.state.stage_id == 2
    assert parsed.state.stage_completed is True

    cached = await cache.get_state(initial.session_id)
    assert cached == initial


@pytest.mark.parametrize(
    "request_body",
    [
        None,
        {},
        {"session_id": None},
        {"session_id": "sess-schema-1"},
        {"session_id": "sess-schema-2", "advance_stage": False},
        {"session_id": "sess-schema-3", "advance_stage": True},
    ],
)
async def test_session_request_and_response_conform_strictly_to_openapi_schema(
    async_client: httpx.AsyncClient,
    request_body: dict[str, object] | None,
) -> None:
    if request_body is not None:
        SessionRequest.model_validate(request_body)

    async with async_client as client:
        resp = await client.post("/api/session", json=request_body)

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"session_id", "state", "gauges", "recent_traces"}
    assert set(body["state"].keys()) == {
        "stage_id",
        "stage_completed",
        "targets",
        "warm_targets",
        "calibrated_targets",
        "calibration_values",
        "selected_target",
        "slider_value",
        "chamber_logs",
        "manual",
    }
    assert set(body["gauges"].keys()) == {
        "mains_tension",
        "resonance_drag",
        "reserve_pressure",
    }
    assert set(body["state"]["manual"].keys()) == {
        "stage_title",
        "stage_subtitle",
        "premise",
        "objective",
        "how_to_play",
        "stage_hints",
        "real_world_parallel",
    }
    assert set(body["state"]["manual"]["real_world_parallel"].keys()) == {
        "title",
        "summary",
        "completion_takeaway",
    }
    parsed = SessionResponse.model_validate(body)
    assert 1 <= parsed.state.stage_id <= 5
    assert 0 <= parsed.state.slider_value <= 100
    assert parsed.state.slider_value % 5 == 0


@pytest.mark.parametrize(
    "invalid_body",
    [
        {"session_id": "sess-invalid", "advance_stage": None},
        {"session_id": "sess-invalid", "advance_stage": "not-a-bool"},
    ],
)
async def test_session_request_rejects_invalid_advance_stage_types(
    async_client: httpx.AsyncClient,
    invalid_body: dict[str, object],
) -> None:
    async with async_client as client:
        resp = await client.post("/api/session", json=invalid_body)

    assert resp.status_code == 422


@pytest.mark.parametrize(
    ("exc_factory", "expected_status"),
    [
        (lambda: httpx.ReadTimeout("timed out"), 504),
        (lambda: httpx.ConnectError("connection refused"), 502),
    ],
)
async def test_pendulum_cache_errors_map_to_502_and_504(
    exc_factory: Callable[[], Exception],
    expected_status: int,
) -> None:
    class FailingCacheClient:
        async def get_state(self, session_id: str) -> CachedSessionState | None:
            raise exc_factory()

        async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
            raise exc_factory()

        async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
            raise exc_factory()

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=FailingCacheClient(),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post("/api/session", json={"session_id": "sess-err"})

    assert resp.status_code == expected_status
    assert "pendulum-cache" in resp.json()["detail"]


@pytest.mark.parametrize(
    ("exc_factory", "expected_status"),
    [
        (lambda: httpx.ReadTimeout("timed out"), 504),
        (lambda: httpx.ConnectError("connection refused"), 502),
    ],
)
async def test_escapement_gear_errors_map_to_502_and_504(
    exc_factory: Callable[[], Exception],
    expected_status: int,
) -> None:
    class FailingEscapementClient:
        async def tick(self, request: object) -> object:
            raise exc_factory()

        async def probe(self, request: object) -> object:
            raise exc_factory()

    cache = MockPendulumCacheClient()
    await cache.set_state(
        "sess-esc",
        CachedSessionState(
            session_id="sess-esc",
            stage_id=1,
            warm_targets=[],
            calibrated_targets=[],
            calibration_values={},
            stage_completed=False,
        ),
    )

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
        escapement_client=FailingEscapementClient(),  # type: ignore[arg-type]
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/action",
            json={
                "session_id": "sess-esc",
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
            },
        )

    assert resp.status_code == expected_status
    assert "escapement-gear" in resp.json()["detail"]


async def test_lifespan_shares_and_closes_http_client() -> None:
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="http",
            escapement_gear_mode="http",
            pendulum_cache_mode="http",
        )
    )
    shared = app.state.cache_client._http_client
    assert shared is not None
    assert app.state.escapement_client._http_client is shared
    assert app.state.chime_client._http_client is shared
    assert shared.is_closed is False

    async with app.router.lifespan_context(app):
        assert shared.is_closed is False

    assert shared.is_closed is True


async def test_concurrent_probes_on_same_session_do_not_overwrite_warm_targets() -> None:
    class SlowEscapementClient(MockEscapementGearClient):
        async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
            await asyncio.sleep(0.03)
            return await super().tick(request)

    cache = MockPendulumCacheClient()
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=cache,
        escapement_client=SlowEscapementClient(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess_resp = await client.post("/api/session", json={})
        session_id = sess_resp.json()["session_id"]

        r1, r2 = await asyncio.gather(
            client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": "chime-regulator",
                    "value": 50,
                },
            ),
            client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": "escapement-gear",
                    "value": 50,
                },
            ),
        )
        assert r1.status_code == 200
        assert r2.status_code == 200

    saved = await cache.get_state(session_id)
    assert saved is not None
    assert set(saved.warm_targets) == {"chime-regulator", "escapement-gear"}


async def test_action_waterfall_records_measured_pendulum_cache_duration() -> None:
    class SlowCacheClient(MockPendulumCacheClient):
        async def get_state(self, session_id: str) -> CachedSessionState | None:
            await asyncio.sleep(0.05)
            return await super().get_state(session_id)

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=SlowCacheClient(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess_resp = await client.post("/api/session", json={})
        session_id = sess_resp.json()["session_id"]

        action_resp = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "PROBE",
                "target": "pendulum-cache",
                "value": 50,
            },
        )

    assert action_resp.status_code == 200
    spans = action_resp.json()["latest_trace"]["spans"]
    cache_span = next(s for s in spans if s["service_name"] == "pendulum-cache")
    assert cache_span["duration_ms"] >= 40


async def test_stage1_probe_routes_directly_to_target_service() -> None:
    calls: list[str] = []

    class TrackingCacheClient(MockPendulumCacheClient):
        async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
            calls.append("pendulum-cache.probe")
            return await super().probe(request)

    class TrackingEscapementClient(MockEscapementGearClient):
        async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
            calls.append("escapement-gear.tick")
            return await super().tick(request)

        async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
            calls.append("escapement-gear.probe")
            return await super().probe(request)

    class TrackingChimeClient(MockChimeRegulatorClient):
        async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
            calls.append("chime-regulator.probe")
            return await super().probe(request)

    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        cache_client=TrackingCacheClient(),
        escapement_client=TrackingEscapementClient(),
        chime_client=TrackingChimeClient(),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess_resp = await client.post("/api/session", json={})
        session_id = sess_resp.json()["session_id"]

        for target in ("pendulum-cache", "escapement-gear", "chime-regulator"):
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
            spans = resp.json()["latest_trace"]["spans"]
            assert any(s["operation_name"] == f"probe.{target}" for s in spans)
            for span in spans:
                assert not any(k.startswith("gauge.") for k in span["attributes"])
            if target == "chime-regulator":
                probe_span = next(
                    s for s in spans if s["operation_name"] == "probe.chime-regulator"
                )
                index_span = next(
                    s for s in spans if s["operation_name"] == "POST /internal/traces"
                )
                assert probe_span["duration_ms"] == 780
                assert index_span["duration_ms"] < probe_span["duration_ms"]

    assert calls == [
        "pendulum-cache.probe",
        "escapement-gear.probe",
        "chime-regulator.probe",
    ]


async def test_stage_state_exposes_warm_targets_across_session_probe_and_reset() -> None:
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
        created = await client.post("/api/session", json={})
        assert created.status_code == 200
        session_id = created.json()["session_id"]
        assert created.json()["state"]["warm_targets"] == []

        probed = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "PROBE",
                "target": "pendulum-cache",
                "value": 50,
            },
        )
        assert probed.status_code == 200
        assert probed.json()["state"]["warm_targets"] == ["pendulum-cache"]

        resumed = await client.post("/api/session", json={"session_id": session_id})
        assert resumed.status_code == 200
        assert resumed.json()["state"]["warm_targets"] == ["pendulum-cache"]

        reset = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "RESET",
                "target": "pendulum-cache",
                "value": 50,
            },
        )
        assert reset.status_code == 200
        assert reset.json()["state"]["warm_targets"] == []


async def test_stage_state_persists_calibration_values_across_action_session_and_reset() -> None:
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
        created = await client.post("/api/session", json={})
        assert created.status_code == 200
        session_id = created.json()["session_id"]
        init_state = created.json()["state"]
        assert init_state["calibrated_targets"] == []
        assert init_state["calibration_values"] == {}
        assert init_state["slider_value"] == 50

        cal_chime = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "chime-regulator",
                "value": 75,
            },
        )
        assert cal_chime.status_code == 200
        chime_state = cal_chime.json()["state"]
        assert chime_state["calibrated_targets"] == ["chime-regulator"]
        assert chime_state["calibration_values"] == {"chime-regulator": 75}
        assert chime_state["slider_value"] == 75

        cal_esc = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": 20,
            },
        )
        assert cal_esc.status_code == 200
        esc_state = cal_esc.json()["state"]
        assert esc_state["calibrated_targets"] == ["chime-regulator", "escapement-gear"]
        assert esc_state["calibration_values"] == {
            "chime-regulator": 75,
            "escapement-gear": 20,
        }
        assert esc_state["slider_value"] == 20

        reloaded = await client.post("/api/session", json={"session_id": session_id})
        assert reloaded.status_code == 200
        reloaded_state = reloaded.json()["state"]
        assert reloaded_state["selected_target"] == "chime-regulator"
        assert reloaded_state["calibrated_targets"] == ["chime-regulator", "escapement-gear"]
        assert reloaded_state["calibration_values"] == {
            "chime-regulator": 75,
            "escapement-gear": 20,
        }
        assert reloaded_state["slider_value"] == 75

        reset = await client.post(
            "/api/action",
            json={
                "session_id": session_id,
                "stage_id": 1,
                "action": "RESET",
                "target": "chime-regulator",
                "value": 75,
            },
        )
        assert reset.status_code == 200
        reset_state = reset.json()["state"]
        assert reset_state["calibrated_targets"] == []
        assert reset_state["calibration_values"] == {}
        assert reset_state["slider_value"] == 50


def test_update_chime_span_timing_shrinks_root_when_indexing_is_faster_than_default() -> None:
    from datetime import UTC, datetime

    from switchboard_room.main import _update_chime_span_timing
    from switchboard_room.models import Span, TraceWaterfall

    wf = TraceWaterfall(
        trace_id="trace-1",
        timestamp=datetime(2026, 12, 19, 1, 0, 0, tzinfo=UTC),
        action="PROBE",
        target="pendulum-cache",
        total_duration_ms=106,
        status="OK",
        spans=[
            Span(
                span_id="root",
                parent_span_id=None,
                service_name="switchboard-room",
                operation_name="POST /api/action (PROBE)",
                start_offset_ms=0,
                duration_ms=106,
                status="OK",
                attributes={},
            ),
            Span(
                span_id="chime",
                parent_span_id="root",
                service_name="chime-regulator",
                operation_name="POST /internal/traces",
                start_offset_ms=100,
                duration_ms=6,
                status="OK",
                attributes={},
            ),
        ],
    )

    updated = _update_chime_span_timing(wf, 1)
    assert updated.total_duration_ms == 101
    assert updated.spans[0].duration_ms == 101
    assert updated.spans[1].duration_ms == 1
