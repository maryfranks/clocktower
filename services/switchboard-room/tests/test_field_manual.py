"""Unit tests for Stage 1 Field Manual content, Chamber View logs, and OpenAPI parity."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

import httpx

from switchboard_room.config import Settings
from switchboard_room.field_manual import (
    CHAMBER_TRACE_INDEXER_DEGRADED_LOG,
    HOW_TO_PLAY,
    STAGE_1_LOGS,
    STAGE_1_MANUAL,
    format_calibrate_log,
    format_engage_failed_log,
    format_engage_uncalibrated_log,
    format_probe_log,
    format_session_resumed_log,
    format_stage_advanced_log,
)
from switchboard_room.main import create_app
from switchboard_room.models import FieldManualContent, StageState
from switchboard_room.stage1 import STAGE_1_TARGETS

OPENAPI_PATH = Path(__file__).resolve().parents[3] / "openapi.yaml"


def _contains_emoji(text: str) -> bool:
    """Return True if text contains any emoji or pictograph codepoints."""
    for ch in text:
        cp = ord(ch)
        if (
            0x1F300 <= cp <= 0x1FAFF
            or 0x2600 <= cp <= 0x27BF
            or 0xFE00 <= cp <= 0xFE0F
            or cp == 0x200D
            or unicodedata.category(ch) == "So"
        ):
            return True
    return False


def _extract_openapi_schema_block(schema_name: str) -> str:
    """Extract the indented YAML block for a named schema from openapi.yaml."""
    lines = OPENAPI_PATH.read_text(encoding="utf-8").splitlines()
    start_marker = f"    {schema_name}:"
    start_idx = lines.index(start_marker)
    block_lines: list[str] = []
    for line in lines[start_idx + 1 :]:
        if re.match(r"^    [A-Za-z0-9_]+:$", line):
            break
        block_lines.append(line)
    return "\n".join(block_lines)


def _extract_required_fields(schema_block: str) -> set[str]:
    """Parse required field names from an OpenAPI schema block."""
    lines = schema_block.splitlines()
    for idx, line in enumerate(lines):
        if line.strip().startswith("required:"):
            inline = line.split("required:", 1)[1].strip()
            if inline.startswith("[") and inline.endswith("]"):
                return {item.strip() for item in inline[1:-1].split(",") if item.strip()}
            required: set[str] = set()
            for item_line in lines[idx + 1 :]:
                stripped = item_line.strip()
                if stripped.startswith("- "):
                    required.add(stripped[2:].strip())
                elif stripped:
                    break
            return required
    raise AssertionError("No required fields found in schema block")


def _extract_property_names(schema_block: str) -> set[str]:
    """Parse top-level property names from an OpenAPI schema block."""
    lines = schema_block.splitlines()
    props: set[str] = set()
    in_properties = False
    for line in lines:
        if line == "      properties:":
            in_properties = True
            continue
        if in_properties:
            if line and not line.startswith("        "):
                break
            match = re.match(r"^        ([A-Za-z0-9_]+):$", line)
            if match:
                props.add(match.group(1))
    return props


def _extract_subsystem_targets(openapi_text: str) -> set[str]:
    """Parse SubsystemTarget enum values from openapi.yaml."""
    block = _extract_openapi_schema_block("SubsystemTarget")
    return {
        line.strip()[2:].strip() for line in block.splitlines() if line.strip().startswith("- ")
    }


def _assert_stage_state_matches_openapi(state_payload: dict[str, Any]) -> None:
    """Validate serialized StageState and FieldManualContent against openapi.yaml."""
    openapi_text = OPENAPI_PATH.read_text(encoding="utf-8")
    stage_block = _extract_openapi_schema_block("StageState")
    manual_block = _extract_openapi_schema_block("FieldManualContent")
    parallel_block = _extract_openapi_schema_block("RealWorldParallel")
    allowed_targets = _extract_subsystem_targets(openapi_text)

    assert set(state_payload.keys()) == _extract_property_names(stage_block)
    assert _extract_required_fields(stage_block).issubset(state_payload.keys())

    manual_payload = state_payload["manual"]
    assert isinstance(manual_payload, dict)
    assert set(manual_payload.keys()) == _extract_property_names(manual_block)
    assert _extract_required_fields(manual_block).issubset(manual_payload.keys())

    parallel_payload = manual_payload["real_world_parallel"]
    assert isinstance(parallel_payload, dict)
    assert set(parallel_payload.keys()) == _extract_property_names(parallel_block)
    assert _extract_required_fields(parallel_block).issubset(parallel_payload.keys())

    assert isinstance(state_payload["stage_id"], int)
    assert 1 <= state_payload["stage_id"] <= 5
    assert isinstance(state_payload["stage_completed"], bool)
    assert isinstance(state_payload["targets"], list)
    assert all(target in allowed_targets for target in state_payload["targets"])
    assert state_payload["selected_target"] in allowed_targets
    assert isinstance(state_payload["slider_value"], int)
    assert 0 <= state_payload["slider_value"] <= 100
    assert state_payload["slider_value"] % 5 == 0
    assert isinstance(state_payload["chamber_logs"], list)
    assert all(isinstance(line, str) for line in state_payload["chamber_logs"])

    StageState.model_validate(state_payload)
    FieldManualContent.model_validate(manual_payload)


def test_stage1_manual_fields_are_non_empty() -> None:
    assert STAGE_1_MANUAL.stage_title.strip()
    assert STAGE_1_MANUAL.stage_subtitle.strip()
    assert STAGE_1_MANUAL.premise.strip()
    assert STAGE_1_MANUAL.objective.strip()
    assert STAGE_1_MANUAL.how_to_play == HOW_TO_PLAY
    assert len(HOW_TO_PLAY) >= 3
    assert all(step.strip() for step in HOW_TO_PLAY)
    assert len(STAGE_1_MANUAL.stage_hints) >= 2
    assert all(hint.strip() for hint in STAGE_1_MANUAL.stage_hints)

    parallel = STAGE_1_MANUAL.real_world_parallel
    assert parallel.title.strip()
    assert parallel.summary.strip()
    assert parallel.completion_takeaway.strip()


def test_how_to_play_is_stage_agnostic() -> None:
    joined = " ".join(HOW_TO_PLAY).lower()
    assert "stage 1" not in joined
    for target in STAGE_1_TARGETS:
        assert target not in joined


def test_manual_and_chamber_logs_adhere_to_design_guardrails() -> None:
    all_texts: list[str] = [
        STAGE_1_MANUAL.stage_title,
        STAGE_1_MANUAL.stage_subtitle,
        STAGE_1_MANUAL.premise,
        STAGE_1_MANUAL.objective,
        *STAGE_1_MANUAL.how_to_play,
        *STAGE_1_MANUAL.stage_hints,
        STAGE_1_MANUAL.real_world_parallel.title,
        STAGE_1_MANUAL.real_world_parallel.summary,
        STAGE_1_MANUAL.real_world_parallel.completion_takeaway,
        *STAGE_1_LOGS.session_init,
        CHAMBER_TRACE_INDEXER_DEGRADED_LOG,
        STAGE_1_LOGS.reset,
        STAGE_1_LOGS.engage_success,
        format_session_resumed_log(
            stage_id=1, warm_count=1, total_targets=3, stage_completed=False
        ),
        format_session_resumed_log(stage_id=1, warm_count=3, total_targets=3, stage_completed=True),
        format_stage_advanced_log(stage_id=2),
        format_probe_log(
            target="chime-regulator",
            cold_start=True,
            duration_ms=780,
            warm_count=1,
            total_targets=3,
        ),
        format_probe_log(
            target="chime-regulator",
            cold_start=False,
            duration_ms=35,
            warm_count=3,
            total_targets=3,
        ),
        format_calibrate_log(target="escapement-gear", value=50),
        format_engage_failed_log(cold_targets=list(STAGE_1_TARGETS)),
        format_engage_uncalibrated_log(),
    ]

    for text in all_texts:
        assert text.strip(), "Copy text must not be blank"
        assert "!" not in text, f"Exclamation mark found in copy: {text!r}"
        assert not _contains_emoji(text), f"Emoji character found in copy: {text!r}"


def test_stage1_manual_and_logs_reference_trace_calibration_flow() -> None:
    hints = " ".join(STAGE_1_MANUAL.stage_hints).lower()
    assert "escapement.beat_offset" in hints
    assert "trace view" in hints
    assert "calibrate" in hints
    assert "escapement-gear" in hints

    init_text = " ".join(STAGE_1_LOGS.session_init).lower()
    assert "trace view" in init_text
    assert "calibrate" in init_text
    assert "escapement.beat_offset" not in init_text
    assert "escapement.beat_offset" not in STAGE_1_LOGS.reset.lower()
    assert "escapement.beat_offset" not in format_engage_uncalibrated_log().lower()


async def test_session_and_action_stage_state_validate_against_openapi() -> None:
    app = create_app(
        settings=Settings(
            env="local",
            chime_regulator_mode="mock",
            escapement_gear_mode="mock",
            pendulum_cache_mode="mock",
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sess_resp = await client.post("/api/session", json={})
        assert sess_resp.status_code == 200
        sess_json = sess_resp.json()
        _assert_stage_state_matches_openapi(sess_json["state"])
        assert sess_json["state"]["chamber_logs"] == list(STAGE_1_LOGS.session_init)

        session_id = sess_json["session_id"]
        for action in ("PROBE", "CALIBRATE", "ENGAGE", "RESET"):
            action_resp = await client.post(
                "/api/action",
                json={
                    "session_id": session_id,
                    "stage_id": 1,
                    "action": action,
                    "target": "chime-regulator",
                    "value": 50,
                },
            )
            assert action_resp.status_code == 200
            action_state = action_resp.json()["state"]
            _assert_stage_state_matches_openapi(action_state)
            assert len(action_state["chamber_logs"]) >= 1
            for line in action_state["chamber_logs"]:
                assert "!" not in line
                assert not _contains_emoji(line)
