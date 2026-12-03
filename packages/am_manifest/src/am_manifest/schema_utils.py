"""Small JSON Schema helpers shared by the validator (and usable by the SDK/CLI)."""

import copy
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError


def is_valid_schema(schema: Any) -> str | None:
    """Return None if `schema` is a valid draft 2020-12 JSON Schema, else the error message."""
    if not isinstance(schema, dict | bool):
        return "a JSON Schema must be an object"
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return str(exc.message)
    return None


def apply_schema_defaults(schema: dict[str, Any], value: Any) -> Any:
    """Fill in `default`s of object properties (recursively) for keys missing in `value`.

    Returns a new value; the input is not modified. Non-object values are returned unchanged.
    """
    if not isinstance(value, dict) or not isinstance(schema, dict):
        return value
    out = copy.deepcopy(value)
    props = schema.get("properties")
    if not isinstance(props, dict):
        return out
    for name, sub in props.items():
        if not isinstance(sub, dict):
            continue
        if name not in out and "default" in sub:
            out[name] = copy.deepcopy(sub["default"])
        if name in out:
            out[name] = apply_schema_defaults(sub, out[name])
    return out


def pointer(parts: Any) -> str:
    """JSON pointer (RFC 6901) from path segments."""
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)
