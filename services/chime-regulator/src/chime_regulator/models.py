"""Pydantic models strictly conforming to openapi.yaml."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ControlAction = Literal["PROBE", "CALIBRATE", "ENGAGE", "RESET"]
SubsystemTarget = Literal[
    "mainspring-drive",
    "chime-regulator",
    "escapement-gear",
    "pendulum-cache",
]
SpanStatus = Literal["OK", "ERROR"]
AttributeValue = bool | int | float | str


class Span(BaseModel):
    """Single structured span inside a trace waterfall."""

    span_id: str
    parent_span_id: str | None
    service_name: str
    operation_name: str
    start_offset_ms: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    status: SpanStatus
    attributes: dict[str, AttributeValue]


class TraceWaterfall(BaseModel):
    """Distributed trace waterfall indexed for a session."""

    trace_id: str
    timestamp: datetime
    action: ControlAction
    target: SubsystemTarget
    total_duration_ms: int = Field(ge=0)
    status: SpanStatus
    spans: list[Span]


class TracesResponse(BaseModel):
    """Response body for POST and GET /internal/traces/{session_id}."""

    session_id: str
    traces: list[TraceWaterfall] = Field(max_length=5)
