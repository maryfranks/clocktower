"""Pydantic models for pendulum-cache strictly matching openapi.yaml."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SubsystemTarget = Literal[
    "mainspring-drive",
    "chime-regulator",
    "escapement-gear",
    "pendulum-cache",
]


class CachedSessionState(BaseModel):
    """Session state in Redis matching openapi.yaml#/components/schemas/CachedSessionState."""

    session_id: str
    stage_id: int = Field(ge=1, le=5)
    warm_targets: list[SubsystemTarget]
    calibrated_targets: list[SubsystemTarget]
    calibration_values: dict[str, int] = Field(default_factory=dict)
    stage_completed: bool
