# app/web

**Role:** Switchboard Console & Field Manual Frontend (`Public Edge` | Cloudflare Workers via Nitro + TanStack Start)

`app/web` is the Vite + React + TypeScript frontend for *The Clock Tower*. It renders the cast-steel switchboard console, three analog chamber gauges, the Engineer's Field Manual, and the Trace View waterfall inspector. In hosted and non-mocked environments, its Nitro server entry ([`src/server.ts`](src/server.ts)) proxies `/api/*` requests to `switchboard-room` via `SWITCHBOARD_URL`.

## Configuration

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `SWITCHBOARD_URL` | Yes (when not mocked) | — | Base URL of `switchboard-room` used by `src/server.ts` to proxy `/api/*` requests (set in `vite.config.ts` wrangler vars for production). |
| `VITE_USE_MOCK_API` | No | `true` in `vite dev` if `SWITCHBOARD_URL` is unset; `false` otherwise | When `"true"`, routes API calls to the in-browser Stage 1 mock (`src/api/mockStage1.ts`) instead of `/api/*`. |
| `VITE_API_BASE_URL` | No | `""` (relative `/api/*`) | Optional base URL prefix prepended to `/api/*` requests in `src/api/clocktowerClient.ts`. |

## Local Run & Testing

**Install dependencies:**
```bash
bun install
```

**Start dev server (in-memory Stage 1 mock):**
```bash
bun run dev
```

**Start dev server pointed at local `switchboard-room`:**
```bash
SWITCHBOARD_URL="http://localhost:8000" bun run dev
```

**Run lint, typecheck, and unit tests (or run `make frontend` from repo root):**
```bash
bun run lint
bun run tsc --noEmit
bun run test
```

**Build for production:**
```bash
bun run build
```
