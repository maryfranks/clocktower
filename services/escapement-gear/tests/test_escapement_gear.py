"""Offline unit tests for escapement-gear using httpx.AsyncClient and InMemorySpanExporter."""

from __future__ import annotations

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from escapement_gear.config import Settings
from escapement_gear.main import create_app
from escapement_gear.models import InternalTickResponse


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
            cold_start_delay_ms=120,
            warm_baseline_delay_ms=15,
        ),
        tracer_provider=provider,
    )
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_health_returns_200(async_client: httpx.AsyncClient) -> None:
    async with async_client as client:
        resp = await client.get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_cold_start_then_warm_baseline_and_otel_spans(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    payload = {
        "session_id": "sess-1",
        "stage_id": 1,
        "action": "PROBE",
        "target": "escapement-gear",
        "value": 50,
        "is_warm": False,
    }

    async with async_client as client:
        cold_resp = await client.post("/internal/tick", json=payload)
        warm_resp = await client.post(
            "/internal/tick",
            json={**payload, "is_warm": True},
        )

    assert cold_resp.status_code == 200
    cold_body = cold_resp.json()
    cold_parsed = InternalTickResponse.model_validate(cold_body)
    assert cold_parsed.cold_start is True
    assert cold_parsed.status == "OK"
    assert cold_parsed.duration_ms >= 120
    assert cold_parsed.span.service_name == "escapement-gear"
    assert cold_parsed.span.attributes.get("container.cold_start") is True
    assert set(cold_body.keys()) == {"duration_ms", "cold_start", "status", "message", "span"}
    assert set(cold_body["span"].keys()) == {
        "span_id",
        "parent_span_id",
        "service_name",
        "operation_name",
        "start_offset_ms",
        "duration_ms",
        "status",
        "attributes",
    }

    assert warm_resp.status_code == 200
    warm_parsed = InternalTickResponse.model_validate(warm_resp.json())
    assert warm_parsed.cold_start is False
    assert warm_parsed.status == "OK"
    assert warm_parsed.duration_ms >= 15
    assert warm_parsed.duration_ms < cold_parsed.duration_ms
    assert warm_parsed.span.attributes.get("container.cold_start") is False

    finished_spans = span_exporter.get_finished_spans()
    tick_spans = [s for s in finished_spans if s.name == "escapement_gear.tick"]
    assert len(tick_spans) == 2
    assert tick_spans[0].attributes is not None
    assert tick_spans[0].attributes.get("container.cold_start") is True
    assert tick_spans[1].attributes is not None
    assert tick_spans[1].attributes.get("container.cold_start") is False


async def test_traceparent_context_propagation(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    parent_span_id = "b7ad6b7169203331"
    traceparent = f"00-{trace_id}-{parent_span_id}-01"

    async with async_client as client:
        resp = await client.post(
            "/internal/tick",
            json={
                "session_id": "sess-2",
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": 75,
                "is_warm": True,
            },
            headers={"traceparent": traceparent},
        )

    assert resp.status_code == 200
    parsed = InternalTickResponse.model_validate(resp.json())
    assert parsed.status == "OK"

    finished_spans = span_exporter.get_finished_spans()
    assert len(finished_spans) == 1
    ctx = finished_spans[0].get_span_context()
    assert ctx is not None
    assert f"{ctx.trace_id:032x}" == trace_id
    assert finished_spans[0].parent is not None
    assert f"{finished_spans[0].parent.span_id:016x}" == parent_span_id


async def test_custom_traceparent_header_overrides_rewritten_traceparent(
    async_client: httpx.AsyncClient,
    span_exporter: InMemorySpanExporter,
) -> None:
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    original_parent = "1111111111111111"
    rewritten_parent = "2222222222222222"

    async with async_client as client:
        resp = await client.post(
            "/internal/tick",
            json={
                "session_id": "sess-2",
                "stage_id": 1,
                "action": "CALIBRATE",
                "target": "escapement-gear",
                "value": 75,
                "is_warm": True,
            },
            headers={
                "traceparent": f"00-{trace_id}-{rewritten_parent}-01",
                "x-clocktower-traceparent": f"00-{trace_id}-{original_parent}-01",
            },
        )

    assert resp.status_code == 200
    finished_spans = span_exporter.get_finished_spans()
    assert len(finished_spans) == 1
    assert finished_spans[0].parent is not None
    assert f"{finished_spans[0].parent.span_id:016x}" == original_parent


async def test_probe_hybrid_cold_start_and_trace_propagation(
    span_exporter: InMemorySpanExporter,
) -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    cfg = Settings(
        env="local",
        cold_start_delay_ms=40,
        warm_baseline_delay_ms=5,
    )
    app = create_app(settings=cfg, tracer_provider=provider)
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
    assert first_body["span"]["operation_name"] == "probe.escapement-gear"
    assert first_body["span"]["attributes"]["container.cold_start"] is True

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 3
    assert spans[0].parent is not None
    assert f"{spans[0].parent.span_id:016x}" == parent_id


async def test_cold_start_tracks_is_warm_per_request_statelessly(
    async_client: httpx.AsyncClient,
) -> None:
    async with async_client as client:
        first_cold = await client.post(
            "/internal/tick",
            json={
                "session_id": "sess-multi",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
                "value": 50,
                "is_warm": False,
            },
        )
        second_cold = await client.post(
            "/internal/tick",
            json={
                "session_id": "sess-multi",
                "stage_id": 1,
                "action": "PROBE",
                "target": "pendulum-cache",
                "value": 50,
                "is_warm": False,
            },
        )
        reset_tick = await client.post(
            "/internal/tick",
            json={
                "session_id": "sess-multi",
                "stage_id": 1,
                "action": "RESET",
                "target": "chime-regulator",
                "value": 50,
                "is_warm": False,
            },
        )

    assert first_cold.status_code == 200
    assert InternalTickResponse.model_validate(first_cold.json()).cold_start is True
    assert second_cold.status_code == 200
    assert InternalTickResponse.model_validate(second_cold.json()).cold_start is True
    assert reset_tick.status_code == 200
    assert InternalTickResponse.model_validate(reset_tick.json()).cold_start is False
