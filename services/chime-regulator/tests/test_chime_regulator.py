"""Offline unit tests for chime-regulator using fakeredis and InMemorySpanExporter."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import fakeredis.aioredis
import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from redis.exceptions import ConnectionError as RedisConnectionError

from chime_regulator.config import Settings
from chime_regulator.main import create_app
from chime_regulator.models import Span, TracesResponse, TraceWaterfall
from chime_regulator.trace_store import RedisTraceStore


class FailingRedisClient:
    """Stub redis.asyncio client that raises ConnectionError on all operations."""

    def pipeline(self, transaction: bool = True) -> _FailingPipeline:
        return _FailingPipeline()

    async def lrange(self, key: str, start: int, end: int) -> list[bytes]:
        raise RedisConnectionError("Simulated Redis outage during lrange")


class _FailingPipeline:
    async def __aenter__(self) -> _FailingPipeline:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def lpush(self, key: str, value: str) -> None:
        return None

    def ltrim(self, key: str, start: int, end: int) -> None:
        return None

    def expire(self, key: str, seconds: int) -> None:
        return None

    async def execute(self) -> list[object]:
        raise RedisConnectionError("Simulated Redis outage during pipeline execute")


def _sample_waterfall(trace_id: str, action: str = "PROBE") -> TraceWaterfall:
    return TraceWaterfall(
        trace_id=trace_id,
        timestamp=datetime.now(UTC),
        action=action,  # type: ignore[arg-type]
        target="escapement-gear",
        total_duration_ms=42,
        status="OK",
        spans=[
            Span(
                span_id="span-root",
                parent_span_id=None,
                service_name="switchboard-room",
                operation_name=f"POST /api/action ({action})",
                start_offset_ms=0,
                duration_ms=42,
                status="OK",
                attributes={"action.type": action},
            )
        ],
    )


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
    provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    store = RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600)
    app = create_app(
        settings=Settings(env="local"),
        trace_store=store,
        tracer_provider=provider,
    )
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_health_endpoint(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        resp_health = await client.get("/health")

    assert resp_health.status_code == 200
    assert resp_health.json() == {"status": "ok"}


async def test_legacy_orchestration_endpoints_are_removed(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        session_resp = await client.post("/internal/session", json={})
        regulate_resp = await client.post("/internal/regulate", json={})

    assert session_resp.status_code == 404
    assert regulate_resp.status_code == 404


async def test_get_traces_returns_empty_list_when_unindexed(
    async_client: httpx.AsyncClient,
) -> None:
    async with async_client as client:
        resp = await client.get("/internal/traces/unknown-session")

    assert resp.status_code == 200
    parsed = TracesResponse.model_validate(resp.json())
    assert parsed.session_id == "unknown-session"
    assert parsed.traces == []


async def test_post_and_get_traces_ring_buffer_max_5_newest_first(
    async_client: httpx.AsyncClient,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    async with async_client as client:
        for idx in range(7):
            wf = _sample_waterfall(trace_id=f"trace-{idx}")
            post_resp = await client.post(
                "/internal/traces/sess-ring",
                json=wf.model_dump(mode="json"),
            )
            assert post_resp.status_code == 200
            post_parsed = TracesResponse.model_validate(post_resp.json())
            assert post_parsed.traces[0].trace_id == f"trace-{idx}"
            assert len(post_parsed.traces) <= 5

        get_resp = await client.get("/internal/traces/sess-ring")

    assert get_resp.status_code == 200
    parsed = TracesResponse.model_validate(get_resp.json())
    assert [t.trace_id for t in parsed.traces] == [
        "trace-6",
        "trace-5",
        "trace-4",
        "trace-3",
        "trace-2",
    ]
    ttl = await fake_redis.ttl("clocktower:traces:sess-ring")
    assert 0 < ttl <= 3600


async def test_trace_endpoints_degrade_gracefully_on_redis_outage(
    span_exporter: InMemorySpanExporter,
) -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    failing_store = RedisTraceStore(
        client=FailingRedisClient(),  # type: ignore[arg-type]
        max_traces=5,
        ttl_seconds=3600,
    )
    app = create_app(
        settings=Settings(env="local"),
        trace_store=failing_store,
        tracer_provider=provider,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        wf = _sample_waterfall(trace_id="trace-fail")
        post_resp = await client.post(
            "/internal/traces/sess-outage",
            json=wf.model_dump(mode="json"),
        )
        get_resp = await client.get("/internal/traces/sess-outage")

    assert post_resp.status_code == 200
    assert TracesResponse.model_validate(post_resp.json()).traces == []
    assert get_resp.status_code == 200
    assert TracesResponse.model_validate(get_resp.json()).traces == []


async def test_w3c_traceparent_context_is_extracted(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id_hex = "4bf92f3577b34da6a3ce929d0e0e4736"
    parent_span_hex = "00f067aa0ba902b7"
    traceparent = f"00-{trace_id_hex}-{parent_span_hex}-01"

    async with async_client as client:
        wf = _sample_waterfall(trace_id=trace_id_hex)
        resp = await client.post(
            "/internal/traces/sess-otel",
            json=wf.model_dump(mode="json"),
            headers={"traceparent": traceparent},
        )

    assert resp.status_code == 200
    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert f"{spans[0].context.trace_id:032x}" == trace_id_hex
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == parent_span_hex


async def test_custom_traceparent_header_overrides_rewritten_traceparent(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id_hex = "4bf92f3577b34da6a3ce929d0e0e4736"
    original_parent = "1111111111111111"
    rewritten_parent = "2222222222222222"

    async with async_client as client:
        wf = _sample_waterfall(trace_id=trace_id_hex)
        resp = await client.post(
            "/internal/traces/sess-otel-override",
            json=wf.model_dump(mode="json"),
            headers={
                "traceparent": f"00-{trace_id_hex}-{rewritten_parent}-01",
                "x-clocktower-traceparent": f"00-{trace_id_hex}-{original_parent}-01",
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
        cold_start_delay_ms=40,
        warm_baseline_delay_ms=5,
    )
    app = create_app(
        settings=cfg,
        trace_store=RedisTraceStore(fake_redis, max_traces=5, ttl_seconds=3600),
        tracer_provider=provider,
    )
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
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
    assert first_body["span"]["operation_name"] == "probe.chime-regulator"
    assert first_body["span"]["attributes"]["container.cold_start"] is True

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 3
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == parent_id


async def test_probe_applies_cold_start_delay_after_traces_endpoint_warms_process(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    cfg = Settings(
        env="local",
        redis_url="redis://localhost:6379/0",
        cold_start_delay_ms=40,
        warm_baseline_delay_ms=5,
    )
    app = create_app(
        settings=cfg,
        trace_store=RedisTraceStore(fake_redis, max_traces=5, ttl_seconds=3600),
        tracer_provider=TracerProvider(),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Resume wakes the container via /internal/traces before any /internal/probe
        await client.get("/internal/traces/sess-1")
        probe = await client.post(
            "/internal/probe",
            json={"session_id": "sess-1", "stage_id": 1, "is_warm": False},
        )

    assert probe.status_code == 200
    body = probe.json()
    assert body["cold_start"] is True
    assert body["duration_ms"] >= 40


async def test_corrupt_trace_entries_in_redis_are_skipped(
    async_client: httpx.AsyncClient,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    valid = _sample_waterfall(trace_id="trace-valid")
    await fake_redis.lpush("clocktower:traces:sess-corrupt", valid.model_dump_json())  # type: ignore[misc]
    await fake_redis.lpush("clocktower:traces:sess-corrupt", "{not-valid-json")  # type: ignore[misc]

    async with async_client as client:
        resp = await client.get("/internal/traces/sess-corrupt")

    assert resp.status_code == 200
    parsed = TracesResponse.model_validate(resp.json())
    assert [t.trace_id for t in parsed.traces] == ["trace-valid"]
