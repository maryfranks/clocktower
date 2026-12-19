"""Offline OpenAPI contract tests for pendulum-cache against root openapi.yaml."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import fakeredis.aioredis
import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from pendulum_cache.config import Settings
from pendulum_cache.main import create_app
from pendulum_cache.store import RedisSessionStateStore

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
        settings=Settings(
            env="local",
            session_ttl_seconds=600,
            cold_start_delay_ms=0,
            warm_baseline_delay_ms=0,
        ),
        state_store=RedisSessionStateStore(client=fake_redis, ttl_seconds=600),
        tracer_provider=TracerProvider(),
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def test_openapi_spec_declares_pendulum_cache_endpoints(openapi_spec: dict[str, Any]) -> None:
    paths = openapi_spec["paths"]
    assert "get" in paths["/internal/state/{session_id}"]
    assert "post" in paths["/internal/state/{session_id}"]
    assert "post" in paths["/internal/probe"]


async def test_state_post_and_get_match_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    req_payload = {
        "session_id": "sess-contract",
        "stage_id": 1,
        "warm_targets": ["pendulum-cache"],
        "calibrated_targets": [],
        "calibration_values": {"pendulum-cache": 50},
        "stage_completed": False,
    }
    validate_schema("CachedSessionState", req_payload, spec=openapi_spec)

    async with async_client as client:
        post_resp = await client.post("/internal/state/sess-contract", json=req_payload)
        get_resp = await client.get("/internal/state/sess-contract")

    assert post_resp.status_code == 200
    assert get_resp.status_code == 200
    validate_schema("CachedSessionState", post_resp.json(), spec=openapi_spec)
    validate_schema("CachedSessionState", get_resp.json(), spec=openapi_spec)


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
            "CachedSessionState",
            {
                "session_id": "s1",
                "stage_id": 1,
                "warm_targets": [],
                "calibrated_targets": [],
                "stage_completed": False,
                "unexpected_field": True,
            },
            "unexpected property",
        ),
        (
            "CachedSessionState",
            {
                "session_id": "s1",
                "stage_id": 1,
                "warm_targets": [],
                "calibrated_targets": [],
            },
            "missing required property 'stage_completed'",
        ),
        (
            "CachedSessionState",
            {
                "session_id": "s1",
                "stage_id": 1,
                "warm_targets": ["bogus-service"],
                "calibrated_targets": [],
                "stage_completed": False,
            },
            "not in enum",
        ),
        (
            "InternalProbeResponse",
            {
                "duration_ms": 10,
                "cold_start": False,
                "status": "FAILED",
                "message": "bad status",
                "span": {
                    "span_id": "sp1",
                    "parent_span_id": None,
                    "service_name": "pendulum-cache",
                    "operation_name": "probe.pendulum-cache",
                    "start_offset_ms": 0,
                    "duration_ms": 10,
                    "status": "OK",
                    "attributes": {},
                },
            },
            "not in enum",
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
