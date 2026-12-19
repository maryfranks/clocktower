"""Downstream client protocols, HTTP clients, and Stage 1 mocks."""

from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import quote
from uuid import uuid4

import httpx
from opentelemetry import propagate

from switchboard_room.auth import AuthHeaderProvider
from switchboard_room.models import (
    CachedSessionState,
    InternalProbeRequest,
    InternalProbeResponse,
    InternalTickRequest,
    InternalTickResponse,
    Span,
    SpanStatus,
    TracesResponse,
    TraceWaterfall,
)

CLOCKTOWER_TRACEPARENT_HEADER = "x-clocktower-traceparent"


class PendulumCacheClient(Protocol):
    """Client boundary for pendulum-cache (/internal/state/{session_id}, /internal/probe)."""

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Fetch cached session state, returning None if not found."""
        ...

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Persist updated session state."""
        ...

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Probe pendulum-cache directly with hybrid cold-start timing."""
        ...


class EscapementGearClient(Protocol):
    """Client boundary for escapement-gear (/internal/tick, /internal/probe)."""

    async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
        """Simulate mechanical escapement timing and return span diagnostics."""
        ...

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Probe escapement-gear directly with hybrid cold-start timing."""
        ...


class ChimeRegulatorClient(Protocol):
    """Client boundary for chime-regulator (/internal/traces/{session_id}, /internal/probe)."""

    async def record_trace(self, session_id: str, waterfall: TraceWaterfall) -> TracesResponse:
        """Append a trace waterfall snapshot via POST /internal/traces/{session_id}."""
        ...

    async def get_traces(self, session_id: str) -> TracesResponse:
        """Fetch up to the 5 most recent trace waterfalls from GET /internal/traces/{id}."""
        ...

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Probe chime-regulator directly with hybrid cold-start timing."""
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


class _BaseHttpClient:
    """Shared base for downstream HTTP clients with OIDC auth and W3C traceparent."""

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

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = await self._auth_provider.aget_headers(self._base_url)
        propagate.inject(headers)
        if "traceparent" in headers:
            headers[CLOCKTOWER_TRACEPARENT_HEADER] = headers["traceparent"]
        async with _AsyncClientContext(self._http_client, self._timeout) as client:
            return await client.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                headers=headers,
                timeout=self._timeout,
            )


class HttpPendulumCacheClient(_BaseHttpClient):
    """HTTP downstream client for pendulum-cache with OIDC and W3C traceparent."""

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        """Invoke GET /internal/state/{session_id} on pendulum-cache."""
        encoded_id = quote(session_id, safe="")
        response = await self._request("GET", f"/internal/state/{encoded_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return CachedSessionState.model_validate(response.json())

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        """Invoke POST /internal/state/{session_id} on pendulum-cache."""
        encoded_id = quote(session_id, safe="")
        response = await self._request(
            "POST",
            f"/internal/state/{encoded_id}",
            json=state.model_dump(mode="json"),
        )
        response.raise_for_status()
        return CachedSessionState.model_validate(response.json())

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Invoke POST /internal/probe on pendulum-cache."""
        response = await self._request(
            "POST",
            "/internal/probe",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return InternalProbeResponse.model_validate(response.json())


class MockPendulumCacheClient:
    """In-memory mock of pendulum-cache (/internal/state/{session_id}, /internal/probe)."""

    def __init__(self) -> None:
        self._states: dict[str, CachedSessionState] = {}
        self._boot_warmed = False

    async def get_state(self, session_id: str) -> CachedSessionState | None:
        state = self._states.get(session_id)
        return state.model_copy(deep=True) if state is not None else None

    async def set_state(self, session_id: str, state: CachedSessionState) -> CachedSessionState:
        stored = state.model_copy(deep=True)
        self._states[session_id] = stored
        return stored.model_copy(deep=True)

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        is_process_cold = not self._boot_warmed
        self._boot_warmed = True
        cold_start = is_process_cold or not request.is_warm
        duration_ms = 780 if cold_start else 35
        state_label = "cold-start" if cold_start else "warm"
        return InternalProbeResponse(
            duration_ms=duration_ms,
            cold_start=cold_start,
            status="OK",
            message=f"PROBE pendulum-cache: {state_label} response recorded.",
            span=Span(
                span_id=uuid4().hex[:16],
                parent_span_id=None,
                service_name="pendulum-cache",
                operation_name="probe.pendulum-cache",
                start_offset_ms=0,
                duration_ms=duration_ms,
                status="OK",
                attributes={"container.cold_start": cold_start, "target.warm": True},
            ),
        )


class HttpEscapementGearClient(_BaseHttpClient):
    """HTTP downstream client for escapement-gear with OIDC and W3C traceparent."""

    async def tick(self, request: InternalTickRequest) -> InternalTickResponse:
        """Invoke POST /internal/tick on escapement-gear with OIDC auth and timeout."""
        response = await self._request(
            "POST",
            "/internal/tick",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return InternalTickResponse.model_validate(response.json())

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Invoke POST /internal/probe on escapement-gear."""
        response = await self._request(
            "POST",
            "/internal/probe",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return InternalProbeResponse.model_validate(response.json())


class MockEscapementGearClient:
    """In-memory mock of escapement-gear (/internal/tick, /internal/probe) for Stage 1."""

    def __init__(self) -> None:
        self._boot_warmed = False

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        is_process_cold = not self._boot_warmed
        self._boot_warmed = True
        cold_start = is_process_cold or not request.is_warm
        duration_ms = 780 if cold_start else 35
        state_label = "cold-start" if cold_start else "warm"
        return InternalProbeResponse(
            duration_ms=duration_ms,
            cold_start=cold_start,
            status="OK",
            message=f"PROBE escapement-gear: {state_label} response recorded.",
            span=Span(
                span_id=uuid4().hex[:16],
                parent_span_id=None,
                service_name="escapement-gear",
                operation_name="probe.escapement-gear",
                start_offset_ms=0,
                duration_ms=duration_ms,
                status="OK",
                attributes={"container.cold_start": cold_start, "target.warm": True},
            ),
        )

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


class HttpChimeRegulatorClient(_BaseHttpClient):
    """HTTP downstream client for chime-regulator with OIDC and W3C traceparent."""

    async def record_trace(self, session_id: str, waterfall: TraceWaterfall) -> TracesResponse:
        """Invoke POST /internal/traces/{session_id} on chime-regulator."""
        encoded_id = quote(session_id, safe="")
        response = await self._request(
            "POST",
            f"/internal/traces/{encoded_id}",
            json=waterfall.model_dump(mode="json"),
        )
        response.raise_for_status()
        return TracesResponse.model_validate(response.json())

    async def get_traces(self, session_id: str) -> TracesResponse:
        """Invoke GET /internal/traces/{session_id} on chime-regulator."""
        encoded_id = quote(session_id, safe="")
        response = await self._request("GET", f"/internal/traces/{encoded_id}")
        response.raise_for_status()
        return TracesResponse.model_validate(response.json())

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        """Invoke POST /internal/probe on chime-regulator."""
        response = await self._request(
            "POST",
            "/internal/probe",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return InternalProbeResponse.model_validate(response.json())


class MockChimeRegulatorClient:
    """In-memory ring buffer mock of chime-regulator (/internal/traces/{id}, /internal/probe)."""

    def __init__(self, max_traces: int = 5) -> None:
        self._max_traces = max_traces
        self._traces: dict[str, list[TraceWaterfall]] = {}
        self._boot_warmed = False

    async def probe(self, request: InternalProbeRequest) -> InternalProbeResponse:
        is_process_cold = not self._boot_warmed
        self._boot_warmed = True
        cold_start = is_process_cold or not request.is_warm
        duration_ms = 780 if cold_start else 35
        state_label = "cold-start" if cold_start else "warm"
        return InternalProbeResponse(
            duration_ms=duration_ms,
            cold_start=cold_start,
            status="OK",
            message=f"PROBE chime-regulator: {state_label} response recorded.",
            span=Span(
                span_id=uuid4().hex[:16],
                parent_span_id=None,
                service_name="chime-regulator",
                operation_name="probe.chime-regulator",
                start_offset_ms=0,
                duration_ms=duration_ms,
                status="OK",
                attributes={"container.cold_start": cold_start, "target.warm": True},
            ),
        )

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
