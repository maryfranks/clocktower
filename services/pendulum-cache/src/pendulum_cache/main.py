"""FastAPI application and internal state endpoints for pendulum-cache."""

from __future__ import annotations

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException, Request
from opentelemetry import propagate
from opentelemetry.sdk.trace import TracerProvider

from pendulum_cache.config import Settings, load_settings
from pendulum_cache.models import CachedSessionState
from pendulum_cache.store import RedisSessionStateStore, SessionStateStore
from pendulum_cache.telemetry import create_tracer_provider, flush_tracer_provider


def create_app(
    settings: Settings | None = None,
    state_store: SessionStateStore | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    """Create and configure the pendulum-cache FastAPI application."""
    cfg = settings or load_settings()
    if state_store is None:
        redis_client: redis_async.Redis = redis_async.from_url(  # type: ignore[no-untyped-call]
            cfg.redis_url, decode_responses=False
        )
        store: SessionStateStore = RedisSessionStateStore(
            client=redis_client,
            ttl_seconds=cfg.session_ttl_seconds,
        )
    else:
        store = state_store

    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("pendulum-cache")

    app = FastAPI(
        title="The Clock Tower — pendulum-cache",
        version="0.1.0",
    )
    app.state.settings = cfg
    app.state.state_store = store
    app.state.tracer_provider = provider

    @app.get("/health")
    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/internal/state/{session_id}", response_model=CachedSessionState)
    async def get_state(session_id: str, request: Request) -> CachedSessionState:
        parent_ctx = propagate.extract(dict(request.headers))
        try:
            with tracer.start_as_current_span(
                "pendulum_cache.get_state",
                context=parent_ctx,
            ) as otel_span:
                otel_span.set_attribute("session.id", session_id)
                state = await store.get_state(session_id)
                otel_span.set_attribute("cache.hit", state is not None)
                if state is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Session '{session_id}' not found",
                    )
                return state
        finally:
            flush_tracer_provider(provider)

    @app.post("/internal/state/{session_id}", response_model=CachedSessionState)
    async def set_state(
        session_id: str,
        body: CachedSessionState,
        request: Request,
    ) -> CachedSessionState:
        parent_ctx = propagate.extract(dict(request.headers))
        try:
            with tracer.start_as_current_span(
                "pendulum_cache.set_state",
                context=parent_ctx,
            ) as otel_span:
                otel_span.set_attribute("session.id", session_id)
                otel_span.set_attribute("stage.id", body.stage_id)
                otel_span.set_attribute("cache.ttl_seconds", cfg.session_ttl_seconds)
                if body.session_id != session_id:
                    raise HTTPException(
                        status_code=400,
                        detail="Path session_id does not match payload session_id",
                    )
                return await store.set_state(session_id, body)
        finally:
            flush_tracer_provider(provider)

    return app


app = create_app()
