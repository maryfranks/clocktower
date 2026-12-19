"""Offline OpenAPI contract tests for switchboard-room against root openapi.yaml."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from switchboard_room.config import Settings
from switchboard_room.main import create_app

from .openapi_validator import OpenAPIValidationError, load_openapi_spec, validate_schema


@pytest.fixture(scope="module")
def openapi_spec() -> dict[str, Any]:
    return load_openapi_spec()


@pytest.fixture
def async_client() -> httpx.AsyncClient:
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        ),
        tracer_provider=TracerProvider(),
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def test_openapi_spec_declares_switchboard_room_endpoints(openapi_spec: dict[str, Any]) -> None:
    paths = openapi_spec["paths"]
    assert "post" in paths["/api/session"]
    assert "post" in paths["/api/action"]
    assert "get" in paths["/api/traces/{session_id}"]


async def test_session_action_and_traces_match_openapi_schema(
    async_client: httpx.AsyncClient,
    openapi_spec: dict[str, Any],
) -> None:
    session_req = {"session_id": None, "advance_stage": False}
    validate_schema("SessionRequest", session_req, spec=openapi_spec)

    async with async_client as client:
        session_resp = await client.post("/api/session", json=session_req)
        assert session_resp.status_code == 200
        session_body = session_resp.json()
        validate_schema("SessionResponse", session_body, spec=openapi_spec)

        session_id = session_body["session_id"]

        for action, target, value in [
            ("PROBE", "chime-regulator", 50),
            ("PROBE", "escapement-gear", 50),
            ("PROBE", "pendulum-cache", 50),
            ("CALIBRATE", "escapement-gear", 75),
            ("ENGAGE", "chime-regulator", 75),
            ("RESET", "chime-regulator", 50),
        ]:
            action_req = {
                "session_id": session_id,
                "stage_id": 1,
                "action": action,
                "target": target,
                "value": value,
            }
            validate_schema("ActionRequest", action_req, spec=openapi_spec)
            action_resp = await client.post("/api/action", json=action_req)
            assert action_resp.status_code == 200
            validate_schema("ActionResponse", action_resp.json(), spec=openapi_spec)

        traces_resp = await client.get(f"/api/traces/{session_id}")
        assert traces_resp.status_code == 200
        validate_schema("TracesResponse", traces_resp.json(), spec=openapi_spec)


@pytest.mark.parametrize(
    ("schema_name", "bad_payload", "expected_fragment"),
    [
        (
            "ActionRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
                "value": 50,
                "unexpected": True,
            },
            "unexpected property",
        ),
        (
            "ActionRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
            },
            "missing required property 'value'",
        ),
        (
            "ActionRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "REBOOT",
                "target": "chime-regulator",
                "value": 50,
            },
            "not in enum",
        ),
        (
            "ActionRequest",
            {
                "session_id": "s1",
                "stage_id": 1,
                "action": "PROBE",
                "target": "chime-regulator",
                "value": 42,
            },
            "multipleOf 5",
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
