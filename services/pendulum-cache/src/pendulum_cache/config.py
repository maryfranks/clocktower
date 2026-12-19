"""Environment configuration for pendulum-cache."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Environment = Literal["local", "prod"]


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration loaded from environment variables."""

    env: Environment = "local"
    redis_url: str = "redis://localhost:6379/0"
    session_ttl_seconds: int = 3600
    otel_service_name: str = "pendulum-cache"
    otel_exporter_otlp_endpoint: str | None = None
    honeycomb_api_key: str | None = None
    cold_start_delay_ms: int = 750
    warm_baseline_delay_ms: int = 35


def load_settings() -> Settings:
    """Load service settings from process environment variables."""
    raw_env = os.getenv("ENV", "local").strip().lower()
    env: Environment = "prod" if raw_env == "prod" else "local"

    ttl = int(os.getenv("SESSION_TTL_SECONDS", "3600"))
    if ttl <= 0:
        raise ValueError("SESSION_TTL_SECONDS must be positive")

    return Settings(
        env=env,
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        session_ttl_seconds=ttl,
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "pendulum-cache"),
        otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
        honeycomb_api_key=os.getenv("HONEYCOMB_API_KEY") or None,
        cold_start_delay_ms=int(os.getenv("COLD_START_DELAY_MS", "750")),
        warm_baseline_delay_ms=int(os.getenv("WARM_BASELINE_DELAY_MS", "35")),
    )
