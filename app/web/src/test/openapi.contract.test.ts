import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { mockAction, mockCreateSession, mockTraces } from "@/api/mockStage1";
import { SUBSYSTEM_TARGETS } from "@/api/types";
import {
  OpenAPIValidationError,
  loadOpenApiSpec,
  resolveSchemaRef,
  validateSchema,
} from "./openapiValidator";

const TYPES_PATH = fileURLToPath(new URL("../api/types.ts", import.meta.url));
const spec = loadOpenApiSpec();

function extractInterfaceFields(source: string, interfaceName: string): Set<string> {
  const match = source.match(new RegExp(`export interface ${interfaceName} \\{([\\s\\S]*?)\\}`));
  if (!match) {
    throw new Error(`Interface ${interfaceName} not found in src/api/types.ts`);
  }
  const fields = new Set<string>();
  for (const line of match[1]!.split(/\r?\n/)) {
    const fieldMatch = line.match(/^\s*([a-zA-Z0-9_]+)\??:/);
    if (fieldMatch) fields.add(fieldMatch[1]!);
  }
  return fields;
}

describe("OpenAPI contract validation (app/web)", () => {
  it("aligns SUBSYSTEM_TARGETS and src/api/types.ts interfaces with openapi.yaml", () => {
    const targetSchema = resolveSchemaRef(spec, "#/components/schemas/SubsystemTarget");
    expect(SUBSYSTEM_TARGETS).toEqual(targetSchema["enum"]);

    const typesSource = readFileSync(TYPES_PATH, "utf8");
    const interfaces = [
      "GaugeReadings",
      "Span",
      "TraceWaterfall",
      "RealWorldParallel",
      "FieldManualContent",
      "StageState",
      "SessionRequest",
      "SessionResponse",
      "ActionRequest",
      "ActionResponse",
      "TracesResponse",
      "CachedSessionState",
    ];
    for (const name of interfaces) {
      const schema = resolveSchemaRef(spec, `#/components/schemas/${name}`);
      const tsFields = extractInterfaceFields(typesSource, name);
      const required = Array.isArray(schema["required"]) ? (schema["required"] as string[]) : [];
      for (const req of required) {
        expect(tsFields.has(req), `${name} missing required field '${req}' in types.ts`).toBe(
          true,
        );
      }
      const properties =
        typeof schema["properties"] === "object" && schema["properties"] !== null
          ? Object.keys(schema["properties"] as Record<string, unknown>)
          : [];
      for (const field of tsFields) {
        expect(
          properties.includes(field),
          `${name} has unknown field '${field}' not in openapi.yaml`,
        ).toBe(true);
      }
    }
  });

  it("validates mockStage1 session, action, and trace payloads against openapi.yaml", () => {
    const session = mockCreateSession();
    validateSchema("SessionResponse", session, spec);

    for (const target of SUBSYSTEM_TARGETS) {
      const probeReq = {
        session_id: session.session_id,
        stage_id: 1,
        action: "PROBE" as const,
        target,
        value: 50,
      };
      validateSchema("ActionRequest", probeReq, spec);
      const probeRes = mockAction(probeReq);
      validateSchema("ActionResponse", probeRes, spec);
    }

    const calReq = {
      session_id: session.session_id,
      stage_id: 1,
      action: "CALIBRATE" as const,
      target: "switchboard-room" as const,
      value: 75,
    };
    validateSchema("ActionRequest", calReq, spec);
    validateSchema("ActionResponse", mockAction(calReq), spec);

    const engageReq = {
      session_id: session.session_id,
      stage_id: 1,
      action: "ENGAGE" as const,
      target: "switchboard-room" as const,
      value: 75,
    };
    validateSchema("ActionRequest", engageReq, spec);
    validateSchema("ActionResponse", mockAction(engageReq), spec);

    validateSchema("TracesResponse", mockTraces(session.session_id), spec);
  });

  it("rejects mismatched fields, missing required properties, invalid enums, and bad steps", () => {
    expect(() =>
      validateSchema(
        "ActionRequest",
        {
          session_id: "s1",
          stage_id: 1,
          action: "PROBE",
          target: "switchboard-room",
          value: 50,
          unexpected: true,
        },
        spec,
      ),
    ).toThrow(OpenAPIValidationError);

    expect(() =>
      validateSchema(
        "ActionRequest",
        {
          session_id: "s1",
          stage_id: 1,
          action: "PROBE",
          target: "switchboard-room",
        },
        spec,
      ),
    ).toThrow(/missing required property 'value'/);

    expect(() =>
      validateSchema(
        "ActionRequest",
        {
          session_id: "s1",
          stage_id: 1,
          action: "INVALID_ACTION",
          target: "switchboard-room",
          value: 50,
        },
        spec,
      ),
    ).toThrow(/not in enum/);

    expect(() =>
      validateSchema(
        "ActionRequest",
        {
          session_id: "s1",
          stage_id: 1,
          action: "PROBE",
          target: "switchboard-room",
          value: 42,
        },
        spec,
      ),
    ).toThrow(/multipleOf 5/);
  });
});
