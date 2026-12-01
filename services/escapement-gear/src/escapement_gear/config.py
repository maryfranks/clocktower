"""Environment configuration for escapement-gear."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Environment = Literal["local", "prod"]


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration loaded from environment variables."""

    env: Environment = "local"
    otel_service_name: str = "escapement-gear"
    otel_exporter_otlp_endpoint: str | None = None
    honeycomb_api_key: str | None = None
    cold_start_delay_ms: int = 750
    warm_baseline_delay_ms: int = 35


def load_settings() -> Settings:
    """Load service settings from process environment variables."""
    raw_env = os.getenv("ENV", "local").strip().lower()
    env: Environment = "prod" if raw_env == "prod" else "local"

    return Settings(
        env=env,
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "escapement-gear"),
        otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
        honeycomb_api_key=os.getenv("HONEYCOMB_API_KEY") or None,
        cold_start_delay_ms=int(os.getenv("COLD_START_DELAY_MS", "750")),
        warm_baseline_delay_ms=int(os.getenv("WARM_BASELINE_DELAY_MS", "35")),
    )
