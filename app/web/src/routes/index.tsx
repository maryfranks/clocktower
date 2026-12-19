import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { advanceStage, createOrResumeSession, executeControlAction } from "@/api/clocktowerClient";
import { SWITCHBOARD_COLD_MANUAL } from "@/api/coldManual";
import {
  SUBSYSTEM_TARGETS,
  type ControlAction,
  type GaugeReadings,
  type SessionResponse,
  type StageState,
  type SubsystemTarget,
  type TraceWaterfall,
} from "@/api/types";
import { Console } from "@/components/tower/Console";
import { FieldManual, type ManualTab } from "@/components/tower/FieldManual";
import { Button } from "@/components/ui/button";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "The Clock Tower — An Observability Puzzle" },
      {
        name: "description",
        content:
          "Wake a sleeping clock tower from its switchboard. Read the traces, find the cold gears, set the mainspring.",
      },
      { property: "og:title", content: "The Clock Tower — An Observability Puzzle" },
      {
        property: "og:description",
        content: "A tactile switchboard puzzle about traces, cold starts and patient diagnosis.",
      },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: Index,
});

type Panel = "console" | "manual";
const SESSION_KEY = "clocktower.session";
const WARM_KEY_PREFIX = "clocktower.warm.";

interface StoredWarm {
  stage_id: number;
  targets: SubsystemTarget[];
}

function loadWarm(sessionId: string, stageId: number): Set<SubsystemTarget> {
  try {
    const raw = sessionStorage.getItem(`${WARM_KEY_PREFIX}${sessionId}`);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw) as Partial<StoredWarm>;
    if (parsed.stage_id !== stageId || !Array.isArray(parsed.targets)) return new Set();
    return new Set(parsed.targets);
  } catch {
    return new Set();
  }
}

function saveWarm(sessionId: string, stageId: number, warm: Set<SubsystemTarget>): void {
  try {
    const payload: StoredWarm = { stage_id: stageId, targets: [...warm] };
    sessionStorage.setItem(`${WARM_KEY_PREFIX}${sessionId}`, JSON.stringify(payload));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

function clearWarm(sessionId: string): void {
  try {
    sessionStorage.removeItem(`${WARM_KEY_PREFIX}${sessionId}`);
  } catch {
    // Ignore storage errors
  }
}

const DORMANT_STATE: StageState = {
  stage_id: 1,
  stage_completed: false,
  targets: [...SUBSYSTEM_TARGETS],
  selected_target: SUBSYSTEM_TARGETS[0]!,
  slider_value: 50,
  chamber_logs: [],
  manual: SWITCHBOARD_COLD_MANUAL,
};

const DORMANT_GAUGES: GaugeReadings = {
  mains_tension: 0,
  resonance_drag: 0,
  reserve_pressure: 0,
};

const BOOT_RETRY_DELAYS_MS = [1500, 3000, 5000] as const;

function isTransientWakeError(err: unknown): boolean {
  return err instanceof Error && /^(502|503|504)\b/.test(err.message);
}

function formatError(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function deriveWarmFromSession(r: SessionResponse): Set<SubsystemTarget> {
  const stageTargets = r.state.targets.length > 0 ? r.state.targets : SUBSYSTEM_TARGETS;
  const validSet = new Set<SubsystemTarget>(stageTargets);

  if (r.state.stage_completed) {
    return new Set(stageTargets);
  }

  for (let i = r.state.chamber_logs.length - 1; i >= 0; i--) {
    const match = /Warmup\s+(\d+)\/(\d+)/i.exec(r.state.chamber_logs[i] ?? "");
    if (match) {
      const warmCount = Number(match[1]);
      const totalCount = Number(match[2]);
      if (warmCount === 0) return new Set();
      if (totalCount > 0 && warmCount >= totalCount) return new Set(stageTargets);
      break;
    }
  }

  const warm = new Set<SubsystemTarget>(
    [...loadWarm(r.session_id, r.state.stage_id)].filter((t) => validSet.has(t)),
  );
  for (const t of [...r.recent_traces].reverse()) {
    if (t.action === "RESET") warm.clear();
    else if (t.action === "PROBE" && t.status === "OK" && validSet.has(t.target)) {
      warm.add(t.target);
    }
  }
  return warm;
}

function Index() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [state, setState] = useState<StageState>(DORMANT_STATE);
  const [gauges, setGauges] = useState<GaugeReadings>(DORMANT_GAUGES);
  const [traces, setTraces] = useState<TraceWaterfall[]>([]);
  const [target, setTarget] = useState<SubsystemTarget>(DORMANT_STATE.selected_target);
  const [value, setValue] = useState(DORMANT_STATE.slider_value);
  const [busy, setBusy] = useState(false);
  const [booting, setBooting] = useState(true);
  const [focus, setFocus] = useState<Panel>("manual");
  const [tab, setTab] = useState<ManualTab>("how");
  const [warm, setWarm] = useState<Set<SubsystemTarget>>(new Set());
  const [calibrated, setCalibrated] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const applySession = useCallback((r: SessionResponse) => {
    sessionStorage.setItem(SESSION_KEY, r.session_id);
    setSessionId(r.session_id);
    setState(r.state);
    setGauges(r.gauges);
    setTraces(r.recent_traces);
    setTarget(r.state.selected_target);
    setValue(r.state.slider_value);
    const reconciledWarm = deriveWarmFromSession(r);
    saveWarm(r.session_id, r.state.stage_id, reconciledWarm);
    setWarm(reconciledWarm);
    setCalibrated(false);
    setFocus("manual");
    setTab("how");
  }, []);

  const bootstrapSession = useCallback(
    async (isCancelled?: () => boolean) => {
      setBooting(true);
      setError(null);
      try {
        const saved = sessionStorage.getItem(SESSION_KEY);
        const req = saved ? { session_id: saved } : {};
        for (let attempt = 0; ; attempt++) {
          try {
            const r = await createOrResumeSession(req);
            if (!isCancelled?.()) applySession(r);
            return;
          } catch (err: unknown) {
            const delayMs = BOOT_RETRY_DELAYS_MS[attempt];
            if (isCancelled?.() || delayMs === undefined || !isTransientWakeError(err)) {
              throw err;
            }
            await new Promise<void>((resolve) => {
              window.setTimeout(resolve, delayMs);
            });
            if (isCancelled?.()) return;
          }
        }
      } catch (err: unknown) {
        if (!isCancelled?.())
          setError(formatError(err, "Failed to initialize Clock Tower session."));
      } finally {
        if (!isCancelled?.()) setBooting(false);
      }
    },
    [applySession],
  );

  useEffect(() => {
    let cancelled = false;
    void bootstrapSession(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [bootstrapSession]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFocus((f) => (f === "console" ? "manual" : "console"));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const onAction = useCallback(
    async (action: ControlAction) => {
      setBusy(true);
      setError(null);
      try {
        let activeSessionId = sessionId;
        if (!activeSessionId) {
          const saved = sessionStorage.getItem(SESSION_KEY);
          const session = await createOrResumeSession(saved ? { session_id: saved } : {});
          sessionStorage.setItem(SESSION_KEY, session.session_id);
          activeSessionId = session.session_id;
          setSessionId(session.session_id);
        }

        const r = await executeControlAction({
          session_id: activeSessionId,
          stage_id: state.stage_id,
          action,
          target,
          value,
        });
        const wasDone = state.stage_completed;
        setState(r.state);
        setGauges(r.gauges);
        setTarget(r.state.selected_target);
        setTraces((prev) => [r.latest_trace, ...prev].slice(0, 5));
        if (action === "RESET") {
          clearWarm(activeSessionId);
          setWarm(new Set());
          setCalibrated(false);
          setFocus("manual");
          setTab("how");
        } else {
          if (action === "PROBE" && r.latest_trace.status === "OK") {
            setWarm((w) => {
              const next = new Set(w).add(r.latest_trace.target);
              saveWarm(activeSessionId, r.state.stage_id, next);
              return next;
            });
          }
          if (action === "CALIBRATE") setCalibrated(r.latest_trace.status === "OK");
        }
        if (!wasDone && r.state.stage_completed) {
          setFocus("manual");
          setTab("parallel");
        }
      } catch (err: unknown) {
        setError(formatError(err, `Action ${action} failed.`));
      } finally {
        setBusy(false);
      }
    },
    [sessionId, state, target, value],
  );

  const [advancing, setAdvancing] = useState(false);
  const onNextStage = useCallback(async () => {
    if (!sessionId || state.stage_id === 1) return;
    setAdvancing(true);
    setError(null);
    try {
      const r = await advanceStage(sessionId);
      applySession(r);
    } catch (err: unknown) {
      setError(formatError(err, "Failed to advance to next stage."));
    } finally {
      setAdvancing(false);
    }
  }, [applySession, sessionId, state.stage_id]);

  const targets = state.targets.length > 0 ? state.targets : SUBSYSTEM_TARGETS;
  const cycle = (d: -1 | 1) =>
    setTarget((t) => {
      const idx = targets.indexOf(t);
      const base = idx === -1 ? 0 : idx;
      return targets[(base + d + targets.length) % targets.length]!;
    });

  const panelCls = (p: Panel) =>
    `transition-all duration-500 ease-out md:min-w-0 ${
      focus === p
        ? "md:flex-[6] md:opacity-100"
        : "md:flex-[4] md:scale-[0.94] md:opacity-70 md:cursor-zoom-in md:hover:opacity-90 max-md:hidden"
    }`;

  const consoleEl = (
    <Console
      state={state}
      gauges={gauges}
      traces={traces}
      warm={warm}
      busy={busy || booting}
      switchboardWarm={sessionId !== null}
      target={target}
      value={value}
      calibrated={calibrated}
      onTarget={cycle}
      onValue={setValue}
      onAction={onAction}
    />
  );
  const manualEl = (
    <FieldManual
      manual={state.manual}
      tab={tab}
      onTab={setTab}
      completed={state.stage_completed}
      stageId={state.stage_id}
      onNextStage={onNextStage}
      advancing={advancing}
    />
  );

  return (
    <main className="tower-workspace h-dvh overflow-hidden bg-background">
      <h1 className="sr-only">The Clock Tower</h1>
      {error && (
        <div
          role="alert"
          className="fixed inset-x-4 top-3 z-20 mx-auto flex max-w-xl items-center justify-between gap-3 rounded-sm border border-alarm bg-alarm-bg px-4 py-2 font-mono text-xs text-ink-050 shadow-lg"
        >
          <span>SIGNAL FAULT: {error}</span>
          <div className="flex shrink-0 items-center gap-2">
            {sessionId === null && (
              <Button
                variant="instrument"
                disabled={booting}
                onClick={() => void bootstrapSession()}
                aria-label="Retry connection"
                className="h-auto px-2 py-0.5 text-[10px] uppercase tracking-[0.1em]"
              >
                {booting ? "RETRYING…" : "RETRY"}
              </Button>
            )}
            <Button
              variant="instrument"
              onClick={() => setError(null)}
              aria-label="Dismiss error"
              className="h-auto px-2 py-0.5 text-[10px] uppercase tracking-[0.1em]"
            >
              DISMISS
            </Button>
          </div>
        </div>
      )}
      <div className="workspace-panels mx-auto flex h-full max-w-[1500px] items-stretch gap-6 p-3 pb-16 md:gap-10 md:p-8 md:pb-8">
        {(["console", "manual"] as Panel[]).map((p) => (
          <div
            key={p}
            className={`${panelCls(p)} max-md:w-full ${p === "manual" ? "md:pr-8" : ""}`}
            onClickCapture={(e) => {
              if (focus !== p) {
                e.stopPropagation();
                e.preventDefault();
                setFocus(p);
              }
            }}
            aria-label={
              focus !== p ? `Focus ${p === "console" ? "switchboard" : "field manual"}` : undefined
            }
          >
            <div className={`h-full min-h-0 ${focus !== p ? "md:pointer-events-none" : ""}`}>
              {p === "console" ? consoleEl : manualEl}
            </div>
          </div>
        ))}
      </div>
      {/* Mobile peek bar */}
      <Button
        variant="instrument"
        onClick={() => setFocus(focus === "console" ? "manual" : "console")}
        className={`fixed inset-x-0 bottom-0 z-10 flex h-12 items-center justify-between px-4 md:hidden ${focus === "console" ? "parchment font-serif" : "faceplate font-mono uppercase text-ink-100"}`}
      >
        <span className="text-sm">
          {focus === "console" ? "Engineer's Field Manual" : "SWITCHBOARD"}
        </span>
        <span className="font-mono text-[10px] tracking-[0.14em]">
          {state.stage_completed ? "✓ " : ""}OPEN ▲
        </span>
      </Button>
    </main>
  );
}
