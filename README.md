# The Clock Tower

[![Frontend CI](https://github.com/maryfranks/clocktower/actions/workflows/frontend-PR.yaml/badge.svg)](https://github.com/maryfranks/clocktower/actions/workflows/frontend-PR.yaml)
[![Switchboard Room CI](https://github.com/maryfranks/clocktower/actions/workflows/switchboard-room-PR.yaml/badge.svg)](https://github.com/maryfranks/clocktower/actions/workflows/switchboard-room-PR.yaml)
[![Chime Regulator CI](https://github.com/maryfranks/clocktower/actions/workflows/chime-regulator-PR.yaml/badge.svg)](https://github.com/maryfranks/clocktower/actions/workflows/chime-regulator-PR.yaml)
[![Escapement Gear CI](https://github.com/maryfranks/clocktower/actions/workflows/escapement-gear-PR.yaml/badge.svg)](https://github.com/maryfranks/clocktower/actions/workflows/escapement-gear-PR.yaml)
[![Pendulum Cache CI](https://github.com/maryfranks/clocktower/actions/workflows/pendulum-cache-PR.yaml/badge.svg)](https://github.com/maryfranks/clocktower/actions/workflows/pendulum-cache-PR.yaml)

**Live Application:** [https://clocktower.littlefuzzydinos.com](https://clocktower.littlefuzzydinos.com)

**Status:** Phase 1 live — Stage 1 (`Wake the Tower`) is playable end-to-end across all four deployed microservices; Stages 2–5 are tracked in open issues.

*The Clock Tower* is an interactive distributed-systems observability puzzle game. Players act as clockwork engineers stabilizing a multi-service mechanical tower across five escalating stages—diagnosing cold starts, resonance latency, cache Time-To-Live (TTL) decay, hidden span attributes, and cascading circuit-breaker faults by reading live distributed trace waterfalls and analog chamber gauges rather than traditional text logs.

<!-- TODO: Add screenshots/GIFs to docs/assets/ -->
![Switchboard Console and Trace View waterfall](docs/assets/switchboard-trace-view.png)
*The Switchboard Console with live analog gauges and the Trace View waterfall.*

![Exported Clock Tower trace in Grafana](docs/assets/grafana-trace.png)
*A live exported Stage 1 trace flowing through the custom OTel Collector → VictoriaMetrics → Grafana pipeline.*

### Why I Built This

I built *The Clock Tower* after giving a generic answer in an interview to *"what value does distributed tracing bring to an observability stack?"*—I wanted a fun, hands-on way to articulate where traces fill the gaps that metrics alone miss, while putting my self-deployed [OTel Collector pipeline](https://github.com/maryfranks/otel-collector) to real use. For the full story behind the design, what worked, and where I had to rein in coding agents on infrastructure and deployment files, see [`ai_usage.md`](ai_usage.md).

---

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

## Implementation Status & Roadmap

### Phase 1: Core Loop & Baseline Telemetry *(Implemented)*

* **Full Console & Four-Service Backend:** `app/web` switchboard console paired with `switchboard-room`, `chime-regulator`, `escapement-gear`, and `pendulum-cache` deployed to Cloudflare Workers and Google Cloud Run.
* **Stage 1 (`Wake the Tower`) & Stage Progression:** End-to-end Stage 1 puzzle loop (cold-start vs. warm latency, `gauge.*` stripping, and `advance_stage` session progression).
* **Live OTel Collector → VictoriaMetrics → Grafana Stack:** All four deployed services export live OTLP spans to my self-hosted collector at `collector.littlefuzzydinos.com` ([`otel-collector`](https://github.com/maryfranks/otel-collector)) running on GCP, feeding VictoriaMetrics and Grafana dashboards for real-world telemetry beyond the in-game Trace View.

### Phase 2: Stages 2–5 & CI End-to-End Verification *(Planned)*

* **Stages 2–5 Puzzle Mechanics:** Resonance tuning (Stage 2), staggered Redis TTL decay (Stage 3), hidden counterweight attributes (Stage 4), and cascading torque circuit breakers (Stage 5) using the same fixed console UI.
* **CI-Only E2E Suite (`tests/e2e/`):** Post-deploy verification against live Cloud Run and Upstash Redis endpoints.

### Phase 3: Bring-Your-Own-Honeycomb Local Mode *(Planned)*

* **Local BYO-Key Experience:** Streamlined local quickstart for connecting your own Honeycomb account (using `HONEYCOMB_API_KEY`, which the services already fail open for when unset) and playing through all five stages with full external telemetry.
* **Rich `gauge.*` Telemetry Across All Stages:** Stage-specific physical telemetry (`gauge.mains_tension.*`, `gauge.resonance_drag.*`, `gauge.reserve_pressure.*`) exported externally while stripped before traces reach the browser UI.
* **Custom Query Boards & Triggers:** Companion Honeycomb board definitions showcasing cold-start latency distributions, cache TTL decay curves, and circuit-breaker error spikes.

---

## Repository Structure

```text
clocktower/
├── AGENTS.md                        # Guardrails for AI coding agents (service isolation, contract rules)
├── Makefile                         # Unified lint, format, typecheck, and test targets
├── README.md                        # Portfolio overview, local development, and roadmap
├── ai_usage.md                      # AI-assisted development notes and prompts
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
│       ├── AGENTS.md                # Frontend-specific agent guardrails
│       ├── README.md                # Frontend configuration, proxy, and local run card
│       ├── package.json
│       ├── vite.config.ts
│       └── src/                     # api/, components/, data/, lib/, routes/, test/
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
