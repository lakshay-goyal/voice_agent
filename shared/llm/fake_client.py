"""Deterministic schema-shaped replies let local analysis run without an API account."""

from copy import deepcopy

from shared.llm.base import LlmClient, LlmResponseError
from shared.llm.schema_check import check_request, find_schema_errors


class FakeLlmClient(LlmClient):
    """Script successes and failures while applying the same checks as the HTTP adapter."""

    def __init__(self, scripted_replies: list[dict] | None = None, fail_with: Exception | None = None):
        self.scripted_replies = list(scripted_replies or [])
        self.fail_with = fail_with

    async def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        check_request(user, schema, max_tokens)
        if self.fail_with is not None:
            raise self.fail_with
        reply = self.scripted_replies.pop(0) if self.scripted_replies else build_default_reply(schema)
        errors = find_schema_errors(reply, schema)
        if errors:
            raise LlmResponseError("LLM reply invalid: " + "; ".join(errors))
        return deepcopy(reply)


def build_default_reply(schema: dict, name: str = "value"):
    """Fill every declared property in schema order, preferring the first enum value."""
    if "enum" in schema:
        return deepcopy(schema["enum"][0])
    kind = schema["type"]
    if kind == "object":
        return {
            name: build_default_reply(child, name) for name, child in schema.get("properties", {}).items()
        }
    if kind == "array":
        return []
    if kind == "string":
        return f"fake {name}"
    return {"integer": 0, "number": 0.0, "boolean": False, "null": None}[kind]
