# chime-regulator

**Role:** Redis-Backed Trace Indexer (`Internal IAM-Restricted` | Local Port: `8001` | Container Port: `8080`)

`chime-regulator` indexes and retrieves distributed `TraceWaterfall` snapshots in Redis for *The Clock Tower*. It maintains each session's rolling trace waterfall buffer (`clocktower:traces:{session_id}`), degrades gracefully if Redis is unavailable, and flushes OpenTelemetry (OTel) spans per request.

## Endpoints

All request and response schemas conform strictly to [`../../openapi.yaml`](../../openapi.yaml).

| Method | Path | Operation ID | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | Health check returning `{"status": "ok"}`. |
| `POST` | `/internal/traces/{session_id}` | `recordInternalTrace` | Append a `TraceWaterfall` snapshot to the session's rolling buffer and return stored traces. |
| `GET` | `/internal/traces/{session_id}` | `getInternalTraces` | Retrieve stored trace waterfalls (newest first) for a given session. |

## Configuration

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `ENV` | No | `local` | Runtime environment (`local` or `prod`). |
| `REDIS_URL` | No | `redis://localhost:6379/0` | Redis connection URI (required in `prod` via Secret Manager `upstash-redis-url`). |
| `TRACE_HISTORY_LIMIT` | No | `5` | Maximum number of recent traces retained per session. |
| `TRACE_TTL_SECONDS` | No | `3600` | Time-To-Live (TTL) in seconds for indexed session traces in Redis. |
| `PORT` | No | `8080` | HTTP port bound by Uvicorn inside the container (`--port 8001` locally to match `switchboard-room` defaults). |
| `OTEL_SERVICE_NAME` | No | `chime-regulator` | Service name attached to emitted OTel spans. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | — | Optional OpenTelemetry Protocol (OTLP)/HTTP endpoint for span export. |
| `HONEYCOMB_API_KEY` | No | — | Optional API key enabling direct OTLP trace export to Honeycomb (fails open when unset). |

## Local Run & Testing

**Start the service:**
```bash
REDIS_URL="redis://localhost:6379/0" \
uv run uvicorn chime_regulator.main:app --port 8001 --reload
```

**Run isolated unit tests (uses `fakeredis`):**
```bash
uv run pytest
```
