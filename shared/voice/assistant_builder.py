"""
Builds the assistant definition we send to Vapi (or the simulator).

Used by:
  - api_service      -> answers Vapi "assistant-request" for INBOUND calls
  - call_dispatcher  -> creates OUTBOUND calls

Tool schemas live in shared.voice.tool_catalog so every caller uses the same
contract. Providers come from each agent-config field, not the `VOICE_PROVIDER` /
`LLM_PROVIDER` env var (dialer selection / post-call analysis respectively).
"""

# Re-export these names for existing agent-config and permission callers.
from shared.voice.tool_catalog import ALL_TOOL_NAMES as ALL_TOOL_NAMES
from shared.voice.tool_catalog import TOOL_DEFINITIONS


DEFAULT_LLM_PROVIDER = "openai"
DEFAULT_VOICE_PROVIDER = "vapi"
SUPPORTED_LLM_PROVIDERS = ("openai", "anthropic", "google", "groq", "azure-openai")
SUPPORTED_VOICE_PROVIDERS = ("vapi", "11labs", "azure", "cartesia", "deepgram", "openai", "playht")

# Vapi retries a failed webhook only when we ask for it. Without retries, one short API outage
# would lose the final call report. A wrong secret or a bad request does not fix itself.
WEBHOOK_BACKOFF_PLAN = {
    "type": "exponential",
    "maxRetries": 3,
    "baseDelaySeconds": 1,
    "excludedStatusCodes": [400, 401, 403, 404],
}

SERVER_MESSAGES = [
    "status-update",
    "end-of-call-report",
    "tool-calls",
    "transcript",
    "transfer-destination-request",
]

TRANSFER_TOOL_NAME = "transfer_to_human"

# Vapi's own tool that really connects the caller. It has no destination on purpose: Vapi then
# asks our server (transfer-destination-request), which only answers with an approved number.
# The server may refuse, so the first message must fit both outcomes.
VAPI_TRANSFER_TOOL = {
    "type": "transferCall",
    "messages": [
        {"type": "request-start", "content": "One moment while I check."},
        {"type": "request-failed", "content": "I'm sorry, I can't transfer you right now."},
    ],
}
TRANSFER_INSTRUCTIONS = (
    "To hand the caller over to a person, first call transfer_to_human with the reason, "
    "then call transferCall. Only transferCall connects the caller."
)


def build_server(server_url: str, webhook_secret: str) -> dict:
    """Where Vapi sends a webhook. The API checks this header (Vapi has no "secret" field any more)."""
    return {"url": server_url, "headers": {"X-Vapi-Secret": webhook_secret}}


def build_tool_list(enabled_tools: list[str], server_url: str, webhook_secret: str) -> list[dict]:
    tools = []
    for tool_name in enabled_tools:
        definition = TOOL_DEFINITIONS.get(tool_name)
        if definition is None:
            continue
        tools.append(
            {
                "type": "function",
                "function": {"name": tool_name, **definition},
                # No retries here: the caller is waiting for this answer.
                "server": build_server(server_url, webhook_secret),
            }
        )
    if TRANSFER_TOOL_NAME in enabled_tools:
        tools.append(VAPI_TRANSFER_TOOL)
    return tools


def build_assistant(
    agent_config: dict,
    server_url: str,
    webhook_secret: str,
    customer_name: str | None = None,
    call_reason: str | None = None,
    company_context: str | None = None,
) -> dict:
    """
    agent_config: a row from the agent_configs table (as a dict).
    company_context: the policies + caller memory block from shared.company_context, if loaded.
    Returns a Vapi "assistant" object.
    """
    enabled_tools = list(agent_config.get("enabled_tools") or [])
    system_prompt = agent_config["system_prompt"]
    if TRANSFER_TOOL_NAME in enabled_tools:
        system_prompt += f"\n\n{TRANSFER_INSTRUCTIONS}"
    if customer_name:
        system_prompt += f"\n\nYou are speaking with {customer_name}."
    if call_reason:
        system_prompt += f"\nReason for this call: {call_reason}"
    if company_context:
        system_prompt += f"\n\n{company_context}"

    return {
        "name": agent_config["name"],
        "firstMessage": agent_config["first_message"],
        "model": {
            "provider": agent_config.get("llm_provider") or DEFAULT_LLM_PROVIDER,
            "model": agent_config.get("llm_model") or "gpt-4o-mini",
            "messages": [{"role": "system", "content": system_prompt}],
            "tools": build_tool_list(enabled_tools, server_url, webhook_secret),
        },
        "voice": {
            "provider": agent_config.get("voice_provider") or DEFAULT_VOICE_PROVIDER,
            "voiceId": agent_config.get("voice_id") or "Elliot",
        },
        "server": {**build_server(server_url, webhook_secret), "backoffPlan": WEBHOOK_BACKOFF_PLAN},
        "serverMessages": SERVER_MESSAGES,
        "analysisPlan": {"summaryPlan": {"enabled": True}},
    }
