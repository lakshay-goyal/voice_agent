"""
Tool envelope - turns a Vapi `tool-calls` webhook into ToolCallRequest objects.

The gateway (services/api_service/tools/gateway.py) does not know Vapi's JSON,
it only gets clean ToolCallRequest objects from here.
"""

import json

from services.api_service.tools.gateway import ToolCallRequest
from services.api_service.webhooks.normalizer import remove_unstorable_characters


def build_tool_dedupe_key(provider_call_id: str, tool_call_id: str) -> str:
    """Inbox key of one tool call (see docs/CONTRACTS.md)."""
    return f"{provider_call_id}:tool:{tool_call_id}"


def parse_arguments(raw_arguments) -> dict:
    """Arguments may arrive as a dict OR as a JSON string - always return a dict."""
    if isinstance(raw_arguments, dict):
        return raw_arguments
    if isinstance(raw_arguments, str) and raw_arguments.strip():
        try:
            parsed = json.loads(raw_arguments)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, dict):
            # Cleaning the webhook could not see these: in JSON text a NUL is still written "\u0000".
            return remove_unstorable_characters(parsed)
    return {}


def read_tool_calls(message: dict) -> list[ToolCallRequest]:
    """`message.toolCallList` -> one ToolCallRequest per tool call (entries without an id are skipped)."""
    requests = []
    for tool_call in message.get("toolCallList") or []:
        if not isinstance(tool_call, dict) or not tool_call.get("id"):
            continue
        function = tool_call.get("function") or {}
        requests.append(
            ToolCallRequest(
                provider_tool_call_id=str(tool_call["id"]),
                tool_name=str(function.get("name") or ""),
                arguments=parse_arguments(function.get("arguments")),
            )
        )
    return requests


def build_error_results(requests: list[ToolCallRequest], error_message: str) -> dict:
    """Answer every tool call with the same error (e.g. the call belongs to no known tenant)."""
    results = []
    for request in requests:
        # Same shape as the gateway's error answer (docs/CONTRACTS.md "tool-calls").
        results.append({"toolCallId": request.provider_tool_call_id, "error": error_message})
    return {"results": results}
