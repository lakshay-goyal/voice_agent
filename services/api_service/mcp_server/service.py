"""
What the MCP server does, without knowing about HTTP or the MCP SDK.

  1. Decide which call a token gives access to. Tenant and call come ONLY from the signed
     token; nothing in the request body can change them.
  2. Run a tool through the same Secure Tool Gateway as the voice model, so permissions,
     audit rows, `tool.*` events, idempotency and the 8 second limit apply here too.
"""

import hashlib
import json
import time
from uuid import UUID, uuid4

from services.api_service.mcp_server import repository
from services.api_service.mcp_server.metrics import MCP_ACCESS_DENIED_TOTAL
from services.api_service.tools.gateway import ToolCallRequest, ToolGateway
from shared.config import Settings
from shared.database.connection import Database
from shared.security.context_tokens import InvalidContextTokenError, read_mcp_token
from shared.telemetry import get_logger

SEND_EMAIL_TOOL = "send_email"
# get_company_context is missing on purpose: it asks the agent that is calling us, which
# would be an endless loop.
MCP_TOOL_NAMES = (
    "search_policies",
    "get_order_history",
    "get_customer_memory",
    "get_email_context",
    SEND_EMAIL_TOOL,
)
# After these states the conversation is over and its follow-ups are done or planned.
CLOSED_CALL_STATUSES = ("finalized", "failed")

logger = get_logger(__name__)


class McpAccessDeniedError(Exception):
    """This token gives access to nothing. The reason is logged but never told to the caller."""


class McpToolFailedError(Exception):
    """The tool did not work. The message is safe to show to the agent."""


async def find_call_for_token(database: Database, settings: Settings, token: str) -> dict:
    """The one call this token was made for, or McpAccessDeniedError."""
    try:
        scope = read_mcp_token(settings, token)
    except InvalidContextTokenError as error:
        MCP_ACCESS_DENIED_TOTAL.labels(reason="invalid_token").inc()
        raise McpAccessDeniedError("invalid token") from error

    call = await repository.find_call(database, scope.tenant_id, scope.call_id)
    if call is None:
        reason = "unknown_call"
    elif call["status"] in CLOSED_CALL_STATUSES:
        reason = "closed_call"
    else:
        return {**dict(call), "may_send_until": scope.may_send_until}

    MCP_ACCESS_DENIED_TOTAL.labels(reason=reason).inc()
    logger.warning(
        "MCP access denied",
        extra={"reason": reason, "tenant_id": str(scope.tenant_id), "call_id": str(scope.call_id)},
    )
    raise McpAccessDeniedError(reason)


def build_provider_tool_call_id(call_id: UUID, tool_name: str, arguments: dict) -> str:
    """
    The gateway runs each provider tool call id once and answers a repeat from the first run.

    Reading twice is harmless and should show fresh data, so a read gets a new id every time.
    A repeated send_email must not send twice: the same call with the same arguments has the
    same id. The keys are sorted, because their order in the JSON has no meaning.
    """
    if tool_name != SEND_EMAIL_TOOL:
        return f"mcp:{uuid4()}"
    canonical_arguments = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    arguments_hash = hashlib.sha256(canonical_arguments.encode()).hexdigest()
    return f"mcp:{call_id}:{SEND_EMAIL_TOOL}:{arguments_hash}"


async def run_tool(tool_gateway: ToolGateway, call: dict, tool_name: str, arguments: dict) -> str:
    """Run one tool for this call and return its result as JSON text."""
    if tool_name not in MCP_TOOL_NAMES:
        raise McpToolFailedError("This tool is not available here")
    is_send = tool_name == SEND_EMAIL_TOOL
    if is_send and time.time() >= call["may_send_until"]:
        # The voice model may already be answering without this agent and send the e-mail itself.
        raise McpToolFailedError("It is too late to send an e-mail for this question. Nothing was sent.")

    request = ToolCallRequest(
        provider_tool_call_id=build_provider_tool_call_id(call["id"], tool_name, arguments),
        tool_name=tool_name,
        arguments=arguments,
        # The id is the same for every try, so without this one brief failure would be the
        # answer for the rest of the call. The outbox still accepts the e-mail only once.
        retry_failed=is_send,
    )
    try:
        response = await tool_gateway.run_tool_call(call, request)
    except Exception as error:
        # Boundary: the MCP SDK sends the text of any exception to the agent, and a database
        # error may contain internals. Log it here and answer with a neutral message.
        logger.exception("MCP tool call crashed", extra={"tool_name": tool_name, "call_id": str(call["id"])})
        raise McpToolFailedError("The tool failed because of an internal error") from error

    if "error" in response:
        raise McpToolFailedError(response["error"])
    return response["result"]
