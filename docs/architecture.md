# System Architecture — The Clock Tower

## 1. System Overview & Design Principles

*The Clock Tower* is an interactive distributed-systems observability puzzle designed around four core architectural principles:

* **Strict Service Isolation:** Each backend service (`switchboard-room`, `chime-regulator`, `escapement-gear`, `pendulum-cache`) lives in its own directory with an independent `pyproject.toml`, `uv.lock`, and slim container image. Services never import code across directory boundaries and communicate exclusively over HTTP using contracts defined in `openapi.yaml`.
* **Contract-First Development (`openapi.yaml`):** `openapi.yaml` is the single source of truth for both public gateway endpoints (`/api/*`) and internal downstream endpoints (`/internal/*`), enabling parallel frontend development (via mock adapters) and isolated per-service unit testing.
* **Dual-Path Observability:** Every player action generates structured OpenTelemetry spans across the call chain while simultaneously assembling a deterministic trace waterfall returned to the browser UI so players solve mechanical failures by reading traces rather than text logs.
* **Zero-Cost Cloud Footprint:** All services run as stateless, scale-to-zero Cloud Run containers in a single GCP region backed by serverless Redis, keeping compute, image storage, and intra-region network egress within free-tier limits.

---

## 2. Component Architecture & Service Responsibilities

```text
+-------------------------------------------------------------------+
|                        Browser Client (app/web)                   |
|                 Vite + React + TypeScript (Cloudflare)            |
+---------------------------------+---------------------------------+
                                  | HTTPS (/api/*)
                                  v
+-------------------------------------------------------------------+
|         switchboard-room (Public Gateway & Orchestrator)          |
|  - Exposes /api/session, /api/action, /api/traces/{session_id}    |
|  - Evaluates stage puzzle rules & analog gauge physics            |
|  - Assembles TraceWaterfall & strips gauge.* before UI delivery   |
|  - Flushes OpenTelemetry spans before sending HTTP responses      |
+--------+------------------------+------------------------+--------+
         | Cloud Run IAM          | Cloud Run IAM          | Cloud Run IAM
         | /internal/tick         | /internal/state/{id}   | /internal/traces/{id}
         v                        v                        v
+-----------------+      +-----------------+      +-----------------+
| escapement-gear |      | pendulum-cache  |      | chime-regulator |
| - Cold starts,  |      | - Redis session |      | - Indexes last  |
|   resonance, &  |      |   state & TTLs  |      |   5 traces per  |
|   counterweight |      | - Circuit       |      |   session in    |
|   span deltas   |      |   breaker state |      |   Redis         |
+-----------------+      +--------+--------+      +--------+--------+
                                  | TLS (REDIS_URL)        | TLS (REDIS_URL)
                                  v                        v
                         +------------------------------------------+
                         |               Upstash Redis              |
                         |  (Bounded TTL Session & Trace Storage)   |
                         +------------------------------------------+
```

> **Implementation status:** Only Stage 1 is implemented. The `escapement-gear` resonance and counterweight behavior (Stages 2 and 4) and the `pendulum-cache` circuit-breaker state (Stage 5) shown above are not yet implemented.

### Service Breakdown

| Component | Visibility | Responsibility |
| :--- | :--- | :--- |
| **`app/web`** | Public (Cloudflare Workers) | Renders the bolted-steel switchboard console, three analog chamber gauges, Engineer's Field Manual, and interactive distributed trace waterfall viewer. |
| **`switchboard-room`** | Public (`allUsers` invoker) | Public API gateway and session orchestrator. Exposes `/health` and `/api/*`. Evaluates stage puzzle rules, computes `StageState` and `GaugeReadings`, and assembles `TraceWaterfall` payloads. Invokes `pendulum-cache` (`PENDULUM_CACHE_URL`, default `http://localhost:8003`, mockable via `PENDULUM_CACHE_MODE=mock`), `escapement-gear` (`ESCAPEMENT_GEAR_URL`, default `http://localhost:8002`, mockable via `ESCAPEMENT_GEAR_MODE=mock`), and `chime-regulator` (`CHIME_REGULATOR_URL`, default `http://localhost:8001`, mockable via `CHIME_REGULATOR_MODE=mock`) with OIDC tokens when `ENV=prod` and `DOWNSTREAM_TIMEOUT_SECONDS` (default `15.0`). Degrades gracefully if `chime-regulator` fails, strips `gauge.*` attributes before browser delivery, and flushes OTel spans. |
| **`chime-regulator`** | Internal (IAM-restricted) | Trace indexer and retriever over Redis (`REDIS_URL`). Exposes `/health`, `POST /internal/traces/{session_id}`, and `GET /internal/traces/{session_id}`. Maintains the rolling `TRACE_HISTORY_LIMIT` (default `5`) `TraceWaterfall` snapshots per session with `TRACE_TTL_SECONDS` (default `3600`), and flushes OTel spans per request. |
| **`escapement-gear`** | Internal (IAM-restricted) | Mechanical timing simulator. Exposes `/health` and `/internal/tick`; models cold-start (`COLD_START_DELAY_MS`, default `750`) and warm baseline (`WARM_BASELINE_DELAY_MS`, default `35`) penalties (Stage 1), detuned resonance latency (Stage 2, not yet implemented, [#13](https://github.com/maryfranks/clocktower/issues/13)), and hidden counterweight load attributes (Stage 4, not yet implemented, [#17](https://github.com/maryfranks/clocktower/issues/17)); and flushes OTel spans per request. |
| **`pendulum-cache`** | Internal (IAM-restricted) | Persistence boundary over Redis (`REDIS_URL`). Exposes `/health` and `/internal/state/{session_id}`; stores `CachedSessionState` with bounded TTL (`SESSION_TTL_SECONDS`, default `3600`), staggered per-target TTL keys (Stage 3, not yet implemented, [#15](https://github.com/maryfranks/clocktower/issues/15)), and circuit-breaker fault flags (Stage 5, not yet implemented, [#19](https://github.com/maryfranks/clocktower/issues/19)); and flushes OTel spans per request. |

---

## 3. Request Lifecycle & Sequence Flow

### Session Initialization & Stage Progression (`POST /api/session`)

1. `app/web` calls `POST /api/session` on startup (with `session_id: null` or a stored `session_id`) or when the player clicks **NEXT STAGE** inside the Field Manual (`{ session_id, advance_stage: true }`).
2. `switchboard-room` queries `pendulum-cache` (`GET /internal/state/{session_id}`):
   * If no session exists, a fresh session is initialized at `stage_id = 1` and persisted via `POST /internal/state/{session_id}`.
   * If `advance_stage: true` and `stage_completed == true` (with `stage_id < 5`), `stage_id` increments to `N + 1`, stage-specific flags (`stage_completed`, `warm_targets`, `calibrated_targets`, `calibration_values`) reset, and the updated state is saved via `POST /internal/state/{session_id}`.
3. `switchboard-room` fetches recent traces from `chime-regulator` (`GET /internal/traces/{session_id}`), degrading gracefully to an empty list if `chime-regulator` fails.
4. `switchboard-room` strips `gauge.*` attributes, flushes OTel spans, and returns the `SessionResponse` containing `state`, `gauges`, and `recent_traces`.

### Control Action Execution (`POST /api/action`)

```text
Browser          switchboard-room      pendulum-cache      escapement-gear      chime-regulator
  |                     |                     |                   |                    |
  |-- POST /api/action >|                     |                   |                    |
  |                     |-- GET /state ------>|                   |                    |
  |                     |<-- CachedState -----|                   |                    |
  |                     |                     |                   |                    |
  |                     |-- POST /internal/tick ----------------->|                    |
  |                     |<-- InternalTickResponse (span) ---------|                    |
  |                     |                     |                   |                    |
  |                     |-- POST /state ----->|                   |                    |
  |                     |<-- SavedState ------|                   |                    |
  |                     |                     |                   |                    |
  |                     |-- POST /internal/traces/{id} ------------------------------->|
  |                     |<-- TracesResponse -------------------------------------------|
  |                     | (strip gauge.*)     |                   |                    |
  |                     | (flush OTel spans)  |                   |                    |
  |<-- 200 OK ----------|                     |                   |                    |
```

1. **Ingress (`switchboard-room`):** Receives `{ session_id, stage_id, action, target, value }` (`PROBE`, `CALIBRATE`, `ENGAGE`, or `RESET`).
2. **State Lookup (`switchboard-room` -> `pendulum-cache`):** Fetches current session warmup, calibration values, TTL metadata (Stage 3, not yet implemented), and circuit-breaker state (Stage 5, not yet implemented) via `GET /internal/state/{session_id}`.
3. **Target Probe / Mechanical Simulation (`switchboard-room` -> target service):**
   * For Stage 1 `PROBE` actions on `pendulum-cache`, `escapement-gear`, or `chime-regulator`, `switchboard-room` dispatches `POST /internal/probe` directly to the selected target service (with OIDC auth in `ENV=prod` and W3C `traceparent` / `x-clocktower-traceparent` propagation). Each downstream service reports `cold_start = true` on its first request since process startup (real Cloud Run cold start, without extra synthetic sleep) and falls back to `COLD_START_DELAY_MS` when the container process is already warm but `is_warm == false` for the session (supporting `RESET` and concurrent players).
   * For `CALIBRATE`, `ENGAGE`, `RESET`, and blocked `switchboard-room` probes, `switchboard-room` invokes `POST /internal/tick` on `escapement-gear` to compute stage-specific timing and diagnostic span attributes.
4. **Rule Evaluation & Persistence (`switchboard-room` -> `pendulum-cache`):** `switchboard-room` evaluates win/fault conditions, updates analog gauge needles (`mains_tension`, `resonance_drag`, `reserve_pressure`), assembles the `TraceWaterfall`, and persists the new state via `POST /internal/state/{session_id}`.
5. **Trace Indexing (`switchboard-room` -> `chime-regulator`):** Posts the `TraceWaterfall` to `POST /internal/traces/{session_id}`; if indexing fails, marks the `chime-regulator` span as `ERROR` (`trace.indexed = false`) and appends a warning to `chamber_logs` without failing the action.
6. **Sanitization & Flush (`switchboard-room`):** Strips all `gauge.*` keys from every span's `attributes` dictionary before returning `ActionResponse` to the browser, and explicitly flushes the OpenTelemetry `TracerProvider` so Cloud Run does not drop spans after freezing CPU post-response.

---

## 4. Data & State Management

* **Bounded Redis Persistence (`pendulum-cache`):**
  * Primary session document stored under `clocktower:session:{session_id}` via `REDIS_URL` with `SESSION_TTL_SECONDS` (default `3600s`) so abandoned sessions expire automatically without manual cleanup.
  * *(Not yet implemented, [#15](https://github.com/maryfranks/clocktower/issues/15))* Stage 3 staggered pneumatic reserve keys stored under `clocktower:reserve:{session_id}:{target}` with target-specific Redis TTLs (`30s`, `20s`, `15s`) so cache expiration is driven natively by Redis key expiry.
* **Rolling Trace Buffer (`chime-regulator`):**
  * Stores up to `TRACE_HISTORY_LIMIT` (default `5`) most recent `TraceWaterfall` objects per `session_id` (newest first) in Redis under `clocktower:traces:{session_id}` with `TRACE_TTL_SECONDS` (default `3600s`) via `REDIS_URL`, degrading gracefully if Redis is unavailable, to power `GET /api/traces/{session_id}`.
* **Stateless Cloud Run Compatibility:**
  * No gameplay state required across requests is pinned solely to local process memory; circuit-breaker trips (Stage 5, not yet implemented) and target warmups persist in Redis so requests routed across distinct Cloud Run instances behave deterministically.

---

## 5. Observability & Telemetry Pipeline

1. **In-Game Waterfall Assembly:**
   * Each backend operation produces a structured `Span` (`span_id`, `parent_span_id`, `service_name`, `operation_name`, `start_offset_ms`, `duration_ms`, `status`, `attributes`) combined into a `TraceWaterfall` returned directly in `ActionResponse`.
2. **Attribute Filtering Boundary:**
   * Internal spans carry both player-facing diagnostic attributes (e.g., `container.cold_start` and `escapement.beat_offset` in Stage 1; `escapement.detune_delta`, `cache.ttl_remaining_ms`, `gear.delta`, and `breaker.state` for Stages 2–5, not yet implemented) and telemetry-only `gauge.*` attributes (e.g., `gauge.mains_tension.overload_pct`).
   * `switchboard-room` acts as the egress filter, removing all keys prefixed with `gauge.` before serializing responses to the frontend.
3. **External OTLP Export (v3 Honeycomb Roadmap):**
   * All four services initialize OpenTelemetry tracing using W3C `traceparent` context propagation across HTTP boundaries.
   * When `OTEL_EXPORTER_OTLP_ENDPOINT` or `HONEYCOMB_API_KEY` is present in the environment, spans export via OTLP/HTTP with full `gauge.*` attributes intact, defaulting the endpoint to Honeycomb when only `HONEYCOMB_API_KEY` is set; when unset, tracing fails open with zero impact on gameplay latency.

---

## 6. Deployment & Security Boundary (GCP & Cloudflare)

* **Edge Routing (`Cloudflare`):**
  * `clocktower.littlefuzzydinos.com` serves the TanStack Start / Nitro bundle from Cloudflare Workers (deployed via `wrangler`) and proxies `/api/*` requests to the public `switchboard-room` Cloud Run URL configured via `SWITCHBOARD_URL`.
* **Compute Isolation (`Google Cloud Run`):**
  * All four services run in a single GCP region with `minScale: 0` (scale-to-zero) and minimal CPU/memory allocations.
  * Only `switchboard-room` allows unauthenticated public ingress (`allUsers`). `chime-regulator`, `escapement-gear`, and `pendulum-cache` set `run.googleapis.com/ingress: all` in `deploy/service.yaml` with IAM authentication enforced (`roles/run.invoker` granted exclusively to the `switchboard-room` runtime service account; unauthenticated requests return HTTP `401` or `403`).
* **Container Registry & CI/CD (`Artifact Registry` + `GitHub Actions`):**
  * Multi-stage `uv` (`0.6-python3.12-alpine`) + `python:3.12-alpine` builds (non-editable `.venv` with bytecode pruning) keep each service image under ~75 MB (~250 MB total across all four services).
  * A single-region Artifact Registry repository with a cleanup policy retaining only the latest 2 image tags per service keeps storage under the 500 MB free tier and ensures intra-region image pulls incur $0 egress.
  * GitHub Actions authenticates via Workload Identity Federation (OIDC), builds/pushes changed services on pushes to `main`, rolls out new Cloud Run revisions, and verifies deployed `/health` endpoints (`HTTP 200` for `switchboard-room`; `HTTP 401`/`403` for IAM-restricted internal services). Post-deploy CI end-to-end (E2E) integration tests under `tests/e2e/` are planned post-Phase 1.

---

## 7. Design Trade-Offs

* **Four-Service Decomposition:** Splitting the backend into four decoupled FastAPI services introduces extra network hops and deployment configuration compared to a single-service monolith. The separation is intentional so player actions traverse real service boundaries, IAM auth checks, and scale-to-zero containers, generating authentic multi-hop OpenTelemetry (OTel) traces.
* **In-Process Session Locking vs. Distributed Locking:** `switchboard-room` serializes concurrent requests for a given `session_id` using an in-memory `asyncio.Lock` (`_SessionLockRegistry`). Because `switchboard-room` allows `maxScale: 2`, concurrent requests for the same session that land on separate Cloud Run instances do not share locks and resolve as last-write-wins in `pendulum-cache`. Single-instance locking was chosen over Redis `WATCH` or distributed locks to keep state persistence simple for single-player sessions.
* **Synchronous Span Flush vs. Always-Allocated CPU:** All four Cloud Run services set `run.googleapis.com/cpu-throttling: "true"` and `minScale: 0` to remain within free-tier quotas. Because Cloud Run throttles CPU immediately after an HTTP response completes, each service calls `force_flush` (bounded at `1500ms`) via `asyncio.to_thread` before returning. This trades bounded per-hop tail latency for zero-cost idle scaling, avoiding `cpu-throttling: false` or a collector sidecar.
* **Contract-First Isolation vs. Local Cross-Service Tests:** Services never import code across `services/*` and maintain no local multi-service integration suite. Inter-service compatibility relies on `openapi.yaml` as the shared contract, offline per-service unit tests against mocked clients and `fakeredis`, and planned CI E2E verification (`#21`).
