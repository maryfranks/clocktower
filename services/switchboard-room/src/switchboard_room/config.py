"""Environment configuration for switchboard-room."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Environment = Literal["local", "prod"]
DownstreamMode = Literal["mock", "http"]


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration loaded from environment variables."""

    env: Environment = "local"
    chime_regulator_url: str = "http://localhost:8001"
    chime_regulator_mode: DownstreamMode = "http"
    escapement_gear_url: str = "http://localhost:8002"
    escapement_gear_mode: DownstreamMode = "http"
    pendulum_cache_url: str = "http://localhost:8003"
    pendulum_cache_mode: DownstreamMode = "http"
    otel_service_name: str = "switchboard-room"
    otel_exporter_otlp_endpoint: str | None = None
    honeycomb_api_key: str | None = None
    downstream_timeout_seconds: float = 15.0


def _parse_mode(env_var: str) -> DownstreamMode:
    raw_mode = os.getenv(env_var, "http").strip().lower()
    return "mock" if raw_mode == "mock" else "http"


def load_settings() -> Settings:
    """Load service settings from process environment variables."""
    raw_env = os.getenv("ENV", "local").strip().lower()
    env: Environment = "prod" if raw_env == "prod" else "local"
    timeout_raw = os.getenv("DOWNSTREAM_TIMEOUT_SECONDS", "15.0")

    return Settings(
        env=env,
        chime_regulator_url=os.getenv("CHIME_REGULATOR_URL", "http://localhost:8001").rstrip("/"),
        chime_regulator_mode=_parse_mode("CHIME_REGULATOR_MODE"),
        escapement_gear_url=os.getenv("ESCAPEMENT_GEAR_URL", "http://localhost:8002").rstrip("/"),
        escapement_gear_mode=_parse_mode("ESCAPEMENT_GEAR_MODE"),
        pendulum_cache_url=os.getenv("PENDULUM_CACHE_URL", "http://localhost:8003").rstrip("/"),
        pendulum_cache_mode=_parse_mode("PENDULUM_CACHE_MODE"),
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "switchboard-room"),
        otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
        honeycomb_api_key=os.getenv("HONEYCOMB_API_KEY") or None,
        downstream_timeout_seconds=float(timeout_raw),
    )
