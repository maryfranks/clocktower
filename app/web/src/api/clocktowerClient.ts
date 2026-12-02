// Client for openapi.yaml gateway endpoints.
import type {
  ActionRequest,
  ActionResponse,
  SessionRequest,
  SessionResponse,
  TraceWaterfall,
  TracesResponse,
} from "./types";

export const USE_MOCK_API = import.meta.env.VITE_USE_MOCK_API === "true";
const BASE = import.meta.env.VITE_API_BASE_URL ?? "";

/** UI must never see gauge.* span attributes. */
export function stripGaugeAttributes(trace: TraceWaterfall): TraceWaterfall {
  return {
    ...trace,
    spans: trace.spans.map((sp) => ({
      ...sp,
      attributes: Object.fromEntries(
        Object.entries(sp.attributes).filter(([k]) => !k.startsWith("gauge.")),
      ),
    })),
  };
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function createOrResumeSession(body: SessionRequest = {}): Promise<SessionResponse> {
  let r: SessionResponse;
  if (import.meta.env.VITE_USE_MOCK_API === "true") {
    const [, { mockCreateSession }] = await Promise.all([delay(120), import("./mockStage1")]);
    r = mockCreateSession(body.session_id, body.advance_stage === true);
  } else {
    r = await http<SessionResponse>("/api/session", { method: "POST", body: JSON.stringify(body) });
  }
  return { ...r, recent_traces: r.recent_traces.map(stripGaugeAttributes) };
}

export async function executeControlAction(body: ActionRequest): Promise<ActionResponse> {
  let r: ActionResponse;
  if (import.meta.env.VITE_USE_MOCK_API === "true") {
    const { mockAction } = await import("./mockStage1");
    r = mockAction(body);
    await delay(Math.min(r.latest_trace.total_duration_ms, 2200));
  } else {
    r = await http<ActionResponse>("/api/action", { method: "POST", body: JSON.stringify(body) });
  }
  return { ...r, latest_trace: stripGaugeAttributes(r.latest_trace) };
}

export async function getSessionTraces(session_id: string): Promise<TracesResponse> {
  let r: TracesResponse;
  if (import.meta.env.VITE_USE_MOCK_API === "true") {
    const { mockTraces } = await import("./mockStage1");
    r = mockTraces(session_id);
  } else {
    r = await http<TracesResponse>(`/api/traces/${encodeURIComponent(session_id)}`);
  }
  return { ...r, traces: r.traces.slice(0, 5).map(stripGaugeAttributes) };
}

export function advanceStage(session_id: string): Promise<SessionResponse> {
  return createOrResumeSession({ session_id, advance_stage: true });
}
