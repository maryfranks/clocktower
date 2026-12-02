"""Service-to-service OIDC authentication for ENV=local and ENV=prod."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from collections.abc import Callable
from typing import Protocol, cast

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token

from switchboard_room.config import Environment

_DEFAULT_TOKEN_TTL_SECONDS = 50 * 60.0
_EXPIRY_REFRESH_BUFFER_SECONDS = 60.0


class AuthHeaderProvider(Protocol):
    """Provides outbound authentication headers for downstream HTTP calls."""

    def get_headers(self, audience: str) -> dict[str, str]:
        """Return HTTP headers required to call the target audience."""
        ...

    async def aget_headers(self, audience: str) -> dict[str, str]:
        """Asynchronously return HTTP headers required to call the target audience."""
        ...


class OidcAuthHeaderProvider:
    """Attaches Google-signed OIDC ID tokens in ENV=prod and skips them in ENV=local."""

    def __init__(
        self,
        env: Environment,
        token_fetcher: Callable[[str], str] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._env = env
        self._token_fetcher = token_fetcher or _fetch_google_id_token
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str, float]] = {}

    def get_headers(self, audience: str) -> dict[str, str]:
        """Return Authorization bearer header in prod, or empty dict locally."""
        if self._env != "prod":
            return {}
        now = self._clock()
        with self._lock:
            cached = self._cache.get(audience)
            if cached is not None and now < cached[1]:
                return {"Authorization": f"Bearer {cached[0]}"}
        token = self._token_fetcher(audience)
        expires_at = _extract_token_expiry(token, now)
        with self._lock:
            self._cache[audience] = (token, expires_at)
        return {"Authorization": f"Bearer {token}"}

    async def aget_headers(self, audience: str) -> dict[str, str]:
        """Asynchronously return Authorization bearer header without blocking the event loop."""
        if self._env != "prod":
            return {}
        now = self._clock()
        with self._lock:
            cached = self._cache.get(audience)
            if cached is not None and now < cached[1]:
                return {"Authorization": f"Bearer {cached[0]}"}
        return await asyncio.to_thread(self.get_headers, audience)


def _extract_token_expiry(token: str, now: float) -> float:
    """Decode JWT exp claim with a safety buffer, or fall back to 50 minutes."""
    parts = token.split(".")
    if len(parts) == 3:
        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded))
            exp = payload.get("exp")
            if isinstance(exp, int | float):
                return float(exp) - _EXPIRY_REFRESH_BUFFER_SECONDS
        except Exception:
            pass
    return now + _DEFAULT_TOKEN_TTL_SECONDS


def _fetch_google_id_token(audience: str) -> str:
    """Fetch a Google-signed OIDC ID token for the given Cloud Run audience."""
    fetcher = cast(Callable[[GoogleAuthRequest, str], str], id_token.fetch_id_token)
    return fetcher(GoogleAuthRequest(), audience)
