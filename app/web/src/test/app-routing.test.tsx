import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { createRouter, rootRouteId } from "@tanstack/react-router";
import { describe, expect, it, vi } from "vitest";

import { routeTree } from "@/routeTree.gen";
import { Route as IndexRoute } from "@/routes/index";
import * as clocktowerClient from "@/api/clocktowerClient";
import { mockCreateSession } from "@/api/mockStage1";

describe("App routing and workspace integration", () => {
  it("matches a page for / instead of falling back to not found", () => {
    const router = createRouter({ routeTree, context: { queryClient: new QueryClient() } });

    const matches = router.matchRoutes("/");

    expect(matches.at(-1)?.routeId).not.toBe(rootRouteId);
  });

  it("initializes session, toggles focus with Escape/click, and runs puzzle actions end-to-end", async () => {
    vi.useFakeTimers();
    sessionStorage.clear();
    try {
      const IndexComponent = IndexRoute.options.component!;
      render(<IndexComponent />);

      expect(sessionStorage.getItem("clocktower.session")).toBeNull();

      expect(screen.getByText(/Stage 1 — Wake the Tower/i)).toBeInTheDocument();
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
      expect(screen.getByText(/Stage 1 — Wake the Tower/i)).toBeInTheDocument();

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

      expect(screen.getAllByText("COLD")).toHaveLength(4);
      fireEvent.click(screen.getByRole("button", { name: "Next target" }));

      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
      });

      expect(
        screen.getByText(/PROBE CHIME-REGULATOR: WARM RESPONSE RECORDED\./i),
      ).toBeInTheDocument();
      expect(screen.getAllByText("WARM")).toHaveLength(1);
      expect(screen.getAllByText("COLD")).toHaveLength(3);
    } finally {
      createSpy.mockRestore();
      actionSpy.mockRestore();
      tracesSpy.mockRestore();
    }
  });
});
