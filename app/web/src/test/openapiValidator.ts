import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const OPENAPI_PATH = fileURLToPath(new URL("../../../../openapi.yaml", import.meta.url));

type YamlToken = [number, string];
type JsonObject = Record<string, unknown>;

export class OpenAPIValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OpenAPIValidationError";
  }
}

function stripComment(line: string): string {
  let inSingle = false;
  let inDouble = false;
  let escaped = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!;
    if (escaped) {
      escaped = false;
      continue;
    }
    if (ch === "\\" && inDouble) {
      escaped = true;
      continue;
    }
    if (ch === "'" && !inDouble) {
      inSingle = !inSingle;
    } else if (ch === '"' && !inSingle) {
      inDouble = !inDouble;
    } else if (ch === "#" && !inSingle && !inDouble && (i === 0 || /\s/.test(line[i - 1]!))) {
      return line.slice(0, i).trimEnd();
    }
  }
  return line.trimEnd();
}

function tokenizeYaml(text: string): YamlToken[] {
  const tokens: YamlToken[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const cleaned = stripComment(raw);
    if (!cleaned.trim()) continue;
    const indent = cleaned.length - cleaned.trimStart().length;
    tokens.push([indent, cleaned.trimStart()]);
  }
  return tokens;
}

function splitFlow(content: string): string[] {
  const parts: string[] = [];
  let buf = "";
  let inSingle = false;
  let inDouble = false;
  let depth = 0;
  for (const ch of content) {
    if (ch === "'" && !inDouble) {
      inSingle = !inSingle;
    } else if (ch === '"' && !inSingle) {
      inDouble = !inDouble;
    } else if (!inSingle && !inDouble) {
      if (ch === "[" || ch === "{") depth += 1;
      else if (ch === "]" || ch === "}") depth -= 1;
      else if (ch === "," && depth === 0) {
        const item = buf.trim();
        if (item) parts.push(item);
        buf = "";
        continue;
      }
    }
    buf += ch;
  }
  const tail = buf.trim();
  if (tail) parts.push(tail);
  return parts;
}

function parseScalar(raw: string): unknown {
  const text = raw.trim();
  if (!text) return null;
  if (text === "{}") return {};
  if (text === "[]") return [];
  if (text.startsWith("[") && text.endsWith("]")) {
    return splitFlow(text.slice(1, -1)).map(parseScalar);
  }
  if (text.length >= 2 && text.startsWith('"') && text.endsWith('"')) {
    return text.slice(1, -1).replace(/\\"/g, '"').replace(/\\\\/g, "\\");
  }
  if (text.length >= 2 && text.startsWith("'") && text.endsWith("'")) {
    return text.slice(1, -1).replace(/''/g, "'");
  }
  const lower = text.toLowerCase();
  if (lower === "true") return true;
  if (lower === "false") return false;
  if (lower === "null" || lower === "~") return null;
  if (/^-?\d+$/.test(text)) return Number.parseInt(text, 10);
  if (/^-?\d+\.\d+$/.test(text)) return Number.parseFloat(text);
  return text;
}

function splitKeyValue(line: string): [string, string] | null {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!;
    if (ch === "'" && !inDouble) {
      inSingle = !inSingle;
    } else if (ch === '"' && !inSingle) {
      inDouble = !inDouble;
    } else if (
      ch === ":" &&
      !inSingle &&
      !inDouble &&
      (i + 1 === line.length || line[i + 1] === " ")
    ) {
      const key = parseScalar(line.slice(0, i));
      return [String(key), line.slice(i + 1).trim()];
    }
  }
  return null;
}

function parseBlockScalar(
  tokens: YamlToken[],
  startIdx: number,
  parentIndent: number,
  fold: boolean,
): [string, number] {
  const lines: string[] = [];
  let idx = startIdx;
  while (idx < tokens.length && tokens[idx]![0] > parentIndent) {
    lines.push(tokens[idx]![1]);
    idx += 1;
  }
  return [lines.join(fold ? " " : "\n"), idx];
}

function parseSequence(
  tokens: YamlToken[],
  startIdx: number,
  seqIndent: number,
): [unknown[], number] {
  const items: unknown[] = [];
  let idx = startIdx;
  while (idx < tokens.length) {
    const [indent, text] = tokens[idx]!;
    if (indent !== seqIndent || !(text === "-" || text.startsWith("- "))) break;
    if (text === "-") {
      idx += 1;
      if (idx < tokens.length && tokens[idx]![0] > seqIndent) {
        const [val, nextIdx] = parseNode(tokens, idx, tokens[idx]![0]);
        items.push(val);
        idx = nextIdx;
      } else {
        items.push(null);
      }
      continue;
    }
    const remainder = text.slice(2).trim();
    const kv = splitKeyValue(remainder);
    if (kv !== null) {
      const [key, valStr] = kv;
      const entry: JsonObject = {};
      idx += 1;
      const itemIndent = seqIndent + 2;
      if (valStr === ">" || valStr === ">-" || valStr === "|" || valStr === "|-") {
        const [val, nextIdx] = parseBlockScalar(tokens, idx, seqIndent, valStr.startsWith(">"));
        entry[key] = val;
        idx = nextIdx;
      } else if (valStr) {
        entry[key] = parseScalar(valStr);
      } else if (idx < tokens.length && tokens[idx]![0] > itemIndent) {
        const [val, nextIdx] = parseNode(tokens, idx, tokens[idx]![0]);
        entry[key] = val;
        idx = nextIdx;
      } else {
        entry[key] = null;
      }
      while (idx < tokens.length && tokens[idx]![0] === itemIndent) {
        const subText = tokens[idx]![1];
        if (subText === "-" || subText.startsWith("- ")) break;
        const subKv = splitKeyValue(subText);
        if (subKv === null) break;
        const [subKey, subValStr] = subKv;
        idx += 1;
        if (subValStr === ">" || subValStr === ">-" || subValStr === "|" || subValStr === "|-") {
          const [val, nextIdx] = parseBlockScalar(
            tokens,
            idx,
            itemIndent,
            subValStr.startsWith(">"),
          );
          entry[subKey] = val;
          idx = nextIdx;
        } else if (subValStr) {
          entry[subKey] = parseScalar(subValStr);
        } else if (idx < tokens.length && tokens[idx]![0] > itemIndent) {
          const [val, nextIdx] = parseNode(tokens, idx, tokens[idx]![0]);
          entry[subKey] = val;
          idx = nextIdx;
        } else {
          entry[subKey] = null;
        }
      }
      items.push(entry);
    } else {
      items.push(parseScalar(remainder));
      idx += 1;
    }
  }
  return [items, idx];
}

function parseMapping(
  tokens: YamlToken[],
  startIdx: number,
  mapIndent: number,
): [JsonObject, number] {
  const mapping: JsonObject = {};
  let idx = startIdx;
  while (idx < tokens.length) {
    const [indent, text] = tokens[idx]!;
    if (indent !== mapIndent || text === "-" || text.startsWith("- ")) break;
    const kv = splitKeyValue(text);
    if (kv === null) throw new Error(`Invalid YAML mapping line: ${text}`);
    const [key, valStr] = kv;
    idx += 1;
    if (valStr === ">" || valStr === ">-" || valStr === "|" || valStr === "|-") {
      const [val, nextIdx] = parseBlockScalar(tokens, idx, mapIndent, valStr.startsWith(">"));
      mapping[key] = val;
      idx = nextIdx;
    } else if (valStr) {
      mapping[key] = parseScalar(valStr);
    } else if (idx < tokens.length && tokens[idx]![0] > mapIndent) {
      const [val, nextIdx] = parseNode(tokens, idx, tokens[idx]![0]);
      mapping[key] = val;
      idx = nextIdx;
    } else if (
      idx < tokens.length &&
      tokens[idx]![0] === mapIndent &&
      (tokens[idx]![1] === "-" || tokens[idx]![1].startsWith("- "))
    ) {
      const [val, nextIdx] = parseSequence(tokens, idx, mapIndent);
      mapping[key] = val;
      idx = nextIdx;
    } else {
      mapping[key] = null;
    }
  }
  return [mapping, idx];
}

function parseNode(tokens: YamlToken[], idx: number, expectedIndent: number): [unknown, number] {
  const text = tokens[idx]![1];
  if (text === "-" || text.startsWith("- ")) {
    return parseSequence(tokens, idx, expectedIndent);
  }
  return parseMapping(tokens, idx, expectedIndent);
}

export function loadOpenApiSpec(path: string = OPENAPI_PATH): JsonObject {
  const tokens = tokenizeYaml(readFileSync(path, "utf8"));
  if (!tokens.length) throw new Error(`Empty OpenAPI spec: ${path}`);
  const [parsed] = parseNode(tokens, 0, tokens[0]![0]);
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("OpenAPI root document must be a mapping");
  }
  return parsed as JsonObject;
}

export function resolveSchemaRef(spec: JsonObject, ref: string): JsonObject {
  if (!ref.startsWith("#/")) throw new Error(`Unsupported $ref: ${ref}`);
  let node: unknown = spec;
  for (const part of ref.slice(2).split("/")) {
    if (typeof node !== "object" || node === null || Array.isArray(node) || !(part in node)) {
      throw new Error(`Unresolvable $ref: ${ref}`);
    }
    node = (node as JsonObject)[part];
  }
  if (typeof node !== "object" || node === null || Array.isArray(node)) {
    throw new Error(`Resolved $ref is not a schema mapping: ${ref}`);
  }
  return node as JsonObject;
}

function validateNode(
  spec: JsonObject,
  rawSchema: JsonObject,
  value: unknown,
  path: string,
): string[] {
  const schema =
    typeof rawSchema["$ref"] === "string" ? resolveSchemaRef(spec, rawSchema["$ref"]) : rawSchema;

  if (value === null) {
    return schema["nullable"] === true ? [] : [`${path}: expected non-null value`];
  }

  if (Array.isArray(schema["oneOf"])) {
    const branches = schema["oneOf"] as JsonObject[];
    if (branches.some((branch) => validateNode(spec, branch, value, path).length === 0)) {
      return [];
    }
    return [`${path}: value ${JSON.stringify(value)} matched none of oneOf schemas`];
  }

  if (Array.isArray(schema["enum"])) {
    const allowed = schema["enum"] as unknown[];
    if (!allowed.some((item) => Object.is(item, value))) {
      return [`${path}: value ${JSON.stringify(value)} not in enum ${JSON.stringify(allowed)}`];
    }
  }

  const schemaType = schema["type"];
  const errors: string[] = [];

  if (schemaType === "string") {
    if (typeof value !== "string") return [`${path}: expected string, got ${typeof value}`];
    if (schema["format"] === "date-time" && Number.isNaN(Date.parse(value))) {
      errors.push(`${path}: invalid date-time format ${JSON.stringify(value)}`);
    }
  } else if (schemaType === "integer") {
    if (typeof value !== "number" || !Number.isInteger(value)) {
      return [`${path}: expected integer, got ${typeof value}`];
    }
    if (typeof schema["minimum"] === "number" && value < schema["minimum"]) {
      errors.push(`${path}: ${value} < minimum ${schema["minimum"]}`);
    }
    if (typeof schema["maximum"] === "number" && value > schema["maximum"]) {
      errors.push(`${path}: ${value} > maximum ${schema["maximum"]}`);
    }
    if (typeof schema["multipleOf"] === "number" && value % schema["multipleOf"] !== 0) {
      errors.push(`${path}: ${value} is not a multipleOf ${schema["multipleOf"]}`);
    }
  } else if (schemaType === "number") {
    if (typeof value !== "number" || Number.isNaN(value)) {
      return [`${path}: expected number, got ${typeof value}`];
    }
    if (typeof schema["minimum"] === "number" && value < schema["minimum"]) {
      errors.push(`${path}: ${value} < minimum ${schema["minimum"]}`);
    }
    if (typeof schema["maximum"] === "number" && value > schema["maximum"]) {
      errors.push(`${path}: ${value} > maximum ${schema["maximum"]}`);
    }
  } else if (schemaType === "boolean") {
    if (typeof value !== "boolean") return [`${path}: expected boolean, got ${typeof value}`];
  } else if (schemaType === "array") {
    if (!Array.isArray(value)) return [`${path}: expected array, got ${typeof value}`];
    if (typeof schema["maxItems"] === "number" && value.length > schema["maxItems"]) {
      errors.push(`${path}: array length ${value.length} > maxItems ${schema["maxItems"]}`);
    }
    const itemSchema = schema["items"];
    if (typeof itemSchema === "object" && itemSchema !== null && !Array.isArray(itemSchema)) {
      value.forEach((item, idx) => {
        errors.push(...validateNode(spec, itemSchema as JsonObject, item, `${path}[${idx}]`));
      });
    }
  } else if (schemaType === "object") {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      return [`${path}: expected object, got ${Array.isArray(value) ? "array" : typeof value}`];
    }
    const obj = value as JsonObject;
    const required = Array.isArray(schema["required"]) ? (schema["required"] as string[]) : [];
    for (const req of required) {
      if (!(req in obj)) {
        errors.push(`${path}: missing required property '${req}'`);
      }
    }
    const properties =
      typeof schema["properties"] === "object" && schema["properties"] !== null
        ? (schema["properties"] as Record<string, JsonObject>)
        : {};
    const additional = schema["additionalProperties"];
    const hasProps = Object.keys(properties).length > 0;
    for (const [key, propVal] of Object.entries(obj)) {
      if (key in properties) {
        errors.push(...validateNode(spec, properties[key]!, propVal, `${path}.${key}`));
      } else if (typeof additional === "object" && additional !== null) {
        errors.push(...validateNode(spec, additional as JsonObject, propVal, `${path}.${key}`));
      } else if (additional === false || (additional === undefined && hasProps)) {
        errors.push(`${path}: unexpected property '${key}'`);
      }
    }
  }

  return errors;
}

export function validateSchema(
  schemaName: string,
  payload: unknown,
  spec: JsonObject = loadOpenApiSpec(),
): void {
  const schema = resolveSchemaRef(spec, `#/components/schemas/${schemaName}`);
  const errors = validateNode(spec, schema, payload, schemaName);
  if (errors.length > 0) {
    throw new OpenAPIValidationError(errors.join("\n"));
  }
}
