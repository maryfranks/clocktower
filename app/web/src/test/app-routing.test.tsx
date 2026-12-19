import { act, fireEvent, render, screen } from "@testing-library/react";
import { createRouter, rootRouteId } from "@tanstack/react-router";
import { describe, expect, it, vi } from "vitest";

import { routeTree } from "@/routeTree.gen";
import { Route as IndexRoute } from "@/routes/index";
import * as clocktowerClient from "@/api/clocktowerClient";
import { mockCreateSession } from "@/api/mockStage1";

describe("App routing and workspace integration", () => {
  it("matches a page for / instead of falling back to not found", () => {
    const router = createRouter({ routeTree });

    const matches = router.matchRoutes("/");

    expect(matches.at(-1)?.routeId).not.toBe(rootRouteId);
  });

  it("initializes session, toggles focus with Escape/click, and runs puzzle actions end-to-end", async () => {
    vi.useFakeTimers();
    sessionStorage.clear();
    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(150);
      });

      expect(sessionStorage.getItem("clocktower.session")).toMatch(/^sess-/);

      expect(screen.getByText("Stage 1: Wake the Tower")).toBeInTheDocument();
      expect(screen.getByLabelText("Focus switchboard")).toBeInTheDocument();

      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.getByLabelText("Focus field manual")).toBeInTheDocument();

      for (let i = 0; i < 4; i++) {
        fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
        await act(async () => {
          await vi.advanceTimersByTimeAsync(2300);
        });
        fireEvent.click(screen.getByRole("button", { name: "Next target" }));
      }
      expect(screen.getAllByText("WARM")).toHaveLength(4);
      expect(screen.queryByText("COLD")).not.toBeInTheDocument();

      fireEvent.change(screen.getByLabelText("Setting lever"), { target: { value: "75" } });
      fireEvent.click(screen.getByRole("button", { name: "CALIBRATE" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(200);
      });

      fireEvent.click(screen.getByRole("button", { name: "ENGAGE" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(200);
      });

      expect(screen.getByText("STAGE LOGGED COMPLETE")).toBeInTheDocument();

      const nextBtn = screen.getByRole("button", { name: "NEXT STAGE" });
      expect(nextBtn).toBeDisabled();
      fireEvent.click(nextBtn);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(200);
      });
      expect(screen.getByText("Stage 1: Wake the Tower")).toBeInTheDocument();

      fireEvent.click(screen.getByLabelText("Focus switchboard"));
      fireEvent.click(screen.getByRole("button", { name: "RESET" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(200);
      });
      expect(screen.getByLabelText("Focus switchboard")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("updates subsystem warmth from /api/action trace even without mock tick span names", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const probeTrace = {
      trace_id: "trace-live-probe",
      timestamp: new Date().toISOString(),
      action: "PROBE" as const,
      target: "chime-regulator" as const,
      total_duration_ms: 55,
      status: "OK" as const,
      spans: [
        {
          span_id: "span-root",
          parent_span_id: null,
          service_name: "chime-regulator",
          operation_name: "POST /internal/regulate (PROBE)",
          start_offset_ms: 0,
          duration_ms: 55,
          status: "OK" as const,
          attributes: { "action.type": "PROBE", "action.target": "chime-regulator" },
        },
        {
          span_id: "span-child",
          parent_span_id: "span-root",
          service_name: "chime-regulator",
          operation_name: "probe.chime-regulator",
          start_offset_ms: 10,
          duration_ms: 35,
          status: "OK" as const,
          attributes: { "container.cold_start": false, "target.warm": true },
        },
      ],
    };

    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockResolvedValueOnce(base);
    const actionSpy = vi.spyOn(clocktowerClient, "executeControlAction").mockResolvedValueOnce({
      session_id: base.session_id,
      state: {
        ...base.state,
        warm_targets: ["chime-regulator"],
        selected_target: "chime-regulator",
        chamber_logs: [
          ...base.state.chamber_logs,
          "PROBE CHIME-REGULATOR: WARM RESPONSE RECORDED.",
        ],
      },
      gauges: base.gauges,
      latest_trace: probeTrace,
    });
    const tracesSpy = vi.spyOn(clocktowerClient, "getSessionTraces").mockResolvedValueOnce({
      session_id: base.session_id,
      traces: [probeTrace],
    });

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      await act(async () => {});

      expect(createSpy).toHaveBeenCalledWith({});
      expect(screen.getAllByText("WARM")).toHaveLength(1);
      expect(screen.getAllByText("COLD")).toHaveLength(3);
      fireEvent.click(screen.getByRole("button", { name: "Next target" }));

      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
      });

      expect(
        screen.getByText(/PROBE CHIME-REGULATOR: WARM RESPONSE RECORDED\./i),
      ).toBeInTheDocument();
      expect(screen.getAllByText("WARM")).toHaveLength(2);
      expect(screen.getAllByText("COLD")).toHaveLength(2);
      expect(tracesSpy).not.toHaveBeenCalled();
    } finally {
      createSpy.mockRestore();
      actionSpy.mockRestore();
      tracesSpy.mockRestore();
    }
  });

  it("displays cold switchboard state while booting and recovers via retry when initial load fails", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    let rejectFirst!: (err: Error) => void;
    const firstAttempt = new Promise<typeof base>((_, reject) => {
      rejectFirst = reject;
    });
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockReturnValueOnce(firstAttempt)
      .mockResolvedValueOnce(base);

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      // While switchboard-room is cold-starting, all 4 chambers are COLD, cold manual is shown, and controls are disabled
      expect(screen.getByText("Stage 0 — Waking the Switchboard")).toBeInTheDocument();
      expect(screen.getByText("Initial console wake-up and relay handshake.")).toBeInTheDocument();
      expect(screen.getByText("WAKING SWITCHBOARD…")).toBeInTheDocument();
      expect(screen.getAllByText("COLD")).toHaveLength(4);
      expect(screen.queryByText("WARM")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "PROBE" })).toBeDisabled();
      expect(screen.getByLabelText("Setting lever")).toBeDisabled();

      await act(async () => {
        rejectFirst(new Error("Network unreachable"));
      });

      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent(/Network unreachable/i);
      expect(screen.getByText("SWITCHBOARD COLD")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "PROBE" })).toBeDisabled();

      // Clicking RETRY recovers and transitions to Stage 1
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Retry connection" }));
      });

      expect(createSpy).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByText("Stage 1: Wake the Tower")).toBeInTheDocument();
      expect(screen.getAllByText("WARM")).toHaveLength(1);
      expect(screen.getAllByText("COLD")).toHaveLength(3);
      expect(screen.getByRole("button", { name: "PROBE" })).toBeEnabled();
    } finally {
      createSpy.mockRestore();
    }
  });

  it("displays and dismisses error alert when initial session load fails", async () => {
    sessionStorage.clear();
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockRejectedValueOnce(new Error("Network unreachable"));

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      await act(async () => {});

      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent(/Network unreachable/i);
      expect(screen.getByRole("button", { name: "PROBE" })).toBeDisabled();

      fireEvent.click(screen.getByRole("button", { name: "Dismiss error" }));
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      createSpy.mockRestore();
    }
  });

  it("displays error alert without crashing when control action fails", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockResolvedValueOnce(base);
    const actionSpy = vi
      .spyOn(clocktowerClient, "executeControlAction")
      .mockRejectedValueOnce(new Error("503 Service Unavailable"));

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);
      await act(async () => {});

      fireEvent.click(screen.getByLabelText("Focus switchboard"));
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
      });

      expect(screen.getByRole("alert")).toHaveTextContent(/503 Service Unavailable/i);
      expect(screen.getByRole("button", { name: "PROBE" })).toBeEnabled();
    } finally {
      createSpy.mockRestore();
      actionSpy.mockRestore();
    }
  });

  it("displays error alert without crashing when stage advancement fails", async () => {
    sessionStorage.clear();
    const base = mockCreateSession();
    const stage2Done = {
      ...base,
      state: {
        ...base.state,
        stage_id: 2,
        stage_completed: true,
        manual: { ...base.state.manual, stage_title: "Stage 2" },
      },
    };
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockResolvedValueOnce(stage2Done);
    const advanceSpy = vi
      .spyOn(clocktowerClient, "advanceStage")
      .mockRejectedValueOnce(new Error("500 Internal Server Error"));

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);
      await act(async () => {});

      const nextBtn = screen.getByRole("button", { name: "NEXT STAGE" });
      expect(nextBtn).toBeEnabled();

      await act(async () => {
        fireEvent.click(nextBtn);
      });

      expect(screen.getByRole("alert")).toHaveTextContent(/500 Internal Server Error/i);
      expect(screen.getByRole("button", { name: "NEXT STAGE" })).toBeEnabled();
    } finally {
      createSpy.mockRestore();
      advanceSpy.mockRestore();
    }
  });

  it("stays on Stage 0 and retries automatically on transient 502/503/504 until Stage 1 wakes", async () => {
    vi.useFakeTimers();
    sessionStorage.clear();
    const base = mockCreateSession();
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockRejectedValueOnce(new Error("502 Bad Gateway"))
      .mockRejectedValueOnce(new Error("504 Gateway Timeout"))
      .mockResolvedValueOnce(base);

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      await act(async () => {
        await Promise.resolve();
      });

      expect(createSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByText("Stage 0 — Waking the Switchboard")).toBeInTheDocument();
      expect(screen.getByText("WAKING SWITCHBOARD…")).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500);
      });
      expect(createSpy).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByText("Stage 0 — Waking the Switchboard")).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      expect(createSpy).toHaveBeenCalledTimes(3);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByText("Stage 1: Wake the Tower")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "PROBE" })).toBeEnabled();
    } finally {
      createSpy.mockRestore();
      vi.useRealTimers();
    }
  });

  it("shows SIGNAL FAULT after exhausting transient cold-start retries", async () => {
    vi.useFakeTimers();
    sessionStorage.clear();
    const createSpy = vi
      .spyOn(clocktowerClient, "createOrResumeSession")
      .mockRejectedValue(new Error("502 Bad Gateway"));

    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });

      expect(createSpy).toHaveBeenCalledTimes(4);
      expect(screen.getByRole("alert")).toHaveTextContent(/502 Bad Gateway/i);
      expect(screen.getByRole("button", { name: "Retry connection" })).toBeEnabled();
    } finally {
      createSpy.mockRestore();
      vi.useRealTimers();
    }
  });
});
