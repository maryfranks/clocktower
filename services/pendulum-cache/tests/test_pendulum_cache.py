"""Offline unit tests for pendulum-cache using fakeredis and InMemorySpanExporter."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import fakeredis.aioredis
import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from pendulum_cache.config import Settings
from pendulum_cache.main import create_app
from pendulum_cache.models import CachedSessionState
from pendulum_cache.store import RedisSessionStateStore


@pytest.fixture
def span_exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
async def fake_redis() -> AsyncGenerator[fakeredis.aioredis.FakeRedis, None]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    yield client
    await client.aclose()


@pytest.fixture
def async_client(
    fake_redis: fakeredis.aioredis.FakeRedis,
    span_exporter: InMemorySpanExporter,
) -> httpx.AsyncClient:
    provider = TracerProvider()
    # BatchSpanProcessor buffers spans until force_flush() runs on request completion.
    provider.add_span_processor(BatchSpanProcessor(span_exporter))
    store = RedisSessionStateStore(client=fake_redis, ttl_seconds=600)
    app = create_app(
        settings=Settings(env="local", session_ttl_seconds=600),
        state_store=store,
        tracer_provider=provider,
    )
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_health_returns_200(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        resp = await client.get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_get_uncached_session_returns_404(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    async with async_client as client:
        resp = await client.get("/internal/state/missing-session")

    assert resp.status_code == 404
    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "pendulum_cache.get_state"
    assert spans[0].attributes is not None
    assert spans[0].attributes.get("cache.hit") is False


async def test_post_and_get_session_state_with_bounded_ttl(
    async_client: httpx.AsyncClient,
    fake_redis: fakeredis.aioredis.FakeRedis,
    span_exporter: InMemorySpanExporter,
) -> None:
    payload = {
        "session_id": "sess-123",
        "stage_id": 1,
        "warm_targets": ["pendulum-cache"],
        "calibrated_targets": [],
        "calibration_values": {},
        "stage_completed": False,
    }

    async with async_client as client:
        post_resp = await client.post("/internal/state/sess-123", json=payload)
        get_resp = await client.get("/internal/state/sess-123")

    assert post_resp.status_code == 200
    post_body = post_resp.json()
    assert set(post_body.keys()) == {
        "session_id",
        "stage_id",
        "warm_targets",
        "calibrated_targets",
        "calibration_values",
        "stage_completed",
    }
    parsed = CachedSessionState.model_validate(post_body)
    assert parsed.session_id == "sess-123"
    assert parsed.warm_targets == ["pendulum-cache"]

    assert get_resp.status_code == 200
    assert CachedSessionState.model_validate(get_resp.json()) == parsed

    ttl = await fake_redis.ttl("clocktower:session:sess-123")
    assert 0 < ttl <= 600

    spans = span_exporter.get_finished_spans()
    assert [s.name for s in spans] == [
        "pendulum_cache.set_state",
        "pendulum_cache.get_state",
    ]
    assert spans[0].attributes is not None
    assert spans[0].attributes.get("cache.ttl_seconds") == 600
    assert spans[1].attributes is not None
    assert spans[1].attributes.get("cache.hit") is True


async def test_traceparent_context_propagation(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    parent_span_id = "b7ad6b7169203331"
    traceparent = f"00-{trace_id}-{parent_span_id}-01"

    async with async_client as client:
        resp = await client.post(
            "/internal/state/sess-trace",
            json={
                "session_id": "sess-trace",
                "stage_id": 1,
                "warm_targets": [],
                "calibrated_targets": [],
                "calibration_values": {},
                "stage_completed": False,
            },
            headers={"traceparent": traceparent},
        )

    assert resp.status_code == 200
    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    ctx = spans[0].get_span_context()
    assert ctx is not None
    assert f"{ctx.trace_id:032x}" == trace_id
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == parent_span_id


async def test_custom_traceparent_header_overrides_rewritten_traceparent(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    original_parent = "1111111111111111"
    rewritten_parent = "2222222222222222"

    async with async_client as client:
        resp = await client.post(
            "/internal/state/sess-trace-override",
            json={
                "session_id": "sess-trace-override",
                "stage_id": 1,
                "warm_targets": [],
                "calibrated_targets": [],
                "calibration_values": {},
                "stage_completed": False,
            },
            headers={
                "traceparent": f"00-{trace_id}-{rewritten_parent}-01",
                "x-clocktower-traceparent": f"00-{trace_id}-{original_parent}-01",
            },
        )

    assert resp.status_code == 200
    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == original_parent


async def test_probe_hybrid_cold_start_and_trace_propagation(
    fake_redis: fakeredis.aioredis.FakeRedis,
    span_exporter: InMemorySpanExporter,
) -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    cfg = Settings(
        env="local",
        redis_url="redis://localhost:6379/0",
        session_ttl_seconds=3600,
        cold_start_delay_ms=40,
        warm_baseline_delay_ms=5,
    )
    app = create_app(
        settings=cfg,
        state_store=RedisSessionStateStore(fake_redis, ttl_seconds=3600),
        tracer_provider=provider,
    )
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    parent_id = "3333333333333333"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        first = await client.post(
            "/internal/probe",
            json={"session_id": "s1", "stage_id": 1, "is_warm": True},
            headers={
                "traceparent": f"00-{trace_id}-4444444444444444-01",
                "x-clocktower-traceparent": f"00-{trace_id}-{parent_id}-01",
            },
        )
        second = await client.post(
            "/internal/probe",
            json={"session_id": "s2", "stage_id": 1, "is_warm": False},
        )
        third = await client.post(
            "/internal/probe",
            json={"session_id": "s2", "stage_id": 1, "is_warm": True},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 200

    first_body = first.json()
    second_body = second.json()
    third_body = third.json()

    assert first_body["cold_start"] is True
    assert first_body["duration_ms"] < 40
    assert second_body["cold_start"] is True
    assert second_body["duration_ms"] >= 40
    assert third_body["cold_start"] is False
    assert third_body["duration_ms"] < 40
    assert first_body["span"]["operation_name"] == "probe.pendulum-cache"
    assert first_body["span"]["attributes"]["container.cold_start"] is True

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 3
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == parent_id


async def test_probe_applies_cold_start_delay_after_state_endpoint_warms_process(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    cfg = Settings(
        env="local",
        redis_url="redis://localhost:6379/0",
        session_ttl_seconds=3600,
        cold_start_delay_ms=40,
        warm_baseline_delay_ms=5,
    )
    app = create_app(
        settings=cfg,
        state_store=RedisSessionStateStore(fake_redis, ttl_seconds=3600),
        tracer_provider=TracerProvider(),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Session init wakes the container via /internal/state before any /internal/probe
        await client.get("/internal/state/sess-none")
        probe = await client.post(
            "/internal/probe",
            json={"session_id": "sess-1", "stage_id": 1, "is_warm": False},
        )

    assert probe.status_code == 200
    body = probe.json()
    assert body["cold_start"] is True
    assert body["duration_ms"] >= 40


async def test_stage_advancement_overwrite_clears_stage_scoped_fields(
    async_client: httpx.AsyncClient,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    completed_stage_payload = {
        "session_id": "sess-advance",
        "stage_id": 1,
        "warm_targets": ["chime-regulator", "escapement-gear", "pendulum-cache"],
        "calibrated_targets": ["escapement-gear"],
        "calibration_values": {"escapement-gear": 75},
        "stage_completed": True,
    }
    advanced_stage_payload = {
        "session_id": "sess-advance",
        "stage_id": 2,
        "warm_targets": [],
        "calibrated_targets": [],
        "calibration_values": {},
        "stage_completed": False,
    }

    async with async_client as client:
        first_resp = await client.post("/internal/state/sess-advance", json=completed_stage_payload)
        assert first_resp.status_code == 200
        assert CachedSessionState.model_validate(first_resp.json()).stage_completed is True

        second_resp = await client.post("/internal/state/sess-advance", json=advanced_stage_payload)
        assert second_resp.status_code == 200
        get_resp = await client.get("/internal/state/sess-advance")

    assert get_resp.status_code == 200
    body = get_resp.json()
    assert set(body.keys()) == {
        "session_id",
        "stage_id",
        "warm_targets",
        "calibrated_targets",
        "calibration_values",
        "stage_completed",
    }
    parsed = CachedSessionState.model_validate(body)
    assert parsed.stage_id == 2
    assert parsed.stage_completed is False
    assert parsed.warm_targets == []
    assert parsed.calibrated_targets == []
    assert parsed.calibration_values == {}

    ttl = await fake_redis.ttl("clocktower:session:sess-advance")
    assert 0 < ttl <= 600


@pytest.mark.parametrize(
    "invalid_payload",
    [
        {
            "session_id": "sess-bad",
            "stage_id": 6,
            "warm_targets": [],
            "calibrated_targets": [],
            "calibration_values": {},
            "stage_completed": False,
        },
        {
            "session_id": "sess-bad",
            "stage_id": 1,
            "warm_targets": ["unknown-target"],
            "calibrated_targets": [],
            "calibration_values": {},
            "stage_completed": False,
        },
    ],
)
async def test_cached_session_state_rejects_invalid_openapi_fields(
    async_client: httpx.AsyncClient,
    invalid_payload: dict[str, object],
) -> None:
    async with async_client as client:
        resp = await client.post("/internal/state/sess-bad", json=invalid_payload)

    assert resp.status_code == 422


async def test_redis_errors_return_503_instead_of_unhandled_500() -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError

    class FailingStore:
        async def get_state(self, session_id: str) -> CachedSessionState | None:
            raise RedisConnectionError("Simulated Redis outage")

        async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
            raise RedisConnectionError("Simulated Redis outage")

    app = create_app(settings=Settings(env="local"), state_store=FailingStore())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        get_resp = await client.get("/internal/state/sess-outage")
        post_resp = await client.post(
            "/internal/state/sess-outage",
            json={
                "session_id": "sess-outage",
                "stage_id": 1,
                "warm_targets": [],
                "calibrated_targets": [],
                "calibration_values": {},
                "stage_completed": False,
            },
        )

    assert get_resp.status_code == 503
    assert post_resp.status_code == 503
