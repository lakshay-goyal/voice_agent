"""Memory recall stays with one customer of one tenant; needs reachable Postgres."""

import asyncio
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.tools.get_customer_memory import GetCustomerMemoryTool
from shared.customer_memory import memory_repository
from tests.live_tool_support import add_customer, moment, tool_scenario


async def add_memory(database, tenant_id, customer_id, content, day):
    await memory_repository.insert_memory(
        database, tenant_id, customer_id, "note", content, f"note:{content}", None, None, moment(day)
    )


def test_newest_memories_are_recalled_for_the_caller():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            for day in range(1, 8):
                await add_memory(
                    scenario.database, caller.tenant_id, caller.customer_id, f"Memory {day}", day
                )
            result = await GetCustomerMemoryTool().run(scenario.context(caller), {})
            assert result["found"] is True
            assert [memory["content"] for memory in result["memories"]] == [
                "Memory 7",
                "Memory 6",
                "Memory 5",
                "Memory 4",
                "Memory 3",
            ]
            assert result["memories"][0]["date"] == "2026-11-07"
            assert result["memories"][0]["kind"] == "note"

    asyncio.run(run())


def test_memories_of_another_customer_or_tenant_are_not_recalled():
    async def run():
        async with tool_scenario() as scenario:
            neighbour_id = await add_customer(
                scenario.database, scenario.first.tenant_id, "+15557770002", None
            )
            await add_memory(scenario.database, scenario.first.tenant_id, neighbour_id, "Neighbour", 1)
            await add_memory(
                scenario.database, scenario.second.tenant_id, scenario.second.customer_id, "Other tenant", 1
            )
            contexts = [
                scenario.context(scenario.first),
                scenario.context(scenario.first, customer_id=scenario.second.customer_id),
            ]
            for context in contexts:
                for arguments in ({}, {"query": "neighbour tenant"}):
                    result = await GetCustomerMemoryTool().run(context, arguments)
                    assert result["found"] is False
                    assert result["memories"] == []

    asyncio.run(run())


def test_unknown_caller_gets_a_message():
    async def run():
        async with tool_scenario() as scenario:
            context = scenario.context(scenario.first)
            context.customer_id = None
            result = await GetCustomerMemoryTool().run(context, {"query": "refund"})
            assert result["found"] is False
            assert "not a known customer" in result["message"]

    asyncio.run(run())


def test_embedding_outage_falls_back_to_the_newest_memories():
    async def run():
        # Port 9 (discard) refuses connections, like a stopped embedding service.
        async with tool_scenario(
            embedding_provider="openai", openai_base_url="http://127.0.0.1:9/v1", openai_api_key="unused"
        ) as scenario:
            caller = scenario.first
            await add_memory(scenario.database, caller.tenant_id, caller.customer_id, "Prefers e-mail", 1)
            async with asyncio.timeout(5):
                result = await GetCustomerMemoryTool().run(scenario.context(caller), {"query": "contact"})
            assert [memory["content"] for memory in result["memories"]] == ["Prefers e-mail"]

    asyncio.run(run())
