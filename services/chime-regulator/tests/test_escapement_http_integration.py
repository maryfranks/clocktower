"""Integration tests for chime-regulator HTTP wiring to escapement-gear."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator

import fakeredis.aioredis
import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from chime_regulator.auth import OidcAuthHeaderProvider
from chime_regulator.clients import (
    HttpEscapementGearClient,
    MockEscapementGearClient,
)
from chime_regulator.config import Settings
from chime_regulator.main import create_app
from chime_regulator.models import CachedSessionState, InternalRegulateResponse, InternalTickRequest
from chime_regulator.trace_store import RedisTraceStore


@pytest.fixture
async def fake_redis() -> AsyncGenerator[fakeredis.aioredis.FakeRedis, None]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    yield client
    await client.aclose()


class _InMemoryCacheClient:
    def __init__(self, initial_states: dict[str, CachedSessionState] | None = None) -> None:
        self._states: dict[str, CachedSessionState] = {
            sid: state.model_copy(deep=True) for sid, state in (initial_states or {}).items()
        }

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        state = self._states.get(session_id)
        return state.model_copy(deep=True) if state is not None else None

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        stored = state.model_copy(deep=True)
        self._states[session_id] = stored
        return stored.model_copy(deep=True)


@pytest.fixture
def cache_client() -> _InMemoryCacheClient:
    return _InMemoryCacheClient(
        initial_states={
            "sess-http": CachedSessionState(
                session_id="sess-http",
                stage_id=1,
                warm_targets=[],
                calibrated_targets=[],
                calibration_values={},
                stage_completed=False,
            )
        }
    )


async def test_http_escapement_client_oidc_local_vs_prod() -> None:
    seen_auth_headers: list[str | None] = []
    seen_audiences: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers.append(request.headers.get("authorization"))
        assert request.url.path == "/internal/tick"
        body = json.loads(request.content.decode())
        cold_start = not body["is_warm"]
        return httpx.Response(
            200,
            json={
                "duration_ms": 750 if cold_start else 35,
                "cold_start": cold_start,
                "status": "OK",
                "message": "PROBE escapement-gear: cold-start response recorded.",
                "span": {
                    "span_id": "1234567890abcdef",
                    "parent_span_id": None,
                    "service_name": "escapement-gear",
                    "operation_name": "probe.escapement-gear",
                    "start_offset_ms": 0,
                    "duration_ms": 750 if cold_start else 35,
                    "status": "OK",
                    "attributes": {
                        "container.cold_start": cold_start,
                        "target.warm": True,
                        "action.value": 50,
                    },
                },
            },
        )

    transport = httpx.MockTransport(handler)
    req = InternalTickRequest(
        session_id="sess-http",
        stage_id=1,
        action="PROBE",
        target="escapement-gear",
        value=50,
        is_warm=False,
    )

    async with httpx.AsyncClient(transport=transport) as http_client:
        local_client = HttpEscapementGearClient(
            base_url="https://escapement.internal",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=2.0,
            http_client=http_client,
        )
        local_resp = await local_client.tick(req)
        assert local_resp.cold_start is True

        def fake_token_fetcher(audience: str) -> str:
            seen_audiences.append(audience)
            return "oidc-token-xyz"

        prod_client = HttpEscapementGearClient(
            base_url="https://escapement.internal",
            auth_provider=OidcAuthHeaderProvider(env="prod", token_fetcher=fake_token_fetcher),
            timeout_seconds=2.0,
            http_client=http_client,
        )
        prod_resp = await prod_client.tick(req)
        assert prod_resp.cold_start is True

    assert seen_auth_headers == [None, "Bearer oidc-token-xyz"]
    assert seen_audiences == ["https://escapement.internal"]


async def test_http_escapement_client_enforces_per_hop_timeout(
    fake_redis: fakeredis.aioredis.FakeRedis,
    cache_client: _InMemoryCacheClient,
) -> None:
    observed_timeouts: list[object] = []

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        observed_timeouts.append(request.extensions.get("timeout"))
        raise httpx.ReadTimeout("Simulated per-hop timeout", request=request)

    transport = httpx.MockTransport(slow_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        escapement = HttpEscapementGearClient(
            base_url="https://escapement.internal",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=0.05,
            http_client=http_client,
        )
        with pytest.raises(httpx.TimeoutException):
            await escapement.tick(
                InternalTickRequest(
                    session_id="sess-http",
                    stage_id=1,
                    action="PROBE",
                    target="escapement-gear",
                    value=50,
                    is_warm=False,
                )
            )

        store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
        app = create_app(
            settings=Settings(env="local", downstream_timeout_seconds=0.05),
            cache_client=cache_client,
            escapement_client=escapement,
            trace_store=store,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api_client:
            resp = await api_client.post(
                "/internal/regulate",
                json={
                    "session_id": "sess-http",
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": "escapement-gear",
                    "value": 50,
                },
            )
        assert resp.status_code == 504
        assert len(observed_timeouts) == 2
        for timeout_cfg in observed_timeouts:
            assert isinstance(timeout_cfg, dict)
            assert timeout_cfg["read"] == 0.05


async def test_regulate_merges_http_escapement_child_span_into_waterfall(
    fake_redis: fakeredis.aioredis.FakeRedis,
    cache_client: _InMemoryCacheClient,
) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    def handler(request: httpx.Request) -> httpx.Response:
        assert "traceparent" in request.headers
        return httpx.Response(
            200,
            json={
                "duration_ms": 742,
                "cold_start": True,
                "status": "OK",
                "message": "PROBE escapement-gear: cold-start response recorded.",
                "span": {
                    "span_id": "fedcba0987654321",
                    "parent_span_id": None,
                    "service_name": "escapement-gear",
                    "operation_name": "probe.escapement-gear",
                    "start_offset_ms": 0,
                    "duration_ms": 742,
                    "status": "OK",
                    "attributes": {
                        "container.cold_start": True,
                        "target.warm": True,
                        "action.value": 50,
                    },
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        escapement = HttpEscapementGearClient(
            base_url="http://escapement-gear.local",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=5.0,
            http_client=http_client,
        )
        store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
        app = create_app(
            settings=Settings(env="local"),
            cache_client=cache_client,
            escapement_client=escapement,
            trace_store=store,
            tracer_provider=provider,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api_client:
            resp = await api_client.post(
                "/internal/regulate",
                json={
                    "session_id": "sess-http",
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": "escapement-gear",
                    "value": 50,
                },
            )

    assert resp.status_code == 200
    parsed = InternalRegulateResponse.model_validate(resp.json())
    spans = parsed.latest_trace.spans
    assert len(spans) == 3

    root_span = spans[0]
    cache_span = spans[1]
    escapement_span = spans[2]

    assert root_span.service_name == "chime-regulator"
    assert cache_span.service_name == "pendulum-cache"
    assert escapement_span.span_id == "fedcba0987654321"
    assert escapement_span.service_name == "escapement-gear"
    assert escapement_span.parent_span_id == root_span.span_id
    assert escapement_span.start_offset_ms > cache_span.start_offset_ms
    assert escapement_span.duration_ms == 742
    assert escapement_span.attributes["container.cold_start"] is True
    assert "gauge.reserve_pressure" in escapement_span.attributes
    assert parsed.gauges.resonance_drag == 78.0


def test_create_app_wires_http_or_mock_escapement_by_mode(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
    http_app = create_app(
        settings=Settings(env="local", escapement_gear_mode="http"),
        trace_store=store,
    )
    mock_app = create_app(
        settings=Settings(env="local", escapement_gear_mode="mock"),
        trace_store=store,
    )
    assert isinstance(http_app.state.escapement_client, HttpEscapementGearClient)
    assert isinstance(mock_app.state.escapement_client, MockEscapementGearClient)
