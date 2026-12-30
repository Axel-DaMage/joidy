"""Minimal JSON Schema validator for agent tool arguments (#2549).

Deliberately a *subset* of JSON Schema — the tool registry only needs
``type``/``required``/``properties``/``additionalProperties``/``items`` and
scalar bounds to gate model-emitted arguments before they cross the api
boundary. Keeping it dependency-free (no ``jsonschema`` package) matches the
service's lean image; unsupported keywords are ignored, which matches how the
reference validator treats unknown annotations.

Schema definitions are operator-controlled (registered in code, never from
the request path); argument values come from the model and are fully
untrusted — hence the recursion-depth and error-count caps.
"""

import re
from typing import Any

# Bounded validation (#2549): a model could emit pathological nesting to burn
# CPU on the validator itself, so both depth and total reported errors are
# capped — the call is already rejected at that point anyway.
_MAX_DEPTH = 16
_MAX_ERRORS = 10
_MAX_PATTERN_LENGTH = 500

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def validate_value(schema: dict[str, Any], value: Any, path: str = "$", depth: int = 0) -> list[str]:
    """Validate ``value`` against the supported JSON Schema subset.

    Returns a list of human-readable error strings; empty means valid.
    ``path`` is the JSONPath-ish location used in error messages.
    """
    if depth > _MAX_DEPTH:
        return [f"{path}: maximum nesting depth exceeded"]
    if not isinstance(schema, dict):
        return []

    errors: list[str] = []

    # enum applies regardless of type.
    if "enum" in schema:
        allowed = schema["enum"]
        if isinstance(allowed, list) and value not in allowed:
            errors.append(f"{path}: value not in enum {allowed!r}")
            return errors

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_TYPE_CHECKS.get(t, lambda v: True)(value) for t in types):
            errors.append(f"{path}: expected {expected!r}, got {_type_name(value)}")
            return errors  # deeper checks are meaningless on a type mismatch

    if isinstance(value, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, sub_schema in properties.items():
                if key in value:
                    errors.extend(validate_value(sub_schema, value[key], f"{path}.{key}", depth + 1))
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{path}: missing required property '{key}'")
        additional = schema.get("additionalProperties", True)
        known = set(properties) if isinstance(properties, dict) else set()
        if additional is False:
            extras = sorted(k for k in value if k not in known)
            if extras:
                errors.append(f"{path}: unexpected properties {extras}")
        elif isinstance(additional, dict):
            for key in value:
                if key not in known:
                    errors.extend(validate_value(additional, value[key], f"{path}.{key}", depth + 1))

    elif isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(value):
                errors.extend(validate_value(items, item, f"{path}[{i}]", depth + 1))
                if len(errors) >= _MAX_ERRORS:
                    break
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: expected >= {schema['minItems']} items, got {len(value)}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: expected <= {schema['maxItems']} items, got {len(value)}")

    elif isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and pattern and len(pattern) <= _MAX_PATTERN_LENGTH:
            try:
                if not re.search(pattern, value):
                    errors.append(f"{path}: does not match pattern")
            except re.error:
                # Bad pattern in a registered schema is our bug, not the
                # model's — log-worthy but must not reject valid args.
                pass

    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")

    return errors[:_MAX_ERRORS]


def validate_tool_schema(schema: dict[str, Any]) -> list[str]:
    """Sanity-check a *registered* tool's parameter schema at startup (#2549).

    Not a full meta-schema — just the structural properties the agent loop
    relies on: dict shape, object-typed root, dict ``properties``.
    """
    errors: list[str] = []
    if not isinstance(schema, dict):
        return ["parameters schema must be an object"]
    if schema.get("type") not in (None, "object"):
        errors.append("parameters schema root type must be 'object'")
    properties = schema.get("properties")
    if properties is not None and not isinstance(properties, dict):
        errors.append("'properties' must be an object")
    required = schema.get("required")
    if required is not None and not isinstance(required, list):
        errors.append("'required' must be a list")
    return errors
