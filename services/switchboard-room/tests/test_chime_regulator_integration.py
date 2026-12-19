"""Integration tests for switchboard-room HTTP orchestration across all 3 downstream services."""

from __future__ import annotations

import json

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from switchboard_room.auth import OidcAuthHeaderProvider
from switchboard_room.client import (
    HttpChimeRegulatorClient,
    HttpEscapementGearClient,
    HttpPendulumCacheClient,
)
from switchboard_room.config import Environment, Settings, load_settings
from switchboard_room.main import create_app
from switchboard_room.models import (
    ActionResponse,
    SessionResponse,
    TracesResponse,
)


def test_default_settings_use_http_downstream_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("CHIME_REGULATOR_MODE", "ESCAPEMENT_GEAR_MODE", "PENDULUM_CACHE_MODE"):
        monkeypatch.delenv(var, raising=False)
    settings = load_settings()
    assert settings.chime_regulator_mode == "http"
    assert settings.escapement_gear_mode == "http"
    assert settings.pendulum_cache_mode == "http"


@pytest.mark.parametrize("env_name", ["local", "prod"])
async def test_http_orchestration_oidc_and_gauge_stripping(
    env_name: Environment,
) -> None:
    states: dict[str, dict[str, object]] = {}
    traces: dict[str, list[dict[str, object]]] = {}
    captured_requests: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            (request.method, request.url.path, request.headers.get("authorization"))
        )
        path = request.url.path
        if path.startswith("/internal/state/"):
            sid = path.rsplit("/", 1)[-1]
            if request.method == "GET":
                if sid not in states:
                    return httpx.Response(404)
                return httpx.Response(200, json=states[sid])
            if request.method == "POST":
                states[sid] = json.loads(request.content.decode())
                return httpx.Response(200, json=states[sid])

        if path == "/internal/probe":
            req = json.loads(request.content.decode())
            cold_start = not req["is_warm"]
            duration_ms = 780 if cold_start else 35
            return httpx.Response(
                200,
                json={
                    "duration_ms": duration_ms,
                    "cold_start": cold_start,
                    "status": "OK",
                    "message": "PROBE escapement-gear ok",
                    "span": {
                        "span_id": "probe-span-1",
                        "parent_span_id": None,
                        "service_name": "escapement-gear",
                        "operation_name": "probe.escapement-gear",
                        "start_offset_ms": 0,
                        "duration_ms": duration_ms,
                        "status": "OK",
                        "attributes": {
                            "container.cold_start": cold_start,
                            "target.warm": True,
                        },
                    },
                },
            )

        if path == "/internal/tick":
            req = json.loads(request.content.decode())
            cold_start = req["action"] == "PROBE" and not req["is_warm"]
            duration_ms = 780 if cold_start else 35
            return httpx.Response(
                200,
                json={
                    "duration_ms": duration_ms,
                    "cold_start": cold_start,
                    "status": "OK",
                    "message": f"{req['action']} {req['target']} ok",
                    "span": {
                        "span_id": "tick-span-1",
                        "parent_span_id": None,
                        "service_name": "escapement-gear",
                        "operation_name": f"{req['action'].lower()}.{req['target']}",
                        "start_offset_ms": 0,
                        "duration_ms": duration_ms,
                        "status": "OK",
                        "attributes": {
                            "container.cold_start": cold_start,
                            "target.warm": True,
                        },
                    },
                },
            )

        if path.startswith("/internal/traces/"):
            sid = path.rsplit("/", 1)[-1]
            if request.method == "POST":
                wf = json.loads(request.content.decode())
                traces[sid] = [wf, *traces.get(sid, [])][:5]
                return httpx.Response(200, json={"session_id": sid, "traces": traces[sid]})
            if request.method == "GET":
                return httpx.Response(200, json={"session_id": sid, "traces": traces.get(sid, [])})

        return httpx.Response(404)

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    async_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    auth = OidcAuthHeaderProvider(
        env=env_name,
        token_fetcher=lambda audience: f"token-for-{audience}",
    )
    app = create_app(
        settings=Settings(env=env_name),
        cache_client=HttpPendulumCacheClient(
            base_url="https://pendulum.internal",
            auth_provider=auth,
            http_client=async_http,
        ),
        escapement_client=HttpEscapementGearClient(
            base_url="https://escapement.internal",
            auth_provider=auth,
            http_client=async_http,
        ),
        chime_client=HttpChimeRegulatorClient(
            base_url="https://chime.internal",
            auth_provider=auth,
            http_client=async_http,
        ),
        tracer_provider=provider,
    )

    async with (
        async_http,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        sess_resp = await client.post("/api/session", json={"session_id": "sess-http-1"})
        assert sess_resp.status_code == 200
        sess = SessionResponse.model_validate(sess_resp.json())
        assert sess.session_id == "sess-http-1"

        act_resp = await client.post(
            "/api/action",
            json={
                "session_id": "sess-http-1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
            },
        )
        assert act_resp.status_code == 200
        act = ActionResponse.model_validate(act_resp.json())
        assert act.latest_trace.spans[0].service_name == "switchboard-room"
        assert act.latest_trace.spans[0].operation_name == "POST /api/action (PROBE)"
        for span in act.latest_trace.spans:
            assert not any(k.startswith("gauge.") for k in span.attributes)

        traces_resp = await client.get("/api/traces/sess-http-1")
        assert traces_resp.status_code == 200
        tr = TracesResponse.model_validate(traces_resp.json())
        assert len(tr.traces) == 1
        for span in tr.traces[0].spans:
            assert not any(k.startswith("gauge.") for k in span.attributes)

    # Verify OIDC auth header behavior
    for _method, _path, auth_header in captured_requests:
        if env_name == "prod":
            assert auth_header is not None and auth_header.startswith("Bearer token-for-")
        else:
            assert auth_header is None

    # Verify exported OTel spans preserve gauge.* attributes
    action_spans = [s for s in exporter.get_finished_spans() if s.name == "switchboard.action"]
    assert len(action_spans) == 1
    attrs = action_spans[0].attributes or {}
    assert "gauge.mains_tension" in attrs
    assert "gauge.resonance_drag" in attrs
    assert "gauge.reserve_pressure" in attrs


async def test_action_degrades_gracefully_when_chime_regulator_fails() -> None:
    states: dict[str, dict[str, object]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/internal/state/"):
            sid = path.rsplit("/", 1)[-1]
            if request.method == "GET":
                if sid not in states:
                    return httpx.Response(404)
                return httpx.Response(200, json=states[sid])
            if request.method == "POST":
                states[sid] = json.loads(request.content.decode())
                return httpx.Response(200, json=states[sid])
        if path == "/internal/probe":
            return httpx.Response(
                200,
                json={
                    "duration_ms": 780,
                    "cold_start": True,
                    "status": "OK",
                    "message": "PROBE escapement-gear: cold-start response recorded.",
                    "span": {
                        "span_id": "probe-1",
                        "parent_span_id": None,
                        "service_name": "escapement-gear",
                        "operation_name": "probe.escapement-gear",
                        "start_offset_ms": 0,
                        "duration_ms": 780,
                        "status": "OK",
                        "attributes": {"container.cold_start": True},
                    },
                },
            )
        if path == "/internal/tick":
            return httpx.Response(
                200,
                json={
                    "duration_ms": 780,
                    "cold_start": True,
                    "status": "OK",
                    "message": "PROBE escapement-gear: cold-start response recorded.",
                    "span": {
                        "span_id": "tick-1",
                        "parent_span_id": None,
                        "service_name": "escapement-gear",
                        "operation_name": "probe.escapement-gear",
                        "start_offset_ms": 0,
                        "duration_ms": 780,
                        "status": "OK",
                        "attributes": {"container.cold_start": True},
                    },
                },
            )
        if path.startswith("/internal/traces/"):
            return httpx.Response(503, json={"detail": "chime-regulator unavailable"})
        return httpx.Response(404)

    async_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    auth = OidcAuthHeaderProvider(env="local")
    app = create_app(
        settings=Settings(env="local"),
        cache_client=HttpPendulumCacheClient("http://pendulum", auth, http_client=async_http),
        escapement_client=HttpEscapementGearClient(
            "http://escapement", auth, http_client=async_http
        ),
        chime_client=HttpChimeRegulatorClient("http://chime", auth, http_client=async_http),
    )

    async with (
        async_http,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        sess = await client.post("/api/session", json={"session_id": "sess-degraded"})
        assert sess.status_code == 200
        assert sess.json()["recent_traces"] == []

        act_resp = await client.post(
            "/api/action",
            json={
                "session_id": "sess-degraded",
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
            },
        )
        assert act_resp.status_code == 200
        parsed = ActionResponse.model_validate(act_resp.json())
        assert any("degraded" in line.lower() for line in parsed.state.chamber_logs)
        chime_spans = [s for s in parsed.latest_trace.spans if s.service_name == "chime-regulator"]
        assert len(chime_spans) == 1
        assert chime_spans[0].status == "ERROR"
        assert chime_spans[0].attributes["trace.indexed"] is False


async def test_fresh_session_skips_chime_regulator_get_traces() -> None:
    states: dict[str, dict[str, object]] = {}
    chime_calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/internal/state/"):
            sid = path.rsplit("/", 1)[-1]
            if request.method == "GET":
                if sid not in states:
                    return httpx.Response(404)
                return httpx.Response(200, json=states[sid])
            if request.method == "POST":
                states[sid] = json.loads(request.content.decode())
                return httpx.Response(200, json=states[sid])
        if path.startswith("/internal/traces/"):
            chime_calls.append((request.method, path))
            return httpx.Response(200, json={"session_id": path.rsplit("/", 1)[-1], "traces": []})
        return httpx.Response(404)

    async_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    auth = OidcAuthHeaderProvider(env="local")
    app = create_app(
        settings=Settings(env="local"),
        cache_client=HttpPendulumCacheClient("http://pendulum", auth, http_client=async_http),
        escapement_client=HttpEscapementGearClient(
            "http://escapement", auth, http_client=async_http
        ),
        chime_client=HttpChimeRegulatorClient("http://chime", auth, http_client=async_http),
    )

    async with (
        async_http,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        fresh = await client.post("/api/session", json={})
        assert fresh.status_code == 200
        fresh_id = fresh.json()["session_id"]
        assert fresh.json()["recent_traces"] == []
        assert chime_calls == []

        resumed = await client.post("/api/session", json={"session_id": fresh_id})
        assert resumed.status_code == 200
        assert chime_calls == [("GET", f"/internal/traces/{fresh_id}")]
