"""
Builds the assistant definition we send to Vapi (or the simulator).

Used by:
  - api_service      -> answers Vapi "assistant-request" for INBOUND calls
  - call_dispatcher  -> creates OUTBOUND calls

The tool names here MUST match the tools in services/api_service/tools/.
"""

from typing import Any

# JSON-schema description of every tool the agent can call.
# The LLM reads these descriptions to decide when to call a tool.
TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "search_knowledge_base": {
        "description": "Search help articles to answer the customer's question.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to search for"}},
            "required": ["query"],
        },
    },
    "get_customer_profile": {
        "description": "Get the profile of the customer on this call.",
        "parameters": {"type": "object", "properties": {}},
    },
    "get_call_history": {
        "description": "Get summaries of this customer's previous calls.",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "How many calls", "default": 5}},
        },
    },
    "create_support_ticket": {
        "description": "Create a support ticket when the problem cannot be solved on the call.",
        "parameters": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "description": {"type": "string"},
                "priority": {"type": "string", "enum": ["low", "normal", "high"]},
            },
            "required": ["subject", "description"],
        },
    },
    "schedule_callback": {
        "description": "Schedule a call back to the customer later.",
        "parameters": {
            "type": "object",
            "properties": {
                "minutes_from_now": {"type": "integer", "description": "When to call back"},
                "reason": {"type": "string"},
            },
            "required": ["minutes_from_now", "reason"],
        },
    },
    "transfer_to_human": {
        "description": "Hand the customer over to a human support agent.",
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
        },
    },
    # --- commerce / CRM tools (the store is the caller's tenant store, never an argument) ---
    "lookup_order": {
        "description": "Look up the status of one of the customer's orders (shipping, delivery date, items).",
        "parameters": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "The order number the customer gives"}},
            "required": ["order_id"],
        },
    },
    "get_product_info": {
        "description": "Get price, stock and details of a product, by product id or by a search phrase.",
        "parameters": {
            "type": "object",
            "properties": {
                "product_id": {"type": "string", "description": "Exact product id, if the customer knows it"},
                "query": {"type": "string", "description": "Product name or description to search for"},
            },
        },
    },
    "lookup_commerce_customer": {
        "description": "Find the caller's store account (recent orders) using the phone number they are calling from.",
        "parameters": {"type": "object", "properties": {}},
    },
}

ALL_TOOL_NAMES = list(TOOL_DEFINITIONS.keys())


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
            "provider": "openai",
            "model": agent_config.get("llm_model") or "gpt-4o-mini",
            "messages": [{"role": "system", "content": system_prompt}],
            "tools": build_tool_list(list(agent_config.get("enabled_tools") or []), server_url, webhook_secret),
        },
        "voice": {"provider": "vapi", "voiceId": agent_config.get("voice_id") or "Elliot"},
        "server": {"url": server_url, "secret": webhook_secret},
        "serverMessages": ["status-update", "end-of-call-report", "tool-calls", "transcript"],
        "analysisPlan": {"summaryPlan": {"enabled": True}},
    }
