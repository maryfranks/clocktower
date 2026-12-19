"""Local zero-dependency OpenAPI 3.1 contract validator for switchboard-room tests.

Parses the repository root openapi.yaml without external YAML/JSON-Schema packages
and validates request/response payloads strictly against component schemas.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

OPENAPI_PATH = Path(__file__).resolve().parents[3] / "openapi.yaml"

_TOKEN_LINE = tuple[int, str]


class OpenAPIValidationError(AssertionError):
    """Raised when a payload violates its OpenAPI schema."""


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif (
            ch == "#" and not in_single and not in_double and (idx == 0 or line[idx - 1].isspace())
        ):
            return line[:idx].rstrip()
    return line.rstrip()


def _tokenize_yaml(text: str) -> list[_TOKEN_LINE]:
    tokens: list[_TOKEN_LINE] = []
    for raw in text.splitlines():
        cleaned = _strip_comment(raw)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.lstrip(" ")))
    return tokens


def _split_flow(content: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    depth = 0
    for ch in content:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == "," and depth == 0:
                item = "".join(buf).strip()
                if item:
                    parts.append(item)
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return None
    if text == "{}":
        return {}
    if text == "[]":
        return []
    if text.startswith("[") and text.endswith("]"):
        return [_parse_scalar(item) for item in _split_flow(text[1:-1])]
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def _split_key_value(line: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif (
            ch == ":"
            and not in_single
            and not in_double
            and (idx + 1 == len(line) or line[idx + 1] == " ")
        ):
            key = _parse_scalar(line[:idx])
            return str(key), line[idx + 1 :].strip()
    return None


def _parse_block_scalar(
    tokens: list[_TOKEN_LINE],
    idx: int,
    parent_indent: int,
    fold: bool,
) -> tuple[str, int]:
    lines: list[str] = []
    while idx < len(tokens) and tokens[idx][0] > parent_indent:
        lines.append(tokens[idx][1])
        idx += 1
    joiner = " " if fold else "\n"
    return joiner.join(lines), idx


def _parse_sequence(tokens: list[_TOKEN_LINE], idx: int, seq_indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while idx < len(tokens):
        indent, text = tokens[idx]
        if indent < seq_indent or not (text == "-" or text.startswith("- ")):
            break
        if indent != seq_indent:
            break
        if text == "-":
            idx += 1
            if idx < len(tokens) and tokens[idx][0] > seq_indent:
                val, idx = _parse_node(tokens, idx, tokens[idx][0])
                items.append(val)
            else:
                items.append(None)
            continue
        remainder = text[2:].strip()
        kv = _split_key_value(remainder)
        if kv is not None:
            key, val_str = kv
            entry: dict[str, Any] = {}
            idx += 1
            item_indent = seq_indent + 2
            if val_str in (">", ">-", "|", "|-"):
                entry[key], idx = _parse_block_scalar(
                    tokens, idx, seq_indent, fold=val_str.startswith(">")
                )
            elif val_str:
                entry[key] = _parse_scalar(val_str)
            elif idx < len(tokens) and tokens[idx][0] > item_indent:
                entry[key], idx = _parse_node(tokens, idx, tokens[idx][0])
            else:
                entry[key] = None
            while idx < len(tokens) and tokens[idx][0] == item_indent:
                sub_text = tokens[idx][1]
                if sub_text == "-" or sub_text.startswith("- "):
                    break
                sub_kv = _split_key_value(sub_text)
                if sub_kv is None:
                    break
                sub_key, sub_val_str = sub_kv
                idx += 1
                if sub_val_str in (">", ">-", "|", "|-"):
                    entry[sub_key], idx = _parse_block_scalar(
                        tokens, idx, item_indent, fold=sub_val_str.startswith(">")
                    )
                elif sub_val_str:
                    entry[sub_key] = _parse_scalar(sub_val_str)
                elif idx < len(tokens) and tokens[idx][0] > item_indent:
                    entry[sub_key], idx = _parse_node(tokens, idx, tokens[idx][0])
                else:
                    entry[sub_key] = None
            items.append(entry)
        else:
            items.append(_parse_scalar(remainder))
            idx += 1
    return items, idx


def _parse_mapping(
    tokens: list[_TOKEN_LINE],
    idx: int,
    map_indent: int,
) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while idx < len(tokens):
        indent, text = tokens[idx]
        if indent < map_indent:
            break
        if indent != map_indent or text == "-" or text.startswith("- "):
            break
        kv = _split_key_value(text)
        if kv is None:
            raise ValueError(f"Invalid YAML mapping line: {text!r}")
        key, val_str = kv
        idx += 1
        if val_str in (">", ">-", "|", "|-"):
            mapping[key], idx = _parse_block_scalar(
                tokens, idx, map_indent, fold=val_str.startswith(">")
            )
        elif val_str:
            mapping[key] = _parse_scalar(val_str)
        elif idx < len(tokens) and tokens[idx][0] > map_indent:
            mapping[key], idx = _parse_node(tokens, idx, tokens[idx][0])
        elif (
            idx < len(tokens)
            and tokens[idx][0] == map_indent
            and (tokens[idx][1] == "-" or tokens[idx][1].startswith("- "))
        ):
            mapping[key], idx = _parse_sequence(tokens, idx, map_indent)
        else:
            mapping[key] = None
    return mapping, idx


def _parse_node(tokens: list[_TOKEN_LINE], idx: int, expected_indent: int) -> tuple[Any, int]:
    _, text = tokens[idx]
    if text == "-" or text.startswith("- "):
        return _parse_sequence(tokens, idx, expected_indent)
    return _parse_mapping(tokens, idx, expected_indent)


def load_openapi_spec(path: Path = OPENAPI_PATH) -> dict[str, Any]:
    """Load and parse the root openapi.yaml document."""
    tokens = _tokenize_yaml(path.read_text(encoding="utf-8"))
    if not tokens:
        raise ValueError(f"Empty OpenAPI spec: {path}")
    parsed, _ = _parse_node(tokens, 0, tokens[0][0])
    if not isinstance(parsed, dict):
        raise ValueError("OpenAPI root document must be a mapping")
    return parsed


def _resolve_ref(spec: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"Unsupported $ref: {ref}")
    node: Any = spec
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(f"Unresolvable $ref: {ref}")
        node = node[part]
    if not isinstance(node, dict):
        raise TypeError(f"Resolved $ref is not a schema mapping: {ref}")
    return node


def _exact_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return bool(a == b)


def _is_valid_datetime(value: str) -> bool:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _validate_node(
    spec: dict[str, Any],
    schema: dict[str, Any],
    value: Any,
    path: str,
    *,
    strict_objects: bool = True,
) -> list[str]:
    if "$ref" in schema:
        schema = _resolve_ref(spec, schema["$ref"])

    if value is None:
        if schema.get("nullable") is True:
            return []
        return [f"{path}: expected non-null value"]

    if "oneOf" in schema:
        branches: list[dict[str, Any]] = schema["oneOf"]
        if any(
            not _validate_node(spec, branch, value, path, strict_objects=strict_objects)
            for branch in branches
        ):
            return []
        return [f"{path}: value {value!r} matched none of oneOf schemas"]

    if "enum" in schema:
        allowed: list[Any] = schema["enum"]
        if not any(_exact_equal(value, item) for item in allowed):
            return [f"{path}: value {value!r} not in enum {allowed!r}"]

    schema_type = schema.get("type")
    errors: list[str] = []

    if schema_type == "string":
        if not isinstance(value, str):
            return [f"{path}: expected string, got {type(value).__name__}"]
        if schema.get("format") == "date-time" and not _is_valid_datetime(value):
            errors.append(f"{path}: invalid date-time format {value!r}")
    elif schema_type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return [f"{path}: expected integer, got {type(value).__name__}"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
        if "multipleOf" in schema and value % schema["multipleOf"] != 0:
            errors.append(f"{path}: {value} is not a multipleOf {schema['multipleOf']}")
    elif schema_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [f"{path}: expected number, got {type(value).__name__}"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    elif schema_type == "boolean":
        if not isinstance(value, bool):
            return [f"{path}: expected boolean, got {type(value).__name__}"]
    elif schema_type == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array, got {type(value).__name__}"]
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(value)} > maxItems {schema['maxItems']}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                errors.extend(
                    _validate_node(
                        spec, item_schema, item, f"{path}[{idx}]", strict_objects=strict_objects
                    )
                )
    elif schema_type == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object, got {type(value).__name__}"]
        for req in schema.get("required", []):
            if req not in value:
                errors.append(f"{path}: missing required property {req!r}")
        properties: dict[str, dict[str, Any]] = schema.get("properties", {})
        additional = schema.get("additionalProperties", None)
        for key, prop_val in value.items():
            if key in properties:
                errors.extend(
                    _validate_node(
                        spec,
                        properties[key],
                        prop_val,
                        f"{path}.{key}",
                        strict_objects=strict_objects,
                    )
                )
            elif isinstance(additional, dict):
                errors.extend(
                    _validate_node(
                        spec,
                        additional,
                        prop_val,
                        f"{path}.{key}",
                        strict_objects=strict_objects,
                    )
                )
            elif additional is False or (strict_objects and additional is None and properties):
                errors.append(f"{path}: unexpected property {key!r}")

    return errors


def validate_schema(
    schema_name: str,
    payload: Any,
    *,
    spec: dict[str, Any] | None = None,
    strict_objects: bool = True,
) -> None:
    """Validate payload against #/components/schemas/<schema_name> in openapi.yaml."""
    active_spec = spec if spec is not None else load_openapi_spec()
    schema = _resolve_ref(active_spec, f"#/components/schemas/{schema_name}")
    errors = _validate_node(
        active_spec, schema, payload, schema_name, strict_objects=strict_objects
    )
    if errors:
        raise OpenAPIValidationError("\n".join(errors))
