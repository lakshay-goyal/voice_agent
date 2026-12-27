"""Inbound and outbound assistants carry the company's policies, and a failed lookup never costs the call.

The inbound tests need Postgres (rolled back); the outbound and simulator tests need nothing.
"""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.webhooks.handlers import VapiWebhookHandler
from services.voice_simulator.call_session import OUTBOUND_CALL_TYPE, CallSession
from shared.config import Settings
from shared.voice.assistant_builder import build_assistant
from tests.rollback_database import insert_customer, insert_tenant, rollback_database
from tests.test_dispatch_flow import dispatch, make_dispatcher

AGENT_CONFIG = {"name": "Agent", "system_prompt": "Help callers.", "first_message": "Hi"}


def prompt_of(assistant: dict) -> str:
    return assistant["model"]["messages"][0]["content"]


def test_context_is_added_after_the_existing_prompt_and_none_changes_nothing():
    without = build_assistant(AGENT_CONFIG, "url", "secret", "Robin", "Order question")
    assert build_assistant(AGENT_CONFIG, "url", "secret", "Robin", "Order question", None) == without
    with_context = build_assistant(AGENT_CONFIG, "url", "secret", "Robin", "Order question", "THE-BLOCK")
    assert prompt_of(with_context) == prompt_of(without) + "\n\nTHE-BLOCK"


def test_simulator_still_finds_the_call_reason_next_to_the_context():
    def reason_of(call_reason, context):
        assistant = build_assistant(AGENT_CONFIG, "url", "secret", "Robin", call_reason, context)
        return CallSession("sim-1", OUTBOUND_CALL_TYPE, "+15550000001", assistant=assistant).call_reason

    assert reason_of("Refund follow-up", "- Refunds:\n  30 days") == "Refund follow-up"
    assert reason_of(None, "- Calls:\n  Reason for this call: transfer") is None


# ----------------------------------------------------------------------
# Outbound
# ----------------------------------------------------------------------


def test_outbound_assistant_contains_policies_read_outside_the_claim_transaction():
    dispatcher = make_dispatcher()
    database = dispatcher.database

    async def fetch(query, *arguments):
        assert not database.in_transaction
        assert arguments[0] == "tenant"
        if "tenant_tool_permissions" in query:
            return []
        if "knowledge_articles" in query:
            return [{"title": "Refunds", "content": "Within 30 days."}]
        assert arguments[1] == "customer"
        return []

    database.fetch = fetch
    assert dispatch(dispatcher).outcome == "dialed"
    prompt = prompt_of(dispatcher.voice_provider.requests[0].assistant)
    assert "Within 30 days." in prompt
    assert "Reason for this call: Discuss order ORD-123" in prompt


def test_outbound_call_is_dialed_when_the_lookup_fails():
    dispatcher = make_dispatcher()

    async def fetch(query, *arguments):
        if "tenant_tool_permissions" in query:
            return []
        raise ConnectionError("database restarted")

    dispatcher.database.fetch = fetch
    assert dispatch(dispatcher).outcome == "dialed"
    prompt = prompt_of(dispatcher.voice_provider.requests[0].assistant)
    assert prompt.endswith("Reason for this call: Discuss order ORD-123")


# ----------------------------------------------------------------------
# Inbound
# ----------------------------------------------------------------------


class DatabaseWithoutPolicies:
    """The real test database, except that reading policies fails (without breaking its transaction)."""

    def __init__(self, database):
        self.database = database
        self.transaction = database.transaction
        self.fetchrow = database.fetchrow
        self.fetchval = database.fetchval
        self.execute = database.execute

    async def fetch(self, query, *arguments):
        if "knowledge_articles" in query:
            raise ConnectionError("lookup failed")
        return await self.database.fetch(query, *arguments)


async def ask_for_assistant(database, wrap=lambda database: database) -> dict:
    """One inbound call of a known customer to a tenant that has one policy."""
    tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
    line = "+1998" + str(uuid4().int)[:7]
    await database.execute(
        "INSERT INTO tenant_phone_numbers (tenant_id, phone_number) VALUES ($1, $2)", tenant, line
    )
    customer = await insert_customer(database, tenant)
    for owner, content in ((tenant, "OWN-POLICY"), (other_tenant, "FOREIGN-POLICY")):
        await database.execute(
            """INSERT INTO knowledge_articles (tenant_id, title, content, category)
               VALUES ($1, 'Refunds', $2, 'policy')""",
            owner,
            content,
        )
    await database.execute(
        """INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
           VALUES ($1, 'get_customer_memory', true)""",
        tenant,
    )
    await database.execute(
        """INSERT INTO customer_memories (tenant_id, customer_id, kind, content, source_key)
           VALUES ($1, $2, 'note', 'Prefers short answers', $3)""",
        tenant,
        customer,
        f"note:{uuid4()}",
    )
    phone = await database.fetchval("SELECT phone_number FROM customers WHERE id = $1", customer)
    body = {
        "message": {
            "type": "assistant-request",
            "call": {
                "id": f"ctx-{uuid4()}",
                "type": "inboundPhoneCall",
                "phoneNumber": {"number": line},
                "customer": {"number": phone},
            },
        }
    }
    settings = Settings(_env_file=None, telemetry_enabled=False)
    return (await VapiWebhookHandler(wrap(database), settings, None).handle(body))["assistant"]


def run_inbound(**options) -> dict:
    async def run():
        async with rollback_database() as database:
            return await ask_for_assistant(database, **options)

    return asyncio.run(run())


def test_inbound_assistant_contains_own_policies_and_caller_memory_only():
    prompt = prompt_of(run_inbound())
    assert "OWN-POLICY" in prompt
    assert "Prefers short answers" in prompt
    assert "FOREIGN-POLICY" not in prompt


def test_inbound_call_is_answered_when_the_lookup_fails():
    assistant = run_inbound(wrap=DatabaseWithoutPolicies)
    assert assistant["firstMessage"]
    assert "<company_policies>" not in prompt_of(assistant)


@pytest.mark.parametrize("outcome", ["loaded", "failed"])
def test_lookups_are_counted(outcome):
    from prometheus_client import REGISTRY

    def count():
        return REGISTRY.get_sample_value("company_context_lookups_total", {"outcome": outcome}) or 0

    before = count()
    dispatcher = make_dispatcher()

    async def fetch(query, *arguments):
        if outcome == "failed" and "knowledge_articles" in query:
            raise ConnectionError("down")
        return []

    dispatcher.database.fetch = fetch
    dispatch(dispatcher)
    assert count() == before + 1
