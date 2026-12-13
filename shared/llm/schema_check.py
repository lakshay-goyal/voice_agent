"""Validate the small structured-output subset shared by local and remote clients."""

import math

SUPPORTED_SCHEMA_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "enum",
        "items",
        "description",
    }
)
SUPPORTED_TYPES = ("object", "array", "string", "integer", "number", "boolean", "null")


def check_request(user: str, schema: dict, max_tokens: int) -> None:
    """Reject unsupported requests before any HTTP I/O or fake reply consumption."""
    if not isinstance(user, str) or not user.strip():
        raise ValueError("user must be nonblank")
    if type(max_tokens) is not int or max_tokens < 1:
        raise ValueError("max_tokens must be a positive integer")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("schema must have top-level type object")
    _check_schema(schema)


def _check_schema(schema: dict) -> None:
    if not isinstance(schema, dict) or set(schema) - SUPPORTED_SCHEMA_KEYWORDS:
        raise ValueError("schema uses unsupported keywords or shape")
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in SUPPORTED_TYPES:
        raise ValueError("schema uses an unsupported type")
    if "description" in schema and not isinstance(schema["description"], str):
        raise ValueError("schema description must be a string")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not all(isinstance(name, str) for name in properties):
        raise ValueError("schema properties must be named schemas")
    if not isinstance(required, list) or any(
        not isinstance(name, str) or name not in properties for name in required
    ):
        raise ValueError("schema required names must be declared properties")
    if kind == "object" and schema.get("additionalProperties") is not False:
        raise ValueError("object schemas require additionalProperties false")
    for child in properties.values():
        _check_schema(child)
    if "items" in schema:
        _check_schema(schema["items"])
    if kind == "array" and "items" not in schema:
        raise ValueError("array schemas require items")
    if "enum" in schema:
        values = schema["enum"]
        if not isinstance(values, list) or not values:
            raise ValueError("schema enum must be nonempty")
        without_enum = {key: value for key, value in schema.items() if key != "enum"}
        if any(find_schema_errors(value, without_enum) for value in values):
            raise ValueError("schema enum values must match their schema")


def find_schema_errors(value: object, schema: dict) -> list[str]:
    """Return JSON paths and broken rules, never reply values or unexpected names."""
    return _find_errors(value, schema, "$")


def _find_errors(value: object, schema: dict, path: str) -> list[str]:
    kind = schema["type"]
    matches = {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "integer": type(value) is int,
        "number": type(value) is int or (type(value) is float and math.isfinite(value)),
        "boolean": type(value) is bool,
        "null": value is None,
    }
    if not matches[kind]:
        return [f"{path}: wrong type"]
    errors = []
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: not in enum")
    if kind == "object":
        properties = schema.get("properties", {})
        if any(name not in properties for name in value):
            errors.append(f"{path}: undeclared property")
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}.{name}: required property missing")
        for name, child in properties.items():
            if name in value:
                errors.extend(_find_errors(value[name], child, f"{path}.{name}"))
    if kind == "array":
        for index, item in enumerate(value):
            errors.extend(_find_errors(item, schema["items"], f"{path}[{index}]"))
    return errors
