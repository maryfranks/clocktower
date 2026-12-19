"""Unit tests for ENV=local/prod OIDC auth and downstream HTTP clients."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from switchboard_room.auth import OidcAuthHeaderProvider
from switchboard_room.client import (
    HttpChimeRegulatorClient,
    HttpEscapementGearClient,
    HttpPendulumCacheClient,
)
from switchboard_room.models import (
    CachedSessionState,
    InternalTickRequest,
    Span,
    TraceWaterfall,
)


def _sample_waterfall() -> TraceWaterfall:
    return TraceWaterfall(
        trace_id="abc123",
        timestamp=datetime(2026, 11, 21, 18, 0, 0, tzinfo=UTC),
        action="PROBE",
        target="chime-regulator",
        total_duration_ms=50,
        status="OK",
        spans=[
            Span(
                span_id="span1",
                parent_span_id=None,
                service_name="switchboard-room",
                operation_name="POST /api/action (PROBE)",
                start_offset_ms=0,
                duration_ms=50,
                status="OK",
                attributes={"gauge.mains_tension": 45.0, "cold_start": True},
            )
        ],
    )


def test_oidc_auth_skipped_in_local_env() -> None:
    called = False

    def fake_fetcher(audience: str) -> str:
        nonlocal called
        called = True
        return "should-not-be-used"

    provider = OidcAuthHeaderProvider(env="local", token_fetcher=fake_fetcher)
    assert provider.get_headers("https://chime-regulator.run.app") == {}
    assert called is False


def test_oidc_auth_attaches_bearer_token_in_prod_env() -> None:
    received_audience: list[str] = []

    def fake_fetcher(audience: str) -> str:
        received_audience.append(audience)
        return "signed-oidc-token"

    provider = OidcAuthHeaderProvider(env="prod", token_fetcher=fake_fetcher)
    headers = provider.get_headers("https://chime-regulator.run.app")

    assert headers == {"Authorization": "Bearer signed-oidc-token"}
    assert received_audience == ["https://chime-regulator.run.app"]


async def test_http_chime_client_posts_and_gets_traces_with_oidc() -> None:
    captured_auth: list[str | None] = []
    wf = _sample_waterfall()

    def handler(request: httpx.Request) -> httpx.Response:
        captured_auth.append(request.headers.get("authorization"))
        if request.method == "POST" and request.url.path == "/internal/traces/sess-1":
            payload = json.loads(request.content.decode())
            assert payload["trace_id"] == "abc123"
            return httpx.Response(
                200,
                json={"session_id": "sess-1", "traces": [wf.model_dump(mode="json")]},
            )
        if request.method == "GET" and request.url.path == "/internal/traces/sess-1":
            return httpx.Response(
                200,
                json={"session_id": "sess-1", "traces": [wf.model_dump(mode="json")]},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_http:
        client = HttpChimeRegulatorClient(
            base_url="https://chime-regulator.run.app",
            auth_provider=OidcAuthHeaderProvider(env="prod", token_fetcher=lambda _aud: "tok-1"),
            http_client=async_http,
        )
        posted = await client.record_trace("sess-1", wf)
        fetched = await client.get_traces("sess-1")

    assert len(posted.traces) == 1
    assert len(fetched.traces) == 1
    assert captured_auth == ["Bearer tok-1", "Bearer tok-1"]


async def test_http_pendulum_and_escapement_clients() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/state/missing":
            return httpx.Response(404)
        if request.method == "POST" and request.url.path == "/internal/state/sess-2":
            return httpx.Response(200, json=json.loads(request.content.decode()))
        if request.method == "POST" and request.url.path == "/internal/tick":
            return httpx.Response(
                200,
                json={
                    "duration_ms": 35,
                    "cold_start": False,
                    "status": "OK",
                    "message": "warm",
                    "span": {
                        "span_id": "s1",
                        "parent_span_id": None,
                        "service_name": "escapement-gear",
                        "operation_name": "probe.escapement-gear",
                        "start_offset_ms": 0,
                        "duration_ms": 35,
                        "status": "OK",
                        "attributes": {"container.cold_start": False},
                    },
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_http:
        auth = OidcAuthHeaderProvider(env="local")
        cache = HttpPendulumCacheClient(
            "http://pendulum", auth_provider=auth, http_client=async_http
        )
        escapement = HttpEscapementGearClient(
            "http://escapement", auth_provider=auth, http_client=async_http
        )

        assert await cache.get_state("missing") is None
        saved = await cache.set_state(
            "sess-2",
            CachedSessionState(
                session_id="sess-2",
                stage_id=1,
                warm_targets=[],
                calibrated_targets=[],
                calibration_values={},
                stage_completed=False,
            ),
        )
        assert saved.session_id == "sess-2"

        tick = await escapement.tick(
            InternalTickRequest(
                session_id="sess-2",
                stage_id=1,
                action="PROBE",
                target="escapement-gear",
                value=50,
                is_warm=True,
            )
        )
        assert tick.duration_ms == 35
        assert tick.cold_start is False


@pytest.mark.parametrize("status_code", [500, 503])
async def test_http_chime_client_raises_on_upstream_5xx(status_code: int) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_http:
        client = HttpChimeRegulatorClient(
            base_url="http://chime-regulator",
            auth_provider=OidcAuthHeaderProvider(env="local"),
            http_client=async_http,
        )
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_traces("sess-1")


async def test_oidc_auth_caches_per_audience_respects_exp_and_runs_off_loop() -> None:
    import base64
    import threading

    now = 1_700_000_000.0
    calls: list[tuple[str, int]] = []
    loop_thread = threading.get_ident()

    def make_jwt(exp: int, aud: str) -> str:
        header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode()
        payload = (
            base64.urlsafe_b64encode(json.dumps({"exp": exp, "aud": aud}).encode())
            .rstrip(b"=")
            .decode()
        )
        return f"{header}.{payload}.sig"

    def fake_fetcher(audience: str) -> str:
        calls.append((audience, threading.get_ident()))
        return make_jwt(int(now) + 3600, audience)

    provider = OidcAuthHeaderProvider(
        env="prod",
        token_fetcher=fake_fetcher,
        clock=lambda: now,
    )

    h1 = await provider.aget_headers("https://pendulum.run.app")
    h2 = await provider.aget_headers("https://pendulum.run.app")
    h3 = await provider.aget_headers("https://escapement.run.app")

    assert h1 == h2
    assert h1 != h3
    assert len(calls) == 2
    assert all(tid != loop_thread for _, tid in calls)

    # Advance past expiry buffer (3600 - 60 = 3540s) -> should refresh
    now += 3550.0
    await provider.aget_headers("https://pendulum.run.app")
    assert len(calls) == 3


async def test_http_clients_url_encode_session_id() -> None:
    seen_paths: list[str] = []
    wf = _sample_waterfall()

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.raw_path.decode())
        if request.url.raw_path.startswith(b"/internal/state/"):
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={"session_id": "sess/1?a=1#b", "traces": [wf.model_dump(mode="json")]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_http:
        auth = OidcAuthHeaderProvider(env="local")
        cache = HttpPendulumCacheClient("http://pendulum", auth, http_client=async_http)
        chime = HttpChimeRegulatorClient("http://chime", auth, http_client=async_http)

        await cache.get_state("sess/1?a=1#b")
        await chime.get_traces("sess/1?a=1#b")
        await chime.record_trace("sess/1?a=1#b", wf)

    assert seen_paths == [
        "/internal/state/sess%2F1%3Fa%3D1%23b",
        "/internal/traces/sess%2F1%3Fa%3D1%23b",
        "/internal/traces/sess%2F1%3Fa%3D1%23b",
    ]


async def test_http_client_mirrors_traceparent_to_custom_header() -> None:
    from opentelemetry.sdk.trace import TracerProvider

    captured_headers: list[tuple[str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(
            (
                request.headers.get("traceparent"),
                request.headers.get("x-clocktower-traceparent"),
            )
        )
        return httpx.Response(404)

    provider = TracerProvider()
    tracer = provider.get_tracer("switchboard-room-test")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_http:
        cache = HttpPendulumCacheClient(
            "http://pendulum",
            OidcAuthHeaderProvider(env="local"),
            http_client=async_http,
        )
        with tracer.start_as_current_span("switchboard.action") as span:
            ctx = span.get_span_context()
            expected = f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-{ctx.trace_flags:02x}"
            await cache.get_state("sess-trace")

    assert captured_headers == [(expected, expected)]
