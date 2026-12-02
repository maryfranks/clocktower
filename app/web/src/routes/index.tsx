import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import {
  advanceStage,
  createOrResumeSession,
  executeControlAction,
  getSessionTraces,
} from "@/api/clocktowerClient";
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

const DORMANT_STATE: StageState = {
  stage_id: 1,
  stage_completed: false,
  targets: [...SUBSYSTEM_TARGETS],
  selected_target: SUBSYSTEM_TARGETS[0]!,
  slider_value: 50,
  chamber_logs: [],
  manual: {
    stage_title: "",
    how_to_play: [],
    stage_hints: [],
    real_world_parallel: {
      title: "",
      summary: "",
      completion_takeaway: "",
    },
  },
};

const DORMANT_GAUGES: GaugeReadings = {
  mains_tension: 0,
  resonance_drag: 0,
  reserve_pressure: 0,
};

function formatError(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function deriveWarmFromTraces(traces: TraceWaterfall[]): Set<SubsystemTarget> {
  const warm = new Set<SubsystemTarget>();
  for (const t of [...traces].reverse()) {
    if (t.action === "RESET") warm.clear();
    else if (t.action === "PROBE" && t.status === "OK") warm.add(t.target);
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
    setWarm(deriveWarmFromTraces(r.recent_traces));
    setCalibrated(false);
    setFocus("manual");
    setTab("how");
  }, []);

  useEffect(() => {
    let cancelled = false;
    const saved = sessionStorage.getItem(SESSION_KEY);
    createOrResumeSession(saved ? { session_id: saved } : {})
      .then((r) => {
        if (!cancelled) applySession(r);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(formatError(err, "Failed to initialize Clock Tower session."));
      });
    return () => {
      cancelled = true;
    };
  }, [applySession]);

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
        const t = await getSessionTraces(activeSessionId);
        setTraces(t.traces);
        if (action === "RESET") {
          setWarm(new Set());
          setCalibrated(false);
          setFocus("manual");
          setTab("how");
        } else {
          if (action === "PROBE" && r.latest_trace.status === "OK") {
            setWarm((w) => new Set(w).add(r.latest_trace.target));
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

  const cycle = (d: -1 | 1) =>
    setTarget((t) => SUBSYSTEM_TARGETS[(SUBSYSTEM_TARGETS.indexOf(t) + d + 4) % 4]!);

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
      busy={busy}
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
          <Button
            variant="instrument"
            onClick={() => setError(null)}
            aria-label="Dismiss error"
            className="h-auto px-2 py-0.5 text-[10px] uppercase tracking-[0.1em]"
          >
            DISMISS
          </Button>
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
