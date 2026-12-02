"""Regression tests for chime-regulator Redis timeout and lifespan cleanup."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from chime_regulator.config import Settings
from chime_regulator.main import create_app


async def test_redis_client_configured_with_timeouts_and_closed_on_shutdown() -> None:
    fake_redis = MagicMock()
    fake_redis.aclose = AsyncMock()

    with patch("chime_regulator.main.redis_async.from_url", return_value=fake_redis) as from_url:
        app = create_app(settings=Settings(redis_url="redis://localhost:6379/0"))

    from_url.assert_called_once_with(
        "redis://localhost:6379/0",
        decode_responses=False,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
    )
    async with app.router.lifespan_context(app):
        fake_redis.aclose.assert_not_awaited()

    fake_redis.aclose.assert_awaited_once()
