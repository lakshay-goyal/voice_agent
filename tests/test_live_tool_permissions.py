"""
The live lookups respect the tenant's tool permissions; needs Postgres, all writes roll back.

  assistant-request             -> offers only the tools the tenant may use
  transfer-destination-request  -> gives a number only when transfers are allowed
"""

import asyncio
import os
from uuid import UUID, uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.webhooks.handlers import VapiWebhookHandler
from shared.config import get_settings
from tests.rollback_database import insert_tenant, rollback_database

APPROVED_NUMBER = "+15559990001"
ENABLED_TOOLS = ["get_call_history", "transfer_to_human", "lookup_order"]


async def add_business(database, permissions: dict[str, bool], enabled_tools: list[str]) -> tuple[UUID, str]:
    """A tenant with a phone line, an agent, an approved support number and these permissions."""
    tenant_id = await insert_tenant(database)
    line_id = f"line-{uuid4()}"
    await database.execute(
        "INSERT INTO tenant_phone_numbers (tenant_id, phone_number, provider_phone_number_id) VALUES ($1, $2, $3)",
        tenant_id,
        f"+{uuid4().int % 10**14:014}",
        line_id,
    )
    await database.execute(
        """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, enabled_tools, is_default)
           VALUES ($1, 'Agent', 'Help', 'Hello', $2, true)""",
        tenant_id,
        enabled_tools,
    )
    await database.execute(
        "INSERT INTO transfer_destinations (tenant_id, name, phone_number, is_default) VALUES ($1, 'Desk', $2, true)",
        tenant_id,
        APPROVED_NUMBER,
    )
    for tool_name, allowed in permissions.items():
        await database.execute(
            "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, $2, $3)",
            tenant_id,
            tool_name,
            allowed,
        )
    return tenant_id, line_id


def webhook(message_type: str, line_id: str) -> dict:
    call = {"id": f"call-{uuid4()}", "type": "inboundPhoneCall", "phoneNumberId": line_id}
    return {"message": {"type": message_type, "call": call}}


async def send(database, body: dict) -> dict:
    return await VapiWebhookHandler(database, get_settings(), None).handle(body)


async def count_transfers(database, tenant_id: UUID) -> tuple[int, int]:
    """(call_transfers rows, call.transfer_requested events) of one tenant."""
    return (
        await database.fetchval("SELECT count(*) FROM call_transfers WHERE tenant_id = $1", tenant_id),
        await database.fetchval(
            """SELECT count(*) FROM outbox_events
               WHERE event_type = 'call.transfer_requested' AND envelope->>'tenant_id' = $1""",
            str(tenant_id),
        ),
    )


def test_assistant_offers_only_tools_the_tenant_may_use():
    async def run():
        async with rollback_database() as database:
            permissions = {"get_call_history": True, "transfer_to_human": False}  # lookup_order: no row
            _, line_id = await add_business(database, permissions, ENABLED_TOOLS)
            # Another tenant's permissions must not leak in.
            await add_business(database, {"lookup_order": True}, ENABLED_TOOLS)

            answer = await send(database, webhook("assistant-request", line_id))

            tools = answer["assistant"]["model"]["tools"]
            assert [tool.get("function", {}).get("name", tool["type"]) for tool in tools] == [
                "get_call_history"
            ]

    asyncio.run(run())


def test_permitted_transfer_is_offered_and_answered_with_the_approved_number():
    async def run():
        async with rollback_database() as database:
            tenant_id, line_id = await add_business(database, {"transfer_to_human": True}, ENABLED_TOOLS)

            answer = await send(database, webhook("assistant-request", line_id))
            tool_types = [tool["type"] for tool in answer["assistant"]["model"]["tools"]]
            assert tool_types == ["function", "transferCall"]

            body = webhook("transfer-destination-request", line_id)
            first = await send(database, body)
            retried = await send(database, body)
            assert first["destination"]["number"] == APPROVED_NUMBER
            assert retried == first
            assert await count_transfers(database, tenant_id) == (1, 1)

    asyncio.run(run())


@pytest.mark.parametrize(
    "permissions,enabled_tools",
    [
        ({}, ENABLED_TOOLS),  # no permission row
        ({"transfer_to_human": False}, ENABLED_TOOLS),  # explicitly denied
        ({"transfer_to_human": True}, ["get_call_history"]),  # allowed, but not for this agent
    ],
)
def test_forbidden_transfer_gets_no_number_and_records_nothing(permissions, enabled_tools):
    async def run():
        async with rollback_database() as database:
            tenant_id, line_id = await add_business(database, permissions, enabled_tools)
            body = webhook("transfer-destination-request", line_id)

            for answer in (await send(database, body), await send(database, body)):
                assert "destination" not in answer
                assert APPROVED_NUMBER not in str(answer)
                assert answer["error"]
            assert await count_transfers(database, tenant_id) == (0, 0)

    asyncio.run(run())


class DatabaseWithBrokenPermissions:
    """Everything works, only the question "which tools may this tenant use?" fails or hangs."""

    def __init__(self, database, hangs: bool):
        self.database, self.hangs = database, hangs

    def __getattr__(self, name):
        return getattr(self.database, name)

    async def fetch(self, query, *arguments):
        if "SELECT tool_name FROM tenant_tool_permissions" not in query:
            return await self.database.fetch(query, *arguments)
        if self.hangs:
            await asyncio.sleep(60)
        raise ConnectionError("PRIVATE-TEXT")


@pytest.mark.parametrize("hangs", [False, True], ids=["fails", "hangs"])
def test_caller_is_answered_even_when_the_permissions_cannot_be_read(hangs, caplog):
    async def run():
        async with rollback_database() as database:
            _, line_id = await add_business(database, {"get_call_history": True}, ["get_call_history"])
            broken = DatabaseWithBrokenPermissions(database, hangs)
            async with asyncio.timeout(10):
                return await send(broken, webhook("assistant-request", line_id))

    answer = asyncio.run(run())
    names = [tool.get("function", {}).get("name") for tool in answer["assistant"]["model"]["tools"]]
    assert names == ["get_call_history"]
    assert "PRIVATE-TEXT" not in caplog.text
