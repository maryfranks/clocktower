"""Pydantic models for escapement-gear strictly matching openapi.yaml."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ControlAction = Literal["PROBE", "CALIBRATE", "ENGAGE", "RESET"]
SubsystemTarget = Literal[
    "switchboard-room",
    "chime-regulator",
    "escapement-gear",
    "pendulum-cache",
]
SpanStatus = Literal["OK", "ERROR"]
SpanAttributeValue = str | int | float | bool


class Span(BaseModel):
    """Structured span matching openapi.yaml#/components/schemas/Span."""

    span_id: str
    parent_span_id: str | None = None
    service_name: str
    operation_name: str
    start_offset_ms: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    status: SpanStatus
    attributes: dict[str, SpanAttributeValue]


class InternalProbeRequest(BaseModel):
    """Internal probe payload matching openapi.yaml#/components/schemas/InternalProbeRequest."""

    session_id: str
    stage_id: int
    is_warm: bool


class InternalProbeResponse(BaseModel):
    """Internal probe response matching openapi.yaml#/components/schemas/InternalProbeResponse."""

    duration_ms: int = Field(ge=0)
    cold_start: bool
    status: SpanStatus
    message: str
    span: Span


class InternalTickRequest(BaseModel):
    """Internal tick payload matching openapi.yaml#/components/schemas/InternalTickRequest."""

    session_id: str
    stage_id: int
    action: ControlAction
    target: SubsystemTarget
    value: int
    is_warm: bool


class InternalTickResponse(BaseModel):
    """Internal tick response matching openapi.yaml#/components/schemas/InternalTickResponse."""

    duration_ms: int = Field(ge=0)
    cold_start: bool
    status: SpanStatus
    message: str
    span: Span
