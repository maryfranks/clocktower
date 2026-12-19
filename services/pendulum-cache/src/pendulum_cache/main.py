"""FastAPI application and internal state endpoints for pendulum-cache."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException, Request
from opentelemetry import propagate
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider
from redis.exceptions import RedisError

from pendulum_cache.config import Settings, load_settings
from pendulum_cache.models import CachedSessionState
from pendulum_cache.store import RedisSessionStateStore, SessionStateStore
from pendulum_cache.telemetry import create_tracer_provider, flush_tracer_provider

logger = logging.getLogger(__name__)

CLOCKTOWER_TRACEPARENT_HEADER = "x-clocktower-traceparent"


def _extract_parent_context(request: Request) -> Context:
    custom_traceparent = request.headers.get(CLOCKTOWER_TRACEPARENT_HEADER)
    carrier = {"traceparent": custom_traceparent} if custom_traceparent else dict(request.headers)
    return propagate.extract(carrier)


def create_app(
    settings: Settings | None = None,
    state_store: SessionStateStore | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    """Create and configure the pendulum-cache FastAPI application."""
    cfg = settings or load_settings()
    redis_client: redis_async.Redis | None = None
    if state_store is None:
        redis_client = redis_async.from_url(  # type: ignore[no-untyped-call]
            cfg.redis_url,
            decode_responses=False,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        store: SessionStateStore = RedisSessionStateStore(
            client=redis_client,
            ttl_seconds=cfg.session_ttl_seconds,
        )
    else:
        store = state_store

    provider = tracer_provider or create_tracer_provider(cfg)
    tracer = provider.get_tracer("pendulum-cache")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if redis_client is not None:
                await redis_client.aclose()

    app = FastAPI(
        title="The Clock Tower — pendulum-cache",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.state_store = store
    app.state.tracer_provider = provider

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/internal/state/{session_id}", response_model=CachedSessionState)
    async def get_state(session_id: str, request: Request) -> CachedSessionState:
        parent_ctx = _extract_parent_context(request)
        try:
            with tracer.start_as_current_span(
                "pendulum_cache.get_state",
                context=parent_ctx,
            ) as otel_span:
                otel_span.set_attribute("session.id", session_id)
                try:
                    state = await store.get_state(session_id)
                except (RedisError, OSError) as exc:
                    logger.warning(
                        "Failed to read session %s from Redis",
                        session_id,
                        exc_info=True,
                    )
                    raise HTTPException(
                        status_code=503,
                        detail="Session store unavailable",
                    ) from exc
                otel_span.set_attribute("cache.hit", state is not None)
                if state is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Session '{session_id}' not found",
                    )
                return state
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    @app.post("/internal/state/{session_id}", response_model=CachedSessionState)
    async def set_state(
        session_id: str,
        body: CachedSessionState,
        request: Request,
    ) -> CachedSessionState:
        parent_ctx = _extract_parent_context(request)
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
                try:
                    return await store.set_state(session_id, body)
                except (RedisError, OSError) as exc:
                    logger.warning(
                        "Failed to write session %s to Redis",
                        session_id,
                        exc_info=True,
                    )
                    raise HTTPException(
                        status_code=503,
                        detail="Session store unavailable",
                    ) from exc
        finally:
            await asyncio.to_thread(flush_tracer_provider, provider)

    return app


app = create_app()
