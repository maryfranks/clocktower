"""Redis-backed session state store with bounded TTLs."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Protocol, cast

import redis.asyncio as redis_async

from pendulum_cache.models import CachedSessionState


class SessionStateStore(Protocol):
    """Persistence interface for CachedSessionState."""

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Fetch cached session state, returning None if missing."""
        ...

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Persist session state with a bounded TTL and return it."""
        ...


class RedisSessionStateStore:
    """redis.asyncio session store storing CachedSessionState with bounded TTLs."""

    def __init__(self, client: redis_async.Redis, ttl_seconds: int = 3600) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self._client = client
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _key(session_id: str) -> str:
        return f"clocktower:session:{session_id}"

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Read CachedSessionState from Redis, returning None on cache miss."""
        raw = await cast(
            Awaitable[bytes | str | None],
            self._client.get(self._key(session_id)),
        )
        if raw is None:
            return None
        text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        return CachedSessionState.model_validate_json(text)

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Persist CachedSessionState in Redis with bounded TTL."""
        await cast(
            Awaitable[object],
            self._client.set(
                self._key(session_id),
                state.model_dump_json(),
                ex=self._ttl_seconds,
            ),
        )
        return state
