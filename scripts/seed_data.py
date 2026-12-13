"""
Fill the api with demo data for BOTH demo tenants (acme + globex).

Per tenant: one default agent config (every catalog tool enabled), a few help
articles and 3-4 customers. Globex shares ONE phone number with acme
(+15550000003) to prove tenant isolation: the same person can be a customer
of two companies, and each company only sees its own record.

Every request uses the tenant's own API key (X-Api-Key), exactly like a real
tenant backend would. The tenant comes from the key, never from the body.

Run with:  python -m scripts.seed_data   (the api must be running)

Safe to run again: existing items are reused; old demo configs gain missing tools.
"""

import os
import sys
from pathlib import Path

import httpx

# Allow "python scripts/seed_data.py" as well as "python -m scripts.seed_data".
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.tenancy import DEFAULT_TENANT_ID, SECOND_TENANT_ID  # noqa: E402
from shared.voice.tool_catalog import ALL_TOOL_NAMES  # noqa: E402

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8010")
# Platform operator key (tenants, dead letters). Kept because the demo imports it.
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "change-me-admin-key")
# Development tenant keys created by migration 002 (only their SHA-256 is stored).
ACME_API_KEY = os.getenv("ACME_API_KEY", "acme-dev-key")
GLOBEX_API_KEY = os.getenv("GLOBEX_API_KEY", "globex-dev-key")

# One catalog controls both the advertised tools and the seeded permissions.
DEMO_TOOLS = list(ALL_TOOL_NAMES)

ACME_SEED = {
    "tenant_id": DEFAULT_TENANT_ID,
    "api_key": ACME_API_KEY,
    "agent_config": {
        "name": "Friendly Support Agent",
        "system_prompt": (
            "You are a friendly and patient customer support agent for Acme Retail, an online store. "
            "Keep answers short and clear, because this is a phone call. "
            "Always search the knowledge base before answering a policy question. "
            "Use the order tools to check order status. "
            "If you cannot solve the problem, create a support ticket and tell the customer "
            "the reference. Offer a callback or a transfer to a human when the customer asks. "
            "Never invent prices, dates or policies."
        ),
        "first_message": "Hi! This is Riley from Acme customer support. How can I help you today?",
        "voice_id": "Elliot",
        "llm_model": "gpt-4o-mini",
        "enabled_tools": DEMO_TOOLS,
        "is_default": True,
    },
    "articles": [
        {
            "title": "Refund policy",
            "content": "You can request a refund within 30 days of delivery. Refunds go back to the "
            "original payment method and usually arrive within 5-7 business days after approval.",
        },
        {
            "title": "Shipping times",
            "content": "Standard shipping takes 3-5 business days. Express shipping takes 1-2 business days. "
            "You get a tracking link by email as soon as your order ships.",
        },
        {
            "title": "Password reset",
            "content": "Click 'Forgot password' on the login page and enter your email. The reset link "
            "is valid for 1 hour. Check your spam folder if you do not see it.",
        },
        {
            "title": "Plan upgrade",
            "content": "You can upgrade from Basic to Pro at any time under Settings > Billing. "
            "You only pay the price difference for the rest of the current month.",
        },
        {
            "title": "Contact hours",
            "content": "Our human support team is available Monday to Friday, 9am to 6pm Eastern Time. "
            "The voice assistant is available 24/7.",
        },
    ],
    "customers": [
        {
            "full_name": "Alice Johnson",
            "phone_number": "+15550000001",
            "email": "alice@example.com",
            "notes": "Waiting for a refund on order #1001.",
        },
        {
            "full_name": "Bob Smith",
            "phone_number": "+15550000002",
            "email": "bob@example.com",
            "notes": "Had a delivery problem last month.",
        },
        {
            "full_name": "Carol Lee",
            "phone_number": "+15550000003",
            "email": "carol@example.com",
            "notes": "Pro plan customer.",
        },
    ],
}

GLOBEX_SEED = {
    "tenant_id": SECOND_TENANT_ID,
    "api_key": GLOBEX_API_KEY,
    "agent_config": {
        "name": "Globex Electronics Helper",
        "system_prompt": (
            "You are a calm, precise support agent for Globex Electronics. "
            "Keep answers short, this is a phone call. Search the knowledge base for warranty and "
            "repair questions, use the order and product tools for order or product questions, and "
            "create a support ticket for anything you cannot solve. Never invent prices or dates."
        ),
        "first_message": "Hello, this is Globex Electronics support. What can I do for you?",
        "voice_id": "jennifer",
        "llm_model": "gpt-4o-mini",
        "enabled_tools": DEMO_TOOLS,
        "is_default": True,
    },
    "articles": [
        {
            "title": "Warranty",
            "content": "Every Globex device has a 2 year warranty. Keep your receipt; the serial number "
            "is printed on the back of the device.",
        },
        {
            "title": "Repair process",
            "content": "Book a repair online, print the free shipping label and send the device to us. "
            "Repairs take about 10 business days.",
        },
        {
            "title": "Firmware updates",
            "content": "Firmware updates install automatically at night when the device is on Wi-Fi. "
            "You can also update manually under Settings > System > Update.",
        },
    ],
    "customers": [
        {
            "full_name": "Dan Brown",
            "phone_number": "+15550001001",
            "email": "dan@example.com",
            "notes": "Laptop repair in progress.",
            "timezone": "America/Chicago",
        },
        {
            "full_name": "Erin Park",
            "phone_number": "+15550001002",
            "email": "erin@example.com",
            "notes": "Bought a TV last week.",
        },
        # Same phone number as acme's Carol Lee: proves each tenant has its own customer record.
        {
            "full_name": "Carol Lee (Globex)",
            "phone_number": "+15550000003",
            "email": "carol.lee@example.com",
            "notes": "Also an Acme customer - must never see Acme data.",
        },
        # Asked not to be called: campaigns and the dispatcher must skip / block her.
        {
            "full_name": "Frank Miller",
            "phone_number": "+15550001004",
            "email": "frank@example.com",
            "notes": "Asked not to be called.",
            "do_not_call": True,
        },
    ],
}


def _as_list(response_json) -> list[dict]:
    """GET list endpoints may return a plain list or {"items": [...]}; accept both."""
    if isinstance(response_json, list):
        return response_json
    if isinstance(response_json, dict):
        for key in ("items", "results", "data"):
            if isinstance(response_json.get(key), list):
                return response_json[key]
    return []


def find_existing(client: httpx.Client, path: str, match_field: str, value) -> dict | None:
    """Look up an item before creating it, so a second run does not make duplicates."""
    response = client.get(path, params={"limit": 500})
    response.raise_for_status()
    for item in _as_list(response.json()):
        if item.get(match_field) == value:
            return item
    return None


def create_or_find(client: httpx.Client, path: str, body: dict, match_field: str) -> dict:
    """Find the item by `match_field`; create it only if it does not exist yet."""
    existing = find_existing(client, path, match_field, body[match_field])
    if existing is not None:
        return existing
    response = client.post(path, json=body)
    if response.status_code == 409:
        # Someone else created it between our GET and POST - look again.
        existing = find_existing(client, path, match_field, body[match_field])
        if existing is not None:
            return existing
    response.raise_for_status()
    return response.json()


def missing_tools(config: dict, wanted_tools: list[str]) -> list[str]:
    """Keep seed order when finding tools absent from an older demo config."""
    enabled = config.get("enabled_tools") or []
    return [name for name in wanted_tools if name not in enabled]


def ensure_default_agent_config(client: httpx.Client, config_body: dict) -> dict:
    """Upgrade missing demo tools before activating the config, using the versioned API."""
    config = create_or_find(client, "/agent-configs", config_body, "name")
    if missing_tools(config, config_body["enabled_tools"]):
        response = client.put(
            f"/agent-configs/{config['id']}", json={"enabled_tools": config_body["enabled_tools"]}
        )
        response.raise_for_status()
        config = response.json()
    if not config.get("is_default"):
        response = client.post(f"/agent-configs/{config['id']}/activate")
        response.raise_for_status()
        config = response.json()
    return config


def seed_tenant(tenant_seed: dict) -> dict:
    """Seed one tenant using ITS OWN API key. Returns what was created / found."""
    headers = {"X-Api-Key": tenant_seed["api_key"]}
    with httpx.Client(base_url=f"{API_BASE_URL}/api", headers=headers, timeout=10.0) as client:
        agent_config = ensure_default_agent_config(client, tenant_seed["agent_config"])
        articles = [
            create_or_find(client, "/knowledge-articles", article, "title")
            for article in tenant_seed["articles"]
        ]
        customers = [
            create_or_find(client, "/customers", customer, "phone_number")
            for customer in tenant_seed["customers"]
        ]

    return {
        "tenant_id": tenant_seed["tenant_id"],
        "api_key": tenant_seed["api_key"],
        "agent_config": agent_config,
        "articles": articles,
        "customers": customers,
    }


def seed_everything() -> dict:
    """
    Create (or reuse) all demo data for both tenants.

    Returns:
        {
          "tenants": {
              "acme":   {"tenant_id", "api_key", "agent_config", "articles", "customers"},
              "globex": {"tenant_id", "api_key", "agent_config", "articles", "customers"},
          },
          # Shortcuts to acme's data, so older callers keep working:
          "agent_config": ..., "articles": [...], "customers": [...],
        }
    """
    acme = seed_tenant(ACME_SEED)
    globex = seed_tenant(GLOBEX_SEED)
    return {
        "tenants": {"acme": acme, "globex": globex},
        "agent_config": acme["agent_config"],
        "articles": acme["articles"],
        "customers": acme["customers"],
    }


def main() -> None:
    seeded = seed_everything()
    for tenant_name, tenant_data in seeded["tenants"].items():
        print(f"== {tenant_name} ({tenant_data['tenant_id']})")
        print(
            f"   Agent config: {tenant_data['agent_config']['id']} ({tenant_data['agent_config'].get('name')})"
        )
        print(f"   Knowledge articles: {len(tenant_data['articles'])}")
        for customer in tenant_data["customers"]:
            print(f"   Customer: {customer['id']}  {customer.get('full_name')}")


if __name__ == "__main__":
    main()
