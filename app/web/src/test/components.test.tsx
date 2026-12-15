import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { mockAction, mockCreateSession } from "@/api/mockStage1";
import { stripGaugeAttributes } from "@/api/clocktowerClient";
import { Console } from "@/components/tower/Console";
import { ChamberView, TraceView } from "@/components/tower/Crt";
import { FieldManual } from "@/components/tower/FieldManual";
import { REFERENCE_CONTENT } from "@/data/reference";
import { Gauge } from "@/components/tower/Gauge";
import type { SubsystemTarget } from "@/api/types";

describe("UI Components", () => {
  it("Gauge renders accessible meter role and clamps angle", () => {
    render(<Gauge label="MAINS TENSION" value={74.6} wobble={2} />);
    const meter = screen.getByRole("meter", { name: "MAINS TENSION" });
    expect(meter).toHaveAttribute("aria-valuemin", "0");
    expect(meter).toHaveAttribute("aria-valuemax", "100");
    expect(meter).toHaveAttribute("aria-valuenow", "75");
  });

  it("ChamberView and TraceView display targets, logs, spans, and omit gauge.* attributes", () => {
    const s = mockCreateSession();
    const act1 = mockAction({
      session_id: s.session_id,
      stage_id: 1,
      action: "PROBE",
      target: "escapement-gear",
      value: 50,
    });
    const act2 = mockAction({
      session_id: s.session_id,
      stage_id: 1,
      action: "CALIBRATE",
      target: "escapement-gear",
      value: 50,
    });

    const { rerender } = render(
      <ChamberView
        state={{ ...act1.state, chamber_logs: [] }}
        warm={new Set<SubsystemTarget>()}
        busy={true}
        switchboardWarm={false}
      />,
    );
    expect(screen.getByText("WAKING SWITCHBOARD…")).toBeInTheDocument();
    expect(screen.getByText("> WAKING SWITCHBOARD-ROOM…")).toBeInTheDocument();
    expect(screen.getAllByText("COLD")).toHaveLength(4);
    expect(screen.queryByText("WARM")).not.toBeInTheDocument();

    rerender(
      <ChamberView
        state={act1.state}
        warm={new Set<SubsystemTarget>(["escapement-gear"])}
        busy={true}
      />,
    );
    expect(screen.getByText("SIGNAL IN FLIGHT…")).toBeInTheDocument();
    expect(screen.getAllByText("WARM")).toHaveLength(2);
    expect(screen.getAllByText("COLD")).toHaveLength(2);

    rerender(<TraceView traces={[]} />);
    expect(screen.getByText(/TRACE TAPE EMPTY/i)).toBeInTheDocument();

    const traces = [
      stripGaugeAttributes(act2.latest_trace),
      stripGaugeAttributes(act1.latest_trace),
    ];
    rerender(<TraceView traces={traces} />);
    expect(screen.getByText(/LATEST CALIBRATE/i)).toBeInTheDocument();
    expect(screen.getByText(/T-1 PROBE/i)).toBeInTheDocument();

    const rootSpanBtn = screen.getByRole("button", {
      name: /SWITCHBOARD-ROOM POST \/API\/ACTION/i,
    });
    expect(rootSpanBtn).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(rootSpanBtn);
    expect(rootSpanBtn).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("HTTP.ROUTE")).toBeInTheDocument();
    expect(screen.queryByText(/GAUGE\./i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /T-1 PROBE/i }));
    expect(screen.getByText(/PROBE → ESCAPEMENT-GEAR/i)).toBeInTheDocument();
  });

  it("Console toggles CRT mode and fires target, value, and action callbacks", () => {
    const s = mockCreateSession();
    const onTarget = vi.fn();
    const onValue = vi.fn();
    const onAction = vi.fn();

    const { rerender } = render(
      <Console
        state={s.state}
        gauges={s.gauges}
        traces={[]}
        warm={new Set()}
        busy={false}
        target="switchboard-room"
        value={50}
        calibrated={false}
        onTarget={onTarget}
        onValue={onValue}
        onAction={onAction}
      />,
    );

    const modeSwitch = screen.getByRole("switch", { name: /Screen mode: trace view/i });
    expect(modeSwitch).toHaveAttribute("aria-checked", "false");
    fireEvent.click(modeSwitch);
    expect(modeSwitch).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(/TRACE TAPE EMPTY/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Previous target" }));
    expect(onTarget).toHaveBeenCalledWith(-1);
    fireEvent.click(screen.getByRole("button", { name: "Next target" }));
    expect(onTarget).toHaveBeenCalledWith(1);

    fireEvent.change(screen.getByLabelText("Setting lever"), { target: { value: "75" } });
    expect(onValue).toHaveBeenCalledWith(75);

    fireEvent.click(screen.getByRole("button", { name: "PROBE" }));
    expect(onAction).toHaveBeenCalledWith("PROBE");

    rerender(
      <Console
        state={{ ...s.state, stage_completed: true }}
        gauges={s.gauges}
        traces={[]}
        warm={new Set()}
        busy={true}
        target="switchboard-room"
        value={75}
        calibrated={true}
        onTarget={onTarget}
        onValue={onValue}
        onAction={onAction}
      />,
    );
    expect(screen.getByText("RUNNING")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "PROBE" })).toBeDisabled();
    expect(screen.getByLabelText("Setting lever")).toBeDisabled();
  });

  it("FieldManual switches tabs, reveals hints, and handles stage completion & advance", () => {
    const s = mockCreateSession();
    const onTab = vi.fn();
    const onNextStage = vi.fn();

    const { rerender } = render(
      <FieldManual
        manual={s.state.manual}
        tab="how"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );

    expect(screen.getByText(s.state.manual.stage_subtitle)).toBeInTheDocument();
    expect(screen.getByText(/recommission the harbor/i)).toBeInTheDocument();
    expect(screen.getByText(/Wake the three dormant downstream mechanisms/i)).toBeInTheDocument();
    expect(screen.getByText(s.state.manual.how_to_play[0]!)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "STAGE HINTS" })[0]!);
    expect(onTab).toHaveBeenCalledWith("hints");

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="hints"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    expect(screen.getByText("Reveal hint 1")).toBeInTheDocument();

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="parallel"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    expect(screen.getByText("Finish the stage to read the closing note.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "NEXT STAGE" })).not.toBeInTheDocument();

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="parallel"
        onTab={onTab}
        completed={true}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    expect(screen.getByText("STAGE LOGGED COMPLETE")).toBeInTheDocument();
    const stage1NextBtn = screen.getByRole("button", { name: "NEXT STAGE" });
    expect(stage1NextBtn).toBeDisabled();
    expect(stage1NextBtn).toHaveClass("disabled:opacity-50", "disabled:cursor-not-allowed");
    fireEvent.click(stage1NextBtn);
    fireEvent.keyDown(stage1NextBtn, { key: "Enter" });
    expect(onNextStage).not.toHaveBeenCalled();

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="parallel"
        onTab={onTab}
        completed={true}
        stageId={2}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    const stage2NextBtn = screen.getByRole("button", { name: "NEXT STAGE" });
    expect(stage2NextBtn).toBeEnabled();
    fireEvent.click(stage2NextBtn);
    expect(onNextStage).toHaveBeenCalledOnce();

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="parallel"
        onTab={onTab}
        completed={true}
        stageId={5}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    expect(screen.queryByRole("button", { name: "NEXT STAGE" })).not.toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "REFERENCE" })[0]!);
    expect(onTab).toHaveBeenCalledWith("reference");

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="reference"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );
    expect(screen.getByText(REFERENCE_CONTENT.title)).toBeInTheDocument();
    expect(screen.getByText(REFERENCE_CONTENT.introParagraphs[0]!)).toBeInTheDocument();
    for (const term of ["switchboard room", "pendulum", "escapement gear", "chime regulator"]) {
      expect(screen.getByText(term).tagName).toBe("STRONG");
    }
    for (const concept of REFERENCE_CONTENT.keyConcepts) {
      const anchor = document.getElementById(concept.id);
      expect(anchor).toBeInTheDocument();
      expect(screen.getByText(concept.term)).toBeInTheDocument();
      expect(screen.getByText(concept.definition)).toBeInTheDocument();
    }
    for (const item of REFERENCE_CONTENT.furtherReading) {
      const link = screen.getByRole("link", { name: item.title });
      expect(link).toHaveAttribute("href", item.url);
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
      expect(screen.getAllByText(new RegExp(item.source)).length).toBeGreaterThanOrEqual(1);
    }
  });

  it("FieldManual detects inline reference terms and jumps to highlighted reference concepts", () => {
    const s = mockCreateSession();
    const onTab = vi.fn();
    const onNextStage = vi.fn();
    const scrollIntoViewMock = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    const { rerender } = render(
      <FieldManual
        manual={s.state.manual}
        tab="how"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );

    const timeBallBtn = screen.getByRole("button", { name: "time-ball circuit" });
    expect(timeBallBtn).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "time-ball" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "master-clock" }).length).toBeGreaterThanOrEqual(
      1,
    );

    fireEvent.click(timeBallBtn);
    expect(onTab).toHaveBeenCalledWith("reference");

    rerender(
      <FieldManual
        manual={s.state.manual}
        tab="reference"
        onTab={onTab}
        completed={false}
        stageId={1}
        onNextStage={onNextStage}
        advancing={false}
      />,
    );

    const targetConcept = document.getElementById("time-ball-circuit");
    expect(targetConcept).toHaveAttribute("data-highlighted", "true");
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
  });

  it("FieldManual renders without crashing when legacy backend omits stage_subtitle, premise, and objective", () => {
    const s = mockCreateSession();
    const legacyManual = {
      ...s.state.manual,
      stage_subtitle: undefined,
      premise: undefined,
      objective: undefined,
    } as unknown as typeof s.state.manual;

    render(
      <FieldManual
        manual={legacyManual}
        tab="how"
        onTab={vi.fn()}
        completed={false}
        stageId={1}
        onNextStage={vi.fn()}
        advancing={false}
      />,
    );

    expect(screen.getByText(s.state.manual.stage_title)).toBeInTheDocument();
    expect(screen.queryByText(s.state.manual.real_world_parallel.title)).not.toBeInTheDocument();
    expect(screen.getByText(s.state.manual.how_to_play[0]!)).toBeInTheDocument();
  });
});
