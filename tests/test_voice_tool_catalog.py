"""Keep advertised tool schemas and API implementations in sync; no Docker needed."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.tools import registry
from services.api_service.tools.base_tool import Tool, ToolContext
from shared.voice.assistant_builder import (
    ALL_TOOL_NAMES,
    TOOL_DEFINITIONS,
    build_assistant,
    build_tool_list,
)
from shared.voice.tool_catalog import TOOL_DEFINITIONS as CATALOG_DEFINITIONS

# This snapshot protects the prompt descriptions and JSON schemas sent to Vapi.
EXPECTED_TOOL_DEFINITIONS = {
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
            "properties": {
                "order_id": {"type": "string", "description": "The order number the customer gives"}
            },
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
    "lookup_crm_contact": {
        "description": "Look up the caller's CRM contact (name, masked e-mail, tags, last call outcome) using the phone number they are calling from.",
        "parameters": {"type": "object", "properties": {}},
    },
    # --- company context, policies and customer memory (002-context-agent) ---
    "get_company_context": {
        "description": (
            "Get one grounded answer that combines company policies with this customer's orders, e-mails and "
            "history. Use it when a question needs more than one of those. It can take a few seconds."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The customer's full question, including details from earlier in the call",
                }
            },
            "required": ["question"],
        },
    },
    "search_policies": {
        "description": (
            "Search the company's official policies (refunds, returns, shipping, warranty, privacy). "
            "Without a query it lists the policy titles."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What the policy question is about"}},
        },
    },
    "get_order_history": {
        "description": "List this customer's recent orders with status, delivery date, total and items.",
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "How many orders (1-10)", "default": 5}
            },
        },
    },
    "get_customer_memory": {
        "description": "Recall what we know about this customer: notes and what earlier calls were about.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Topic to recall; empty = most recent"}
            },
        },
    },
    "get_email_context": {
        "description": "Read this customer's recent e-mails with the company, received and sent.",
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "How many e-mails (1-10)", "default": 5}
            },
        },
    },
    "send_email": {
        "description": (
            "Send an e-mail to this customer's address on file, or to the support team. "
            "Only when the customer asked for it or agreed to it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "enum": ["customer", "support_team"]},
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "Plain text"},
            },
            "required": ["to", "subject", "body"],
        },
    },
    "ask_shopify_store": {
        "description": (
            "Ask this tenant's Shopify store about public products, policies or services. "
            "Use a general question without customer details, order numbers or other private data."
        ),
        "parameters": {
            "type": "object",
            "properties": {"question": {"type": "string", "description": "A public store question"}},
            "required": ["question"],
        },
    },
}


def test_advertised_tool_definitions_keep_the_existing_contract():
    assert TOOL_DEFINITIONS is CATALOG_DEFINITIONS
    assert TOOL_DEFINITIONS == EXPECTED_TOOL_DEFINITIONS
    assert ALL_TOOL_NAMES == list(EXPECTED_TOOL_DEFINITIONS)


def test_registered_implementations_match_every_advertised_tool():
    tool_registry = registry.create_tool_registry()
    assert tool_registry.names() == list(CATALOG_DEFINITIONS)
    for tool_name in tool_registry.names():
        assert tool_registry.get(tool_name).name == tool_name
    assert tool_registry.get("unknown_tool") is None


def test_tool_list_keeps_enabled_order_duplicates_and_ignores_unknown_names():
    enabled_tools = ["lookup_order", "unknown_tool", "search_knowledge_base", "lookup_order"]
    expected_tools = []
    for tool_name in ["lookup_order", "search_knowledge_base", "lookup_order"]:
        expected_tools.append(
            {
                "type": "function",
                "function": {"name": tool_name, **EXPECTED_TOOL_DEFINITIONS[tool_name]},
                "server": {
                    "url": "https://example.test/webhooks/vapi",
                    "headers": {"X-Vapi-Secret": "test-secret"},
                },
            }
        )
    assert (
        build_tool_list(enabled_tools, "https://example.test/webhooks/vapi", "test-secret") == expected_tools
    )
    assert build_tool_list([], "url", "secret") == []


def test_assistant_keeps_provider_defaults_and_the_existing_payload_shape():
    agent_config = {"name": "Support", "first_message": "Hello", "system_prompt": "Help callers."}
    assert build_assistant(agent_config, "url", "secret", "Robin", "Order question") == {
        "name": "Support",
        "firstMessage": "Hello",
        "model": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "system",
                    "content": "Help callers.\n\nYou are speaking with Robin.\nReason for this call: Order question",
                }
            ],
            "tools": [],
        },
        "voice": {"provider": "vapi", "voiceId": "Elliot"},
        "server": {
            "url": "url",
            "headers": {"X-Vapi-Secret": "secret"},
            "backoffPlan": {
                "type": "exponential",
                "maxRetries": 3,
                "baseDelaySeconds": 1,
                "excludedStatusCodes": [400, 401, 403, 404],
            },
        },
        "serverMessages": [
            "status-update",
            "end-of-call-report",
            "tool-calls",
            "transcript",
            "transfer-destination-request",
        ],
        "analysisPlan": {"summaryPlan": {"enabled": True}},
    }


def test_assistant_keeps_configured_model_voice_and_enabled_tools():
    agent_config = {
        "name": "Support",
        "first_message": "Hello",
        "system_prompt": "Help callers.",
        "llm_model": "configured-model",
        "voice_id": "configured-voice",
        "enabled_tools": ["get_customer_profile", "unknown_tool"],
    }
    assistant = build_assistant(agent_config, "url", "secret")
    assert assistant["model"]["model"] == "configured-model"
    assert assistant["voice"] == {"provider": "vapi", "voiceId": "configured-voice"}
    assert assistant["model"]["messages"] == [{"role": "system", "content": "Help callers."}]
    assert assistant["model"]["tools"] == build_tool_list(["get_customer_profile"], "url", "secret")


def test_factory_rejects_an_advertised_tool_without_an_implementation(monkeypatch):
    monkeypatch.setattr(registry, "TOOL_CLASSES", registry.TOOL_CLASSES[1:])
    with pytest.raises(ValueError, match="search_knowledge_base"):
        registry.create_tool_registry()


class UnadvertisedTool(Tool):
    """Demonstrate a registered implementation missing from the shared catalog."""

    name = "unadvertised_tool"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        return {}


def test_factory_rejects_an_implementation_missing_from_the_catalog(monkeypatch):
    monkeypatch.setattr(registry, "TOOL_CLASSES", [*registry.TOOL_CLASSES, UnadvertisedTool])
    with pytest.raises(ValueError, match="unadvertised_tool"):
        registry.create_tool_registry()


def test_registry_rejects_duplicate_implementation_names():
    with pytest.raises(ValueError, match="Duplicate tool name: unadvertised_tool"):
        registry.ToolRegistry([UnadvertisedTool(), UnadvertisedTool()])


def test_tp01_crm_catalog_stays_the_tenth_tool_and_matches_snapshot():
    assert TOOL_DEFINITIONS == EXPECTED_TOOL_DEFINITIONS
    assert ALL_TOOL_NAMES[9] == "lookup_crm_contact"


def test_context_tools_are_added_after_the_existing_ones():
    assert ALL_TOOL_NAMES[10:] == [
        "get_company_context",
        "search_policies",
        "get_order_history",
        "get_customer_memory",
        "get_email_context",
        "send_email",
        "ask_shopify_store",
    ]


def test_no_context_tool_lets_the_model_choose_whose_data_it_reads():
    """The caller is always the call's own customer (docs/CONTRACTS.md)."""
    for tool_name in ALL_TOOL_NAMES[10:]:
        arguments = set(TOOL_DEFINITIONS[tool_name]["parameters"]["properties"])
        assert arguments <= {"question", "query", "limit", "to", "subject", "body"}
    recipients = TOOL_DEFINITIONS["send_email"]["parameters"]["properties"]["to"]["enum"]
    assert recipients == ["customer", "support_team"]


def test_tp02_crm_registry_matches_catalog_order():
    from services.api_service.tools.lookup_crm_contact import LookupCrmContactTool

    tools = registry.create_tool_registry()
    assert tools.names() == list(TOOL_DEFINITIONS)
    assert isinstance(tools.get("lookup_crm_contact"), LookupCrmContactTool)
