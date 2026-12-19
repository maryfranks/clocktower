"""Offline OpenAPI contract tests for chime-regulator against root openapi.yaml."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import fakeredis.aioredis
import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from chime_regulator.config import Settings
from chime_regulator.main import create_app
from chime_regulator.trace_store import RedisTraceStore

from .openapi_validator import OpenAPIValidationError, load_openapi_spec, validate_schema


@pytest.fixture(scope="module")
def openapi_spec() -> dict[str, Any]:
    return load_openapi_spec()


@pytest.fixture
async def fake_redis() -> AsyncGenerator[fakeredis.aioredis.FakeRedis, None]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    yield client
    await client.aclose()


@pytest.fixture
def async_client(fake_redis: fakeredis.aioredis.FakeRedis) -> httpx.AsyncClient:
    app = create_app(
        settings=Settings(env="local", cold_start_delay_ms=0, warm_baseline_delay_ms=0),
        trace_store=RedisTraceStore(client=fake_redis, max_traces=5, ttl_seconds=3600),
        tracer_provider=TracerProvider(),
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def test_openapi_spec_declares_chime_regulator_endpoints(openapi_spec: dict[str, Any]) -> None:
    paths = openapi_spec["paths"]
    assert "post" in paths["/internal/traces/{session_id}"]
    assert "get" in paths["/internal/traces/{session_id}"]
    assert "post" in paths["/internal/probe"]


async def test_traces_post_and_get_match_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    trace_payload = {
        "trace_id": "trace-contract-1",
        "timestamp": datetime.now(UTC).isoformat(),
        "action": "PROBE",
        "target": "chime-regulator",
        "total_duration_ms": 42,
        "status": "OK",
        "spans": [
            {
                "span_id": "span-root",
                "parent_span_id": None,
                "service_name": "switchboard-room",
                "operation_name": "POST /api/action (PROBE)",
                "start_offset_ms": 0,
                "duration_ms": 42,
                "status": "OK",
                "attributes": {"action.type": "PROBE"},
            }
        ],
    }
    validate_schema("TraceWaterfall", trace_payload, spec=openapi_spec)

    async with async_client as client:
        post_resp = await client.post("/internal/traces/sess-contract", json=trace_payload)
        get_resp = await client.get("/internal/traces/sess-contract")

    assert post_resp.status_code == 200
    assert get_resp.status_code == 200
    validate_schema("TracesResponse", post_resp.json(), spec=openapi_spec)
    validate_schema("TracesResponse", get_resp.json(), spec=openapi_spec)


async def test_probe_matches_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    req_payload = {"session_id": "sess-contract", "stage_id": 1, "is_warm": False}
    validate_schema("InternalProbeRequest", req_payload, spec=openapi_spec)

    async with async_client as client:
        resp = await client.post("/internal/probe", json=req_payload)

    assert resp.status_code == 200
    validate_schema("InternalProbeResponse", resp.json(), spec=openapi_spec)


@pytest.mark.parametrize(
    ("schema_name", "bad_payload", "expected_fragment"),
    [
        (
            "TracesResponse",
            {"session_id": "s1", "traces": [], "extra_field": "nope"},
            "unexpected property",
        ),
        (
            "TracesResponse",
            {"session_id": "s1"},
            "missing required property 'traces'",
        ),
        (
            "TraceWaterfall",
            {
                "trace_id": "t1",
                "timestamp": "2026-01-01T00:00:00+00:00",
                "action": "INVALID",
                "target": "chime-regulator",
                "total_duration_ms": 10,
                "status": "OK",
                "spans": [],
            },
            "not in enum",
        ),
        (
            "TraceWaterfall",
            {
                "trace_id": "t1",
                "timestamp": "not-a-timestamp",
                "action": "PROBE",
                "target": "chime-regulator",
                "total_duration_ms": 10,
                "status": "OK",
                "spans": [],
            },
            "invalid date-time",
        ),
    ],
)
def test_validator_rejects_mismatched_missing_and_invalid_enum_fields(
    openapi_spec: dict[str, Any],
    schema_name: str,
    bad_payload: dict[str, Any],
    expected_fragment: str,
) -> None:
    with pytest.raises(OpenAPIValidationError, match=expected_fragment):
        validate_schema(schema_name, bad_payload, spec=openapi_spec)
