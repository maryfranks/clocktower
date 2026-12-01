"""Integration tests for chime-regulator HTTP wiring to pendulum-cache."""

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
from chime_regulator.clients import HttpPendulumCacheClient, MockEscapementGearClient
from chime_regulator.config import Settings
from chime_regulator.main import create_app
from chime_regulator.models import (
    CachedSessionState,
    InternalRegulateResponse,
    SessionResponse,
)
from chime_regulator.trace_store import RedisTraceStore


@pytest.fixture
async def fake_redis() -> AsyncGenerator[fakeredis.aioredis.FakeRedis, None]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    yield client
    await client.aclose()


async def test_http_pendulum_cache_client_oidc_local_vs_prod_and_roundtrip() -> None:
    seen_auth_headers: list[str | None] = []
    seen_audiences: list[str] = []
    seen_traceparents: list[str | None] = []
    stored: dict[str, dict[str, object]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers.append(request.headers.get("authorization"))
        seen_traceparents.append(request.headers.get("traceparent"))
        session_id = request.url.path.rsplit("/", maxsplit=1)[-1]

        if request.method == "GET":
            if session_id not in stored:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json=stored[session_id])

        if request.method == "POST":
            payload = json.loads(request.content.decode())
            stored[session_id] = payload
            return httpx.Response(200, json=payload)

        return httpx.Response(405)

    transport = httpx.MockTransport(handler)
    state = CachedSessionState(
        session_id="sess-cache-1",
        stage_id=1,
        warm_targets=["pendulum-cache"],
        calibrated_targets=[],
        calibration_values={},
        stage_completed=False,
    )

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(InMemorySpanExporter()))
    tracer = provider.get_tracer("test")

    async with httpx.AsyncClient(transport=transport) as http_client:
        local_client = HttpPendulumCacheClient(
            base_url="https://pendulum.internal",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=2.0,
            http_client=http_client,
        )
        assert await local_client.get_state("sess-cache-1") is None

        def fake_token_fetcher(audience: str) -> str:
            seen_audiences.append(audience)
            return "oidc-cache-token"

        prod_client = HttpPendulumCacheClient(
            base_url="https://pendulum.internal",
            auth_provider=OidcAuthHeaderProvider(env="prod", token_fetcher=fake_token_fetcher),
            timeout_seconds=2.0,
            http_client=http_client,
        )
        with tracer.start_as_current_span("parent.span"):
            saved = await prod_client.set_state("sess-cache-1", state)
            fetched = await prod_client.get_state("sess-cache-1")

    assert saved == state
    assert fetched == state
    assert seen_auth_headers == [
        None,
        "Bearer oidc-cache-token",
        "Bearer oidc-cache-token",
    ]
    assert seen_audiences == ["https://pendulum.internal", "https://pendulum.internal"]
    assert seen_traceparents[1] is not None
    assert seen_traceparents[2] is not None


async def test_chime_regulator_maps_pendulum_cache_timeout_and_error(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    async def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Simulated pendulum-cache timeout", request=request)

    store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as http_client:
        timeout_cache = HttpPendulumCacheClient(
            base_url="https://pendulum.internal",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=0.05,
            http_client=http_client,
        )
        app = create_app(
            settings=Settings(env="local", downstream_timeout_seconds=0.05),
            cache_client=timeout_cache,
            escapement_client=MockEscapementGearClient(),
            trace_store=store,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api_client:
            resp = await api_client.post("/internal/session", json={"session_id": "sess-timeout"})
        assert resp.status_code == 504

    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "Redis unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as http_client:
        err_cache = HttpPendulumCacheClient(
            base_url="https://pendulum.internal",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=2.0,
            http_client=http_client,
        )
        app = create_app(
            settings=Settings(env="local"),
            cache_client=err_cache,
            escapement_client=MockEscapementGearClient(),
            trace_store=store,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api_client:
            resp = await api_client.post("/internal/session", json={"session_id": "sess-err"})
        assert resp.status_code == 502


async def test_chime_regulator_session_and_regulate_over_http_cache(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    backing_store: dict[str, dict[str, object]] = {}

    def cache_handler(request: httpx.Request) -> httpx.Response:
        session_id = request.url.path.rsplit("/", maxsplit=1)[-1]
        if request.method == "GET":
            if session_id not in backing_store:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json=backing_store[session_id])
        if request.method == "POST":
            payload = json.loads(request.content.decode())
            backing_store[session_id] = payload
            return httpx.Response(200, json=payload)
        return httpx.Response(405)

    store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
    async with httpx.AsyncClient(transport=httpx.MockTransport(cache_handler)) as http_client:
        cache = HttpPendulumCacheClient(
            base_url="http://pendulum-cache.local",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            timeout_seconds=5.0,
            http_client=http_client,
        )
        app = create_app(
            settings=Settings(env="local"),
            cache_client=cache,
            escapement_client=MockEscapementGearClient(),
            trace_store=store,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api_client:
            sess_resp = await api_client.post("/internal/session", json={"session_id": None})
            assert sess_resp.status_code == 200
            session = SessionResponse.model_validate(sess_resp.json())

            reg_resp = await api_client.post(
                "/internal/regulate",
                json={
                    "session_id": session.session_id,
                    "stage_id": 1,
                    "action": "PROBE",
                    "target": "pendulum-cache",
                    "value": 50,
                },
            )
            assert reg_resp.status_code == 200
            regulated = InternalRegulateResponse.model_validate(reg_resp.json())
            assert regulated.state.stage_completed is False
            assert backing_store[session.session_id]["warm_targets"] == ["pendulum-cache"]


def test_create_app_wires_http_pendulum_cache_by_default(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
    app = create_app(
        settings=Settings(env="local", pendulum_cache_url="http://pendulum-cache:8003"),
        trace_store=store,
    )
    assert isinstance(app.state.cache_client, HttpPendulumCacheClient)
