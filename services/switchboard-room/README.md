# switchboard-room

**Role:** Public API Gateway & Session Orchestrator (`Public Ingress` | Local Port: `8000` | Container Port: `8080`)

`switchboard-room` is the public-facing FastAPI gateway and session orchestrator for *The Clock Tower*. It validates incoming requests from `app/web`, orchestrates downstream calls to `pendulum-cache`, `escapement-gear`, and `chime-regulator`, evaluates stage puzzle rules and analog chamber gauge readings, strips internal `gauge.*` span attributes before returning trace waterfalls to the client, and flushes OpenTelemetry (OTel) spans prior to completing responses.

## Endpoints

All request and response schemas conform strictly to [`../../openapi.yaml`](../../openapi.yaml).

| Method | Path | Operation ID | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | Health check returning `{"status": "ok"}`. |
| `POST` | `/api/session` | `createOrResumeSession` | Create a new session, resume an existing session, or advance to the next stage (`advance_stage: true`). |
| `POST` | `/api/action` | `executeControlAction` | Execute a physical switchboard control action (`PROBE`, `CALIBRATE`, `ENGAGE`, `RESET`). |
| `GET` | `/api/traces/{session_id}` | `getSessionTraces` | Retrieve up to the 5 most recent sanitized trace waterfalls for a session. |

## Configuration

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `ENV` | No | `local` | Runtime environment (`local` or `prod`; `prod` attaches OpenID Connect (OIDC) tokens to downstream Cloud Run calls). |
| `CHIME_REGULATOR_URL` | No | `http://localhost:8001` | Base URL of the `chime-regulator` service. |
| `CHIME_REGULATOR_MODE` | No | `http` | Client mode for `chime-regulator` (`http` or `mock`). |
| `ESCAPEMENT_GEAR_URL` | No | `http://localhost:8002` | Base URL of the `escapement-gear` service. |
| `ESCAPEMENT_GEAR_MODE` | No | `http` | Client mode for `escapement-gear` (`http` or `mock`). |
| `PENDULUM_CACHE_URL` | No | `http://localhost:8003` | Base URL of the `pendulum-cache` service. |
| `PENDULUM_CACHE_MODE` | No | `http` | Client mode for `pendulum-cache` (`http` or `mock`). |
| `DOWNSTREAM_TIMEOUT_SECONDS` | No | `15.0` | HTTP client timeout in seconds for downstream service calls. |
| `PORT` | No | `8080` | HTTP port bound by Uvicorn inside the container (`--port 8000` recommended locally). |
| `OTEL_SERVICE_NAME` | No | `switchboard-room` | Service name attached to emitted OTel spans. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | — | Optional OpenTelemetry Protocol (OTLP)/HTTP endpoint for span export. |
| `HONEYCOMB_API_KEY` | No | — | Optional API key enabling direct OTLP trace export to Honeycomb (fails open when unset). |

## Local Run & Testing

**Start the service:**
```bash
CHIME_REGULATOR_URL="http://localhost:8001" \
ESCAPEMENT_GEAR_URL="http://localhost:8002" \
PENDULUM_CACHE_URL="http://localhost:8003" \
uv run uvicorn switchboard_room.main:app --port 8000 --reload
```

**Run isolated unit tests:**
```bash
uv run pytest
```

### Docker Build

From the repository root, run:
```bash
docker build -f services/switchboard-room/deploy/Dockerfile services/switchboard-room
```
