"""Downstream client protocols, HTTP clients, and Stage 1 mocks."""

from __future__ import annotations

from typing import Protocol
from uuid import uuid4

import httpx
from opentelemetry import propagate

from switchboard_room.auth import AuthHeaderProvider
from switchboard_room.models import (
    CachedSessionState,
    InternalTickRequest,
    InternalTickResponse,
    Span,
    SpanStatus,
    TracesResponse,
    TraceWaterfall,
)


class PendulumCacheClient(Protocol):
    """Client boundary for pendulum-cache (/internal/state/{session_id})."""

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Fetch cached session state, returning None if not found."""
        ...

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Persist updated session state."""
        ...


class EscapementGearClient(Protocol):
    """Client boundary for escapement-gear (/internal/tick)."""

    async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
        """Simulate mechanical escapement timing and return span diagnostics."""
        ...


class ChimeRegulatorClient(Protocol):
    """Client boundary for chime-regulator (/internal/traces/{session_id})."""

    async def record_trace(self, session_id: str, waterfall: TraceWaterfall) -> TracesResponse:
        """Append a trace waterfall snapshot via POST /internal/traces/{session_id}."""
        ...

    async def get_traces(self, session_id: str) -> TracesResponse:
        """Fetch up to the 5 most recent trace waterfalls from GET /internal/traces/{id}."""
        ...


class _AsyncClientContext:
    """Reuses an injected httpx.AsyncClient or manages a per-call client."""

    def __init__(self, client: httpx.AsyncClient | None, timeout: float) -> None:
        self._injected = client
        self._timeout = timeout
        self._owned: httpx.AsyncClient | None = None

    async def __aenter__(self) -> httpx.AsyncClient:
        if self._injected is not None:
            return self._injected
        self._owned = httpx.AsyncClient(timeout=self._timeout)
        return self._owned

    async def __aexit__(self, *args: object) -> None:
        if self._owned is not None:
            await self._owned.aclose()


class HttpPendulumCacheClient:
    """HTTP downstream client for pendulum-cache with OIDC and W3C traceparent."""

    def __init__(
        self,
        base_url: str,
        auth_provider: AuthHeaderProvider,
        timeout_seconds: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._auth_provider = auth_provider
        self._timeout = timeout_seconds
        self._http_client = http_client

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Invoke GET /internal/state/{session_id} on pendulum-cache."""
        headers = self._auth_provider.get_headers(self._base_url)
        propagate.inject(headers)
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            response = await client.get(
                f"{self._base_url}/internal/state/{session_id}",
                headers=headers,
                timeout=self._timeout,
            )
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return CachedSessionState.model_validate(response.json())

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Invoke POST /internal/state/{session_id} on pendulum-cache."""
        headers = self._auth_provider.get_headers(self._base_url)
        propagate.inject(headers)
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/internal/state/{session_id}",
                json=state.model_dump(mode="json"),
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            return CachedSessionState.model_validate(response.json())


class MockPendulumCacheClient:
    """In-memory mock of pendulum-cache (/internal/state/{session_id})."""

    def __init__(self) -> None:
        self._states: dict[str, CachedSessionState] = {}

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        state = self._states.get(session_id)
        return state.model_copy(deep=True) if state is not None else None

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        stored = state.model_copy(deep=True)
        self._states[session_id] = stored
        return stored.model_copy(deep=True)


class HttpEscapementGearClient:
    """HTTP downstream client for escapement-gear with OIDC and W3C traceparent."""

    def __init__(
        self,
        base_url: str,
        auth_provider: AuthHeaderProvider,
        timeout_seconds: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._auth_provider = auth_provider
        self._timeout = timeout_seconds
        self._http_client = http_client

    async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
        """Invoke POST /internal/tick on escapement-gear with OIDC auth and timeout."""
        headers = self._auth_provider.get_headers(self._base_url)
        propagate.inject(headers)
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/internal/tick",
                json=request.model_dump(mode="json"),
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            return InternalTickResponse.model_validate(response.json())


class MockEscapementGearClient:
    """In-memory mock of escapement-gear (/internal/tick) for Stage 1."""

    async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
        """Return deterministic Stage 1 timing, cold-start flag, and child span."""
        cold_start = request.action == "PROBE" and not request.is_warm
        status: SpanStatus = "OK"

        if request.action == "PROBE":
            duration_ms = 780 if cold_start else 35
            state_label = "cold-start" if cold_start else "warm"
            message = f"PROBE {request.target}: {state_label} response recorded."
        elif request.action == "CALIBRATE":
            duration_ms = 40
            message = f"CALIBRATE {request.target}: trim set to {request.value}."
        elif request.action == "RESET":
            duration_ms = 20
            message = "RESET: All subsystems returned to dormant state."
        else:  # ENGAGE
            duration_ms = 55 if request.is_warm else 120
            message = f"ENGAGE tick on {request.target} completed."

        span = Span(
            span_id=uuid4().hex[:16],
            parent_span_id=None,
            service_name="escapement-gear",
            operation_name=f"{request.action.lower()}.{request.target}",
            start_offset_ms=15,
            duration_ms=duration_ms,
            status=status,
            attributes={
                "container.cold_start": cold_start,
                "target.warm": request.is_warm or request.action == "PROBE",
                "action.value": request.value,
            },
        )

        return InternalTickResponse(
            duration_ms=duration_ms,
            cold_start=cold_start,
            status=status,
            message=message,
            span=span,
        )


class HttpChimeRegulatorClient:
    """HTTP downstream client for chime-regulator with OIDC and W3C traceparent."""

    def __init__(
        self,
        base_url: str,
        auth_provider: AuthHeaderProvider,
        timeout_seconds: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._auth_provider = auth_provider
        self._timeout = timeout_seconds
        self._http_client = http_client

    async def record_trace(self, session_id: str, waterfall: TraceWaterfall) -> TracesResponse:
        """Invoke POST /internal/traces/{session_id} on chime-regulator."""
        headers = self._auth_provider.get_headers(self._base_url)
        propagate.inject(headers)
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/internal/traces/{session_id}",
                json=waterfall.model_dump(mode="json"),
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            return TracesResponse.model_validate(response.json())

    async def get_traces(self, session_id: str) -> TracesResponse:
        """Invoke GET /internal/traces/{session_id} on chime-regulator."""
        headers = self._auth_provider.get_headers(self._base_url)
        propagate.inject(headers)
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            response = await client.get(
                f"{self._base_url}/internal/traces/{session_id}",
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            return TracesResponse.model_validate(response.json())


class MockChimeRegulatorClient:
    """In-memory ring buffer mock of chime-regulator (/internal/traces/{session_id})."""

    def __init__(self, max_traces: int = 5) -> None:
        self._max_traces = max_traces
        self._traces: dict[str, list[TraceWaterfall]] = {}

    async def record_trace(self, session_id: str, waterfall: TraceWaterfall) -> TracesResponse:
        existing = self._traces.get(session_id, [])
        updated = [waterfall, *existing][: self._max_traces]
        self._traces[session_id] = updated
        return TracesResponse(session_id=session_id, traces=updated)

    async def get_traces(self, session_id: str) -> TracesResponse:
        return TracesResponse(
            session_id=session_id,
            traces=list(self._traces.get(session_id, []))[: self._max_traces],
        )
