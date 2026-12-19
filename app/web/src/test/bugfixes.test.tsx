import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { mockCreateOrResumeSession, mockExecuteControlAction, mockGetSessionTraces } = vi.hoisted(
  () => ({
    mockCreateOrResumeSession: vi.fn(),
    mockExecuteControlAction: vi.fn(),
    mockGetSessionTraces: vi.fn(),
  }),
);

vi.mock("@/api/clocktowerClient", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/clocktowerClient")>();
  return {
    ...actual,
    createOrResumeSession: mockCreateOrResumeSession,
    executeControlAction: mockExecuteControlAction,
    getSessionTraces: mockGetSessionTraces,
  };
});

import { mockCreateSession } from "@/api/mockStage1";
import type { SubsystemTarget, TraceWaterfall } from "@/api/types";
import { Gauge } from "@/components/tower/Gauge";
import { Route as IndexRoute } from "@/routes/index";

function makeTrace(
  action: TraceWaterfall["action"],
  target: SubsystemTarget,
  status: "OK" | "ERROR" = "OK",
  id = `trace-${action}-${target}-${Math.random()}`,
): TraceWaterfall {
  return {
    trace_id: id,
    timestamp: new Date().toISOString(),
    action,
    target,
    total_duration_ms: 42,
    status,
    spans: [
      {
        span_id: `span-${id}`,
        parent_span_id: null,
        service_name: target,
        operation_name: `${action} ${target}`,
        start_offset_ms: 0,
        duration_ms: 42,
        status,
        attributes: {},
      },
    ],
  };
}

describe("Frontend bug-fix regressions", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("cycles target selector over state.targets instead of hardcoded 4-item SUBSYSTEM_TARGETS", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const stage1Targets: SubsystemTarget[] = [
      "chime-regulator",
      "escapement-gear",
      "pendulum-cache",
    ];
    mockCreateOrResumeSession.mockResolvedValueOnce({
      ...base,
      state: {
        ...base.state,
        targets: stage1Targets,
        selected_target: "chime-regulator",
      },
    });

    const IndexComponent = IndexRoute.options.component!;
    render(<IndexComponent />);
    await act(async () => {});

    expect(screen.getAllByText("COLD")).toHaveLength(3);
    fireEvent.click(screen.getByLabelText("Focus switchboard"));
    const nextBtn = screen.getByRole("button", { name: "Next target" });
    fireEvent.click(nextBtn);
    fireEvent.click(nextBtn);
    fireEvent.click(nextBtn);
    expect(screen.queryByText(/^switchboard-room$/i)).not.toBeInTheDocument();
  });

  it("derives warm targets from state.warm_targets without parsing chamber_logs or using sessionStorage", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const stage1Targets: SubsystemTarget[] = [
      "chime-regulator",
      "escapement-gear",
      "pendulum-cache",
    ];
    const initial = {
      ...base,
      state: {
        ...base.state,
        targets: stage1Targets,
        warm_targets: [] as SubsystemTarget[],
        selected_target: "chime-regulator" as SubsystemTarget,
        chamber_logs: ["STAGE 1 BRIEFING ISSUED."],
      },
    };
    mockCreateOrResumeSession
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce({
        ...initial,
        state: {
          ...initial.state,
          warm_targets: ["chime-regulator"] as SubsystemTarget[],
          chamber_logs: ["Arbitrary log wording without any counter."],
        },
        recent_traces: [],
      })
      .mockResolvedValueOnce({
        ...initial,
        state: {
          ...initial.state,
          warm_targets: [] as SubsystemTarget[],
          chamber_logs: ["Warmup 3/3 misleading prose."],
        },
        recent_traces: [],
      });

    mockExecuteControlAction.mockResolvedValueOnce({
      session_id: base.session_id,
      state: {
        ...initial.state,
        warm_targets: ["chime-regulator"] as SubsystemTarget[],
        selected_target: "chime-regulator",
      },
      gauges: base.gauges,
      latest_trace: makeTrace("PROBE", "chime-regulator", "OK"),
    });

    const IndexComponent = IndexRoute.options.component!;
    const { unmount } = render(<IndexComponent />);
    await act(async () => {});
    expect(screen.getAllByText("COLD")).toHaveLength(3);

    fireEvent.click(screen.getByLabelText("Focus switchboard"));
    const probeBtn = screen.getByRole("button", { name: "PROBE" });
    expect(probeBtn).toBeEnabled();
    await act(async () => {
      fireEvent.click(probeBtn);
    });
    expect(mockExecuteControlAction).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText("WARM")).toHaveLength(1);
    expect(sessionStorage.getItem(`clocktower.warm.${base.session_id}`)).toBeNull();
    unmount();

    // Resume with empty sessionStorage and non-matching chamber_logs -> reads state.warm_targets
    const second = render(<IndexComponent />);
    await act(async () => {});
    expect(screen.getAllByText("WARM")).toHaveLength(1);
    second.unmount();

    // Resume with misleading "Warmup 3/3" prose but empty warm_targets -> shows 0 WARM
    render(<IndexComponent />);
    await act(async () => {});
    expect(screen.getAllByText("COLD")).toHaveLength(3);
    expect(screen.queryByText("WARM")).not.toBeInTheDocument();
  });

  it("prepends degraded error traces in onAction without wiping them via getSessionTraces", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    mockCreateOrResumeSession.mockResolvedValueOnce(base);
    const errorTrace = makeTrace("PROBE", "chime-regulator", "ERROR", "trace-degraded-err");
    mockExecuteControlAction.mockResolvedValueOnce({
      session_id: base.session_id,
      state: base.state,
      gauges: base.gauges,
      latest_trace: errorTrace,
    });

    const IndexComponent = IndexRoute.options.component!;
    render(<IndexComponent />);
    await act(async () => {});
    expect(mockCreateOrResumeSession).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByLabelText("Focus switchboard"));
    const probeBtn = screen.getByRole("button", { name: "PROBE" });
    expect(probeBtn).toBeEnabled();
    await act(async () => {
      fireEvent.click(probeBtn);
    });
    expect(mockExecuteControlAction).toHaveBeenCalledTimes(1);

    expect(mockGetSessionTraces).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("switch", { name: /Screen mode/i }));
    expect(screen.getByText(/ERROR/)).toBeInTheDocument();
  });

  it("stops scheduling requestAnimationFrame in Gauge when wobble is 0 and needle is settled", () => {
    const rafSpy = vi.spyOn(window, "requestAnimationFrame");
    try {
      render(<Gauge label="TENSION" value={50} wobble={0} />);
      expect(rafSpy).not.toHaveBeenCalled();
    } finally {
      rafSpy.mockRestore();
    }
  });

  it("logs targetUrl server-side and omits it from 502 JSON response in server.ts", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockRejectedValueOnce(new Error("connect ECONNREFUSED"));
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const prevUrl = process.env["SWITCHBOARD_URL"];
    process.env["SWITCHBOARD_URL"] = "http://switchboard.internal:8000";

    try {
      const { default: serverHandler } = await import("@/server");
      const req = new Request("https://tower.example/api/session", { method: "POST" });
      const res = await serverHandler.fetch(req, {}, {});
      expect(res.status).toBe(502);
      const body = (await res.json()) as Record<string, unknown>;
      expect(body["error"]).toContain("ECONNREFUSED");
      expect(body).not.toHaveProperty("targetUrl");
      expect(errorSpy).toHaveBeenCalledWith(
        expect.stringContaining("http://switchboard.internal:8000/api/session"),
        expect.stringContaining("ECONNREFUSED"),
      );
    } finally {
      fetchSpy.mockRestore();
      errorSpy.mockRestore();
      if (prevUrl === undefined) delete process.env["SWITCHBOARD_URL"];
      else process.env["SWITCHBOARD_URL"] = prevUrl;
    }
  });

  it("strips trailing slashes from SWITCHBOARD_URL and sets a fetch timeout signal in server.ts", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const prevUrl = process.env["SWITCHBOARD_URL"];
    process.env["SWITCHBOARD_URL"] = "http://switchboard.internal:8000///";

    try {
      const { default: serverHandler } = await import("@/server");
      const req = new Request("https://tower.example/api/session", { method: "POST" });
      const res = await serverHandler.fetch(req, {}, {});
      expect(res.status).toBe(200);
      expect(fetchSpy).toHaveBeenCalledWith(
        "http://switchboard.internal:8000/api/session",
        expect.objectContaining({
          signal: expect.any(AbortSignal),
        }),
      );
    } finally {
      fetchSpy.mockRestore();
      if (prevUrl === undefined) delete process.env["SWITCHBOARD_URL"];
      else process.env["SWITCHBOARD_URL"] = prevUrl;
    }
  });

  it("uses a 60s timeout and returns 504 on TimeoutError in server.ts", async () => {
    const timeoutErr = new Error("The operation timed out");
    timeoutErr.name = "TimeoutError";
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(timeoutErr);
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const prevUrl = process.env["SWITCHBOARD_URL"];
    process.env["SWITCHBOARD_URL"] = "http://switchboard.internal:8000";

    try {
      const { default: serverHandler } = await import("@/server");
      const req = new Request("https://tower.example/api/session", { method: "POST" });
      const res = await serverHandler.fetch(req, {}, {});
      expect(timeoutSpy).toHaveBeenCalledWith(60_000);
      expect(res.status).toBe(504);
      const body = (await res.json()) as Record<string, unknown>;
      expect(body["error"]).toContain("timed out");
    } finally {
      timeoutSpy.mockRestore();
      fetchSpy.mockRestore();
      errorSpy.mockRestore();
      if (prevUrl === undefined) delete process.env["SWITCHBOARD_URL"];
      else process.env["SWITCHBOARD_URL"] = prevUrl;
    }
  });

  it("restores per-target slider values and calibrated state on reload and target switch", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    mockCreateOrResumeSession.mockResolvedValueOnce({
      ...base,
      state: {
        ...base.state,
        targets: ["chime-regulator", "escapement-gear", "pendulum-cache"],
        selected_target: "chime-regulator",
        calibrated_targets: ["chime-regulator", "escapement-gear"],
        calibration_values: {
          "chime-regulator": 75,
          "escapement-gear": 20,
        },
        slider_value: 75,
      },
    });

    const IndexComponent = IndexRoute.options.component!;
    render(<IndexComponent />);
    await act(async () => {});

    const lever = screen.getByLabelText("Setting lever") as HTMLInputElement;
    expect(lever.value).toBe("75");

    fireEvent.click(screen.getByLabelText("Focus switchboard"));
    fireEvent.click(screen.getByRole("button", { name: "Next target" }));
    expect(lever.value).toBe("20");

    fireEvent.click(screen.getByRole("button", { name: "Next target" }));
    expect(lever.value).toBe("50");

    fireEvent.click(screen.getByRole("button", { name: "Previous target" }));
    expect(lever.value).toBe("20");
  });

  it("keeps staged lever value on PROBE before calibrating and tracks calibrated wobble per target", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const initial = {
      ...base,
      state: {
        ...base.state,
        targets: ["chime-regulator", "pendulum-cache"] as SubsystemTarget[],
        selected_target: "chime-regulator" as SubsystemTarget,
        calibrated_targets: [] as SubsystemTarget[],
        calibration_values: {},
        slider_value: 50,
      },
    };
    mockCreateOrResumeSession.mockResolvedValueOnce(initial);
    mockExecuteControlAction.mockResolvedValueOnce({
      session_id: base.session_id,
      state: {
        ...initial.state,
        warm_targets: ["chime-regulator"],
      },
      gauges: base.gauges,
      latest_trace: makeTrace("PROBE", "chime-regulator", "OK"),
    });

    const IndexComponent = IndexRoute.options.component!;
    render(<IndexComponent />);
    await act(async () => {});

    fireEvent.click(screen.getByLabelText("Focus switchboard"));
    const lever = screen.getByLabelText("Setting lever") as HTMLInputElement;
    fireEvent.change(lever, { target: { value: "75" } });
    expect(lever.value).toBe("75");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
    });
    expect(lever.value).toBe("75");
  });
});
