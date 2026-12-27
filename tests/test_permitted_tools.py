"""Which tools an assistant may offer, shared by inbound and outbound calls. Needs Postgres (rolled back)."""

import asyncio
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.voice.permitted_tools import keep_permitted_tools
from tests.rollback_database import insert_tenant, rollback_database


async def set_permission(database, tenant_id, tool_name, allowed):
    await database.execute(
        "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, $2, $3)",
        tenant_id,
        tool_name,
        allowed,
    )


def test_only_explicitly_allowed_tools_of_this_tenant_stay_in_their_order():
    config = {"name": "Agent", "enabled_tools": ["send_email", "lookup_order", "search_policies"]}

    async def run():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            await set_permission(database, tenant, "search_policies", True)
            await set_permission(database, tenant, "send_email", True)
            await set_permission(database, tenant, "lookup_order", False)
            await set_permission(database, other_tenant, "lookup_order", True)
            return (
                await keep_permitted_tools(database, tenant, config),
                await keep_permitted_tools(database, other_tenant, config),
                await keep_permitted_tools(database, tenant, {"name": "Agent", "enabled_tools": None}),
            )

    own, other, without_tools = asyncio.run(run())
    assert own == {"name": "Agent", "enabled_tools": ["send_email", "search_policies"]}
    assert other["enabled_tools"] == ["lookup_order"]
    assert without_tools["enabled_tools"] == []
    assert len(config["enabled_tools"]) == 3  # the cached config itself is never changed
