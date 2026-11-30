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
                "server": {"url": server_url, "secret": webhook_secret},
            }
        )
    return tools


def build_assistant(
    agent_config: dict,
    server_url: str,
    webhook_secret: str,
    customer_name: str | None = None,
    call_reason: str | None = None,
) -> dict:
    """
    agent_config: a row from the agent_configs table (as a dict).
    Returns a Vapi "assistant" object.
    """
    system_prompt = agent_config["system_prompt"]
    if customer_name:
        system_prompt += f"\n\nYou are speaking with {customer_name}."
    if call_reason:
        system_prompt += f"\nReason for this call: {call_reason}"

    return {
        "name": agent_config["name"],
        "firstMessage": agent_config["first_message"],
        "model": {
            "provider": agent_config.get("llm_provider") or DEFAULT_LLM_PROVIDER,
            "model": agent_config.get("llm_model") or "gpt-4o-mini",
            "messages": [{"role": "system", "content": system_prompt}],
            "tools": build_tool_list(
                list(agent_config.get("enabled_tools") or []), server_url, webhook_secret
            ),
        },
        "voice": {
            "provider": agent_config.get("voice_provider") or DEFAULT_VOICE_PROVIDER,
            "voiceId": agent_config.get("voice_id") or "Elliot",
        },
        "server": {"url": server_url, "secret": webhook_secret},
        "serverMessages": ["status-update", "end-of-call-report", "tool-calls", "transcript"],
        "analysisPlan": {"summaryPlan": {"enabled": True}},
    }
