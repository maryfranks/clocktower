# pendulum-cache

**Role:** Redis Session & TTL State Service (`Internal IAM-Restricted` | Local Port: `8003` | Container Port: `8080`)

`pendulum-cache` isolates all session state Redis persistence for *The Clock Tower*. It stores bounded-Time-To-Live (TTL) session progression state (`CachedSessionState`) under `clocktower:session:{session_id}` across stateless Cloud Run instances and flushes OpenTelemetry (OTel) spans per request.

## Endpoints

All request and response schemas conform strictly to [`../../openapi.yaml`](../../openapi.yaml).

| Method | Path | Operation ID | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | Health check returning `{"status": "ok"}`. |
| `GET` | `/internal/state/{session_id}` | `getCachedSessionState` | Read cached session warmup, calibration, and stage completion state from Redis. |
| `POST` | `/internal/state/{session_id}` | `setCachedSessionState` | Persist updated session state in Redis with a bounded TTL. |

## Configuration

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `ENV` | No | `local` | Runtime environment (`local` or `prod`). |
| `REDIS_URL` | No | `redis://localhost:6379/0` | Redis connection URI (required in `prod` via Secret Manager `upstash-redis-url`). |
| `SESSION_TTL_SECONDS` | No | `3600` | Positive TTL in seconds for stored session state keys in Redis. |
| `PORT` | No | `8080` | HTTP port bound by Uvicorn inside the container (`--port 8003` locally to match `switchboard-room` defaults). |
| `OTEL_SERVICE_NAME` | No | `pendulum-cache` | Service name attached to emitted OTel spans. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | — | Optional OpenTelemetry Protocol (OTLP)/HTTP endpoint for span export. |
| `HONEYCOMB_API_KEY` | No | — | Optional API key enabling direct OTLP trace export to Honeycomb (fails open when unset). |

## Local Run & Testing

**Start the service:**
```bash
REDIS_URL="redis://localhost:6379/0" \
uv run uvicorn pendulum_cache.main:app --port 8003 --reload
```

**Run isolated unit tests (uses `fakeredis`):**
```bash
uv run pytest
```
