# The Clock Tower

**Live Application:** [https://clocktower.littlefuzzydinos.com](https://clocktower.littlefuzzydinos.com)

*The Clock Tower* is an interactive distributed-systems observability puzzle game. Players act as clockwork engineers stabilizing a multi-service mechanical tower across five escalating stages—diagnosing cold starts, resonance latency, cache Time-To-Live (TTL) decay, hidden span attributes, and cascading circuit-breaker faults by reading live distributed trace waterfalls and analog chamber gauges rather than traditional text logs.

## Architecture Overview

The application is built as a strictly decoupled four-service backend behind a React console:

```text
app/web (React / Vite / TanStack Start on Cloudflare Workers)
   │  POST /api/session, POST /api/action, GET /api/traces/{session_id}
   ▼
switchboard-room (Public Gateway & Orchestrator — strips gauge.* & flushes OTel spans)
   ├──► escapement-gear (Mechanical timing, cold-start, & latency simulator)
   ├──► pendulum-cache (Redis-backed session state & bounded TTL store)
   └──► chime-regulator (Redis-backed rolling trace waterfall indexer)
```

For full request sequence diagrams, stage physics, and infrastructure details, see [`docs/architecture.md`](docs/architecture.md) and [`docs/plan.md`](docs/plan.md).

---

## Local Development

### Tech Stack & Prerequisites

* **Backend Services:** Python 3.12, [`uv`](https://docs.astral.sh/uv/), FastAPI, OpenTelemetry (OTel) SDK
* **State Store:** Redis (local instance or Docker container for `pendulum-cache` and `chime-regulator`)
* **Frontend (`app/web`):** [Bun](https://bun.sh/), Vite, React, TypeScript, TanStack Start
* **API Contract:** OpenAPI 3.1 (`openapi.yaml` as the single source of truth)

### Running Locally

There are three ways to run The Clock Tower locally depending on what you want to test:

#### Option 1: Frontend Only (In-Memory Mock)

* **What's mocked:** All backend endpoints, Stage 1 state, gauges, and trace waterfalls are mocked in the browser (`app/web/src/api/mockStage1.ts`). No Python services or Redis are required.
* **How to run:**
  ```bash
  cd app/web
  bun install
  bun run dev
  ```
  *(When neither `SWITCHBOARD_URL` nor `VITE_USE_MOCK_API` is set, `bun run dev` defaults to the in-memory mock.)*

#### Option 2: `switchboard-room` + Frontend (Mocked Downstream Services)

* **What's mocked:** `switchboard-room` runs its real FastAPI endpoints, Stage 1 evaluation, and field manual, while `chime-regulator`, `escapement-gear`, and `pendulum-cache` are mocked in-memory inside `switchboard-room`. No Redis or other services are required.
* **How to run:**
  1. Start `switchboard-room` on port `8000`:
     ```bash
     cd services/switchboard-room
     CHIME_REGULATOR_MODE=mock \
     ESCAPEMENT_GEAR_MODE=mock \
     PENDULUM_CACHE_MODE=mock \
     uv run uvicorn switchboard_room.main:app --port 8000 --reload
     ```
  2. Start `app/web` pointed at `switchboard-room`:
     ```bash
     cd app/web
     bun install
     SWITCHBOARD_URL="http://localhost:8000" bun run dev
     ```

#### Option 3: Full Stack (All Services + Redis)

* **What's mocked:** Nothing—all four microservices and Redis run live.
* **How to run:** Each microservice manages its own isolated virtual environment and dependencies via `uv`. Open separate terminals for Redis and each service:

1. **Start Local Redis**
   ```bash
   docker run --rm -p 6379:6379 redis:7-alpine
   ```

2. **Start `pendulum-cache` (Port 8003)**
   ```bash
   cd services/pendulum-cache
   REDIS_URL="redis://localhost:6379/0" uv run uvicorn pendulum_cache.main:app --port 8003 --reload
   ```

3. **Start `escapement-gear` (Port 8002)**
   ```bash
   cd services/escapement-gear
   uv run uvicorn escapement_gear.main:app --port 8002 --reload
   ```

4. **Start `chime-regulator` (Port 8001)**
   ```bash
   cd services/chime-regulator
   REDIS_URL="redis://localhost:6379/0" uv run uvicorn chime_regulator.main:app --port 8001 --reload
   ```

5. **Start `switchboard-room` (Port 8000)**
   ```bash
   cd services/switchboard-room
   CHIME_REGULATOR_URL="http://localhost:8001" \
   ESCAPEMENT_GEAR_URL="http://localhost:8002" \
   PENDULUM_CACHE_URL="http://localhost:8003" \
   uv run uvicorn switchboard_room.main:app --port 8000 --reload
   ```

6. **Start the Frontend (`app/web`)**
   ```bash
   cd app/web
   bun install
   SWITCHBOARD_URL="http://localhost:8000" bun run dev
   ```

### Running Tests

* **Full Workspace Verification:** Run the root `Makefile` targets from the repository root (`make all`, `make frontend`, `make switchboard`, `make chime-regulator`, `make escapement-gear`, `make pendulum-cache`).
* **Isolated Service Unit Tests:** Run `pytest` inside any individual service directory (`fakeredis` and in-memory OpenTelemetry exporters are used so no external network or Redis instance is required):
  ```bash
  cd services/chime-regulator
  uv run pytest
  ```
* **End-to-End Integration Tests:** `tests/` is reserved for future end-to-end (E2E) integration tests (`tests/e2e/` is planned post-Phase 1).

---

## Repository Structure

```text
clocktower/
├── AGENTS.md                        # Guardrails for AI coding agents (service isolation, contract rules)
├── Makefile                         # Unified lint, format, typecheck, and test targets
├── README.md                        # Portfolio overview, local development, and roadmap
├── openapi.yaml                     # Single source of truth for public & internal REST schemas
├── docs/
│   ├── architecture.md              # System design, sequence flows, and deployment topology
│   ├── design_system.md             # Frontend design specifications
│   └── plan.md                      # Stage 1–5 puzzle mechanics, gauge physics, and design rules
├── .github/
│   └── workflows/
│       ├── _service-pr.yaml         # Reusable PR verification workflow for backend services
│       ├── _service-deploy.yaml     # Reusable Artifact Registry build & Cloud Run deploy workflow
│       ├── frontend-PR.yaml         # Frontend PR lint, typecheck, test, and build
│       ├── frontend-deploy.yaml     # Frontend deploy to Cloudflare Workers via wrangler
│       ├── switchboard-room-{PR,deploy}.yaml
│       ├── chime-regulator-{PR,deploy}.yaml
│       ├── escapement-gear-{PR,deploy}.yaml
│       └── pendulum-cache-{PR,deploy}.yaml
├── app/
│   └── web/                         # Vite + React + TypeScript + TanStack Start UI
├── services/
│   ├── switchboard-room/            # Public gateway, stage orchestrator, OTel flush, & gauge.* stripping
│   │   ├── README.md
│   │   ├── deploy/{Dockerfile,service.yaml}
│   │   ├── pyproject.toml
│   │   ├── src/
│   │   └── tests/
│   ├── chime-regulator/             # Redis-backed rolling trace waterfall indexer
│   │   ├── README.md
│   │   ├── deploy/{Dockerfile,service.yaml}
│   │   ├── pyproject.toml
│   │   ├── src/
│   │   └── tests/
│   ├── escapement-gear/             # Mechanical timing, cold-start, & synthetic latency simulator
│   │   ├── README.md
│   │   ├── deploy/{Dockerfile,service.yaml}
│   │   ├── pyproject.toml
│   │   ├── src/
│   │   └── tests/
│   └── pendulum-cache/              # Redis session & bounded TTL persistence service
│       ├── README.md
│       ├── deploy/{Dockerfile,service.yaml}
│       ├── pyproject.toml
│       ├── src/
│       └── tests/
└── tests/                           # Reserved for future E2E integration tests
```

---

## Roadmap: v3 Honeycomb Integration

Following completion of the core five-stage puzzle loop and automated Cloud Run pipeline, the v3 observability expansion will add live external telemetry export:

* **Direct-to-Honeycomb OTLP Export:** Configure OpenTelemetry OTLP/HTTP exporters across `switchboard-room`, `chime-regulator`, `escapement-gear`, and `pendulum-cache` gated by `HONEYCOMB_API_KEY` (continuing to fail open gracefully when unset).
* **Rich `gauge.*` Telemetry Attributes:** Emit stage-specific physical telemetry on backend spans (`gauge.mains_tension.*`, `gauge.resonance_drag.*`, `gauge.reserve_pressure.*`) for live Honeycomb query boards while stripping `gauge.*` keys in `switchboard-room` before traces reach the browser UI.
* **Custom Query Boards & Triggers:** Provide companion Honeycomb board definitions showcasing cold-start latency distributions, cache TTL decay curves, and circuit-breaker error spikes.
