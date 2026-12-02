# escapement-gear

**Role:** Mechanical Timing & Latency Simulator (`Internal IAM-Restricted` | Local Port: `8002` | Container Port: `8080`)

`escapement-gear` simulates the physical timing behavior of the clockwork tower across stages. It models cold-start initialization penalties (`COLD_START_DELAY_MS`) and warm baseline latency (`WARM_BASELINE_DELAY_MS`), returning structured child spans to `switchboard-room` and flushing OpenTelemetry (OTel) spans per request.

## Endpoints

All request and response schemas conform strictly to [`../../openapi.yaml`](../../openapi.yaml).

| Method | Path | Operation ID | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | Health check returning `{"status": "ok"}`. |
| `POST` | `/internal/tick` | `tickEscapementGear` | Simulate mechanical escapement timing, synthetic latency, and diagnostic span attributes. |

## Configuration

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `ENV` | No | `local` | Runtime environment (`local` or `prod`). |
| `COLD_START_DELAY_MS` | No | `750` | Synthetic delay in milliseconds for uncalibrated/cold targets. |
| `WARM_BASELINE_DELAY_MS` | No | `35` | Synthetic delay in milliseconds for warm targets. |
| `PORT` | No | `8080` | HTTP port bound by Uvicorn inside the container (`--port 8002` locally to match `switchboard-room` defaults). |
| `OTEL_SERVICE_NAME` | No | `escapement-gear` | Service name attached to emitted OTel spans. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | — | Optional OpenTelemetry Protocol (OTLP)/HTTP endpoint for span export. |
| `HONEYCOMB_API_KEY` | No | — | Optional API key enabling direct OTLP trace export to Honeycomb (fails open when unset). |

## Local Run & Testing

**Start the service:**
```bash
uv run uvicorn escapement_gear.main:app --port 8002 --reload
```

**Run isolated unit tests:**
```bash
uv run pytest
```
