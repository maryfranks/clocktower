import type { FieldManualContent } from "./types";

export const SWITCHBOARD_COLD_MANUAL: FieldManualContent = {
  stage_title: "Stage 0 — Waking the Switchboard",
  stage_subtitle: "Initial console wake-up and relay handshake.",
  premise:
    "The harbor master-clock switchboard has been scaled down to zero. Its primary control relay is spinning up from cold dormancy before live telemetry can flow.",
  objective:
    "Wait for the switchboard-room relay to reach WARM status so the console controls unlock and Stage 1 calibration can begin.",
  how_to_play: [
    "The switchboard itself is powered down and warming up from a cold start.",
    "Watch the CRT chamber grid on the console: all four subsystems begin COLD while the initial signal establishes a session.",
    "Once SWITCHBOARD-ROOM reads WARM, the controls unlock and Stage 1 instructions will load here automatically.",
  ],
  stage_hints: [
    "Patience is the first diagnostic tool — a scaled-to-zero service needs a moment to spin up.",
    "If the connection times out, use RETRY in the fault banner at the top of the screen.",
  ],
  real_world_parallel: {
    title: "Serverless Cold Start",
    summary:
      "When a microservice scales to zero, the very first request has to boot the container, initialize the runtime, and open downstream connections before any application work — or trace recording — can begin. Until switchboard-room finishes booting, the console has no session or live telemetry to display.",
    completion_takeaway: "",
  },
};
