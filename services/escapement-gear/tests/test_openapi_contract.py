"""Offline OpenAPI contract tests for escapement-gear against root openapi.yaml."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from escapement_gear.config import Settings
from escapement_gear.main import create_app

from .openapi_validator import OpenAPIValidationError, load_openapi_spec, validate_schema


@pytest.fixture(scope="module")
def openapi_spec() -> dict[str, Any]:
    return load_openapi_spec()


@pytest.fixture
def async_client() -> httpx.AsyncClient:
    app = create_app(
        settings=Settings(env="local", cold_start_delay_ms=0, warm_baseline_delay_ms=0),
        tracer_provider=TracerProvider(),
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def test_openapi_spec_declares_escapement_gear_endpoints(openapi_spec: dict[str, Any]) -> None:
    paths = openapi_spec["paths"]
    assert "post" in paths["/internal/tick"]
    assert "post" in paths["/internal/probe"]


async def test_tick_matches_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    req_payload = {
        "session_id": "sess-contract",
        "stage_id": 1,
        "action": "PROBE",
        "target": "escapement-gear",
        "value": 50,
        "is_warm": False,
    }
    validate_schema("InternalTickRequest", req_payload, spec=openapi_spec)

    async with async_client as client:
        resp = await client.post("/internal/tick", json=req_payload)

    assert resp.status_code == 200
    validate_schema("InternalTickResponse", resp.json(), spec=openapi_spec)


async def test_probe_matches_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    req_payload = {"session_id": "sess-contract", "stage_id": 1, "is_warm": True}
    validate_schema("InternalProbeRequest", req_payload, spec=openapi_spec)

    async with async_client as client:
        resp = await client.post("/internal/probe", json=req_payload)

    assert resp.status_code == 200
    validate_schema("InternalProbeResponse", resp.json(), spec=openapi_spec)


@pytest.mark.parametrize(
    ("schema_name", "bad_payload", "expected_fragment"),
    [
        (
            "InternalTickRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
                "is_warm": False,
                "extra_field": 123,
            },
            "unexpected property",
        ),
        (
            "InternalTickRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "escapement-gear",
                "value": 50,
            },
            "missing required property 'is_warm'",
        ),
        (
            "InternalTickRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "WIND",
                "target": "escapement-gear",
                "value": 50,
                "is_warm": False,
            },
            "not in enum",
        ),
        (
            "InternalTickResponse",
            {
                "duration_ms": 15,
                "cold_start": False,
                "status": "BAD",
                "message": "bad status",
                "span": {
                    "span_id": "sp1",
                    "parent_span_id": None,
                    "service_name": "escapement-gear",
                    "operation_name": "tick.escapement-gear",
                    "start_offset_ms": 0,
                    "duration_ms": 15,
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
