"""Describe the tools advertised to voice providers without importing a service.

The API registry supplies the implementations and checks that every catalog name
has exactly one implementation. Dictionary order is the default assistant order.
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

ALL_TOOL_NAMES = list(TOOL_DEFINITIONS.keys())

# Their results repeat what customers wrote or said. The text must disappear when the e-mail or
# memory is deleted, so it is never copied into events and is cleared from tool_invocations.
PRIVATE_RESULT_TOOL_NAMES = ("get_company_context", "get_customer_memory", "get_email_context")
PRIVATE_RESULT = {"private": "The text is not kept here."}
