"""
MCP over HTTP in-process: who gets in, what they may call, and that the tool gateway stays in
charge. Needs reachable Postgres; everything is rolled back.
"""

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from services.api_service.mcp_server import service as mcp_service
from services.api_service.mcp_server.routes import add_mcp_endpoint, run_mcp_server
from services.api_service.mcp_server.service import MCP_TOOL_NAMES, build_provider_tool_call_id
from services.api_service.tools import send_email as send_email_module
from services.api_service.tools.gateway import ToolGateway
from services.api_service.tools.get_customer_memory import GetCustomerMemoryTool
from services.api_service.tools.get_email_context import GetEmailContextTool
from services.api_service.tools.get_order_history import GetOrderHistoryTool
from services.api_service.tools.registry import ToolRegistry
from services.api_service.tools.search_policies import SearchPoliciesTool
from services.api_service.tools.send_email import SendEmailTool
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.security.context_tokens import CallScope, create_agent_token, create_mcp_token
from shared.voice.tool_catalog import TOOL_DEFINITIONS
from tests.live_tool_support import make_test_settings, tool_scenario

MCP_URL = "http://api.test/mcp"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
EMAIL = {"to": "customer", "subject": "Your refund", "body": "It is on its way."}


@asynccontextmanager
async def running_app(scenario):
    """The /mcp endpoint with the real gateway, authorizer and tools."""
    store = InMemoryCommerceProvider()
    for tenant, order_id in ((scenario.first, "ORD-FIRST"), (scenario.second, "ORD-SECOND")):
        store.add_order(tenant.store_id, {"order_id": order_id, "customer_phone": tenant.phone})
    registry = ToolRegistry(
        [
            SearchPoliciesTool(),
            GetOrderHistoryTool(store),
            GetCustomerMemoryTool(),
            GetEmailContextTool(),
            SendEmailTool(),
        ]
    )
    app = FastAPI()
    add_mcp_endpoint(app)
    app.state.settings = scenario.settings
    app.state.database = scenario.database
    app.state.tool_gateway = ToolGateway(scenario.database, registry, scenario.settings)
    async with run_mcp_server(app):
        yield app


async def allow_tools(scenario, tenant, tool_names=MCP_TOOL_NAMES):
    for tool_name in tool_names:
        await scenario.database.execute(
            "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, $2, true)",
            tenant.tenant_id,
            tool_name,
        )


def token_for(settings, tenant, call_id=None, lifetime_seconds=60):
    scope = CallScope(tenant_id=tenant.tenant_id, call_id=call_id or tenant.call_id)
    return create_mcp_token(settings, scope, lifetime_seconds)


@asynccontextmanager
async def mcp_session(app, token):
    """The official SDK client, connected to the app without a real network."""

    def create_client(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers=headers, timeout=timeout, auth=auth
        )

    async with streamablehttp_client(
        MCP_URL, headers={"Authorization": f"Bearer {token}"}, httpx_client_factory=create_client
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


async def post(app, authorization=None, body=None, method="POST"):
    headers = {**MCP_HEADERS, **({"Authorization": authorization} if authorization is not None else {})}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        message = body or {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        return await client.request(method, MCP_URL, headers=headers, json=message)


async def list_invocations(scenario, tenant):
    return await scenario.database.fetch(
        "SELECT * FROM tool_invocations WHERE tenant_id = $1 ORDER BY started_at", tenant.tenant_id
    )


def test_sdk_client_sees_exactly_the_five_tools_of_the_shared_catalog():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            async with mcp_session(app, token_for(scenario.settings, scenario.first)) as session:
                tools = (await session.list_tools()).tools
        assert [tool.name for tool in tools] == [
            "search_policies",
            "get_order_history",
            "get_customer_memory",
            "get_email_context",
            "send_email",
        ]
        for tool in tools:
            assert tool.description == TOOL_DEFINITIONS[tool.name]["description"]
            assert tool.inputSchema == TOOL_DEFINITIONS[tool.name]["parameters"]
            assert tool.annotations.readOnlyHint is (tool.name != "send_email")

    asyncio.run(run())


def test_every_tool_runs_through_the_gateway_for_the_tokens_call():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            async with mcp_session(app, token_for(scenario.settings, scenario.first)) as session:
                orders = await session.call_tool("get_order_history", {})
                for tool_name in ("search_policies", "get_customer_memory", "get_email_context"):
                    result = await session.call_tool(tool_name, {})
                    assert result.isError is False
                    assert json.loads(result.content[0].text)["found"] is False
            order_ids = [order["order_id"] for order in json.loads(orders.content[0].text)["orders"]]
            assert order_ids == ["ORD-FIRST"]

            invocations = await list_invocations(scenario, scenario.first)
            assert {row["tool_name"] for row in invocations} == set(MCP_TOOL_NAMES) - {"send_email"}
            for row in invocations:
                assert row["status"] == "succeeded"
                assert row["call_id"] == scenario.first.call_id
                assert row["provider_tool_call_id"].startswith("mcp:")
            assert await list_invocations(scenario, scenario.second) == []

    asyncio.run(run())


def test_a_repeated_email_is_answered_from_the_first_one_but_reads_run_again():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            token = token_for(scenario.settings, scenario.first)
            async with mcp_session(app, token) as session:
                first = await session.call_tool("send_email", EMAIL)
                await session.call_tool("get_order_history", {})
                await session.call_tool("get_order_history", {})
            # A retry in a new session, with the arguments in another order.
            async with mcp_session(app, token) as session:
                retry = await session.call_tool("send_email", dict(reversed(EMAIL.items())))
            assert json.loads(first.content[0].text) == {"queued": True, "to": "r***@example.com"}
            assert json.loads(retry.content[0].text) == json.loads(first.content[0].text)

            count = await scenario.database.fetchval(
                "SELECT count(*) FROM outbox_events WHERE tenant_id = $1 AND event_type = 'notification.requested'",
                scenario.first.tenant_id,
            )
            assert count == 1
            invocations = await list_invocations(scenario, scenario.first)
            assert [row["tool_name"] for row in invocations].count("get_order_history") == 2
            (email_row,) = [row for row in invocations if row["tool_name"] == "send_email"]
            assert email_row["provider_tool_call_id"].startswith(f"mcp:{scenario.first.call_id}:send_email:")

    asyncio.run(run())


def test_email_ids_differ_per_call_and_per_content():
    call_id = uuid4()
    original = build_provider_tool_call_id(call_id, "send_email", EMAIL)
    assert build_provider_tool_call_id(call_id, "send_email", dict(EMAIL)) == original
    assert build_provider_tool_call_id(uuid4(), "send_email", EMAIL) != original
    assert build_provider_tool_call_id(call_id, "send_email", {**EMAIL, "body": "Other"}) != original


def test_tool_problems_become_safe_mcp_errors():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first, ["send_email"])
            async with mcp_session(app, token_for(scenario.settings, scenario.first)) as session:
                denied = await session.call_tool("get_order_history", {})
                assert denied.isError is True
                assert denied.content[0].text == "not_authorized"

                bad_arguments = await session.call_tool("send_email", {**EMAIL, "to": "evil@example.com"})
                assert bad_arguments.isError is True
                assert bad_arguments.content[0].text == "'to' must be 'customer' or 'support_team'"

                # Postgres refuses a NUL character; its error text must not reach the agent.
                crash = await session.call_tool("send_email", {**EMAIL, "body": "a\u0000b"})
                assert crash.isError is True
                assert crash.content[0].text == "The tool failed because of an internal error"
            # Refused calls are recorded too, that is what an audit is for.
            statuses = [row["status"] for row in await list_invocations(scenario, scenario.first)]
            assert statuses == ["failed", "failed"]

    asyncio.run(run())


@pytest.mark.parametrize("tool_name", ["get_company_context", "create_support_ticket", "no_such_tool"])
def test_tools_outside_the_mcp_list_are_refused(tool_name):
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first, [tool_name])
            async with mcp_session(app, token_for(scenario.settings, scenario.first)) as session:
                result = await session.call_tool(tool_name, {"question": "loop?"})
            assert result.isError is True
            assert result.content[0].text == "This tool is not available here"
            assert await list_invocations(scenario, scenario.first) == []

    asyncio.run(run())


def test_requests_without_a_valid_token_get_401():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            settings, caller = scenario.settings, scenario.first
            forged_settings = make_test_settings(
                mcp_token_secret="another-secret-with-at-least-32-characters"
            )
            same_secret = make_test_settings(context_agent_secret=settings.mcp_token_secret)
            scope = CallScope(tenant_id=caller.tenant_id, call_id=caller.call_id)
            valid = token_for(settings, caller)
            rejected = {
                "missing": None,
                "empty": "",
                "other scheme": f"Basic {valid}",
                "no scheme": valid,
                "expired": f"Bearer {token_for(settings, caller, lifetime_seconds=-10)}",
                "wrong secret": f"Bearer {token_for(forged_settings, caller)}",
                "wrong audience": f"Bearer {create_agent_token(same_secret, scope, 60)}",
                "other tenant's call": f"Bearer {token_for(settings, caller, scenario.second.call_id)}",
                "unknown call": f"Bearer {token_for(settings, caller, uuid4())}",
            }
            for case, authorization in rejected.items():
                response = await post(app, authorization)
                assert response.status_code == 401, case
                assert response.headers["WWW-Authenticate"] == "Bearer"
                assert response.json() == {"detail": "Missing, invalid or expired MCP token"}
            assert (await post(app, f"Bearer {valid}")).status_code == 200

    asyncio.run(run())


@pytest.mark.parametrize("status", ["finalized", "failed"])
def test_a_closed_call_gives_no_more_access(status):
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            await scenario.database.execute(
                "UPDATE calls SET status = $2 WHERE id = $1", scenario.first.call_id, status
            )
            call_email = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "send_email", "arguments": EMAIL},
            }
            token = token_for(scenario.settings, scenario.first)
            assert (await post(app, f"Bearer {token}", call_email)).status_code == 401
            assert await list_invocations(scenario, scenario.first) == []

    asyncio.run(run())


def test_successful_requests_leave_no_errors_and_no_token_in_the_log(caplog):
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            token = token_for(scenario.settings, scenario.first)
            async with mcp_session(app, token) as session:
                await session.call_tool("get_order_history", {})
            return token

    with caplog.at_level(logging.DEBUG):
        token = asyncio.run(run())
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    server_records = [record for record in caplog.records if not record.name.startswith("mcp.client")]
    assert all(token not in str(record.__dict__) for record in server_records)


def test_raw_json_rpc_gets_plain_json_and_no_session():
    """Eve's client is not the Python SDK, so check the bytes on the wire once."""

    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            authorization = f"Bearer {token_for(scenario.settings, scenario.first)}"
            initialize = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            }
            response = await post(app, authorization, initialize)
            assert response.status_code == 200
            assert response.headers["content-type"] == "application/json"
            assert "mcp-session-id" not in response.headers
            assert response.json()["result"]["serverInfo"]["name"] == "voice-agent-support"
            # No event stream and no session to delete in a stateless server.
            assert (await post(app, authorization, method="GET")).status_code == 405
            assert (await post(app, authorization, method="DELETE")).status_code == 405

    asyncio.run(run())


def test_the_real_api_serves_mcp_next_to_its_other_routes_and_can_restart():
    async def database_is_reachable():
        async with tool_scenario():
            pass

    asyncio.run(database_is_reachable())  # skips when Postgres is down

    from services.api_service.main import app

    for _ in range(2):  # the SDK's session manager is single use; a restart needs a fresh one
        with TestClient(app) as client:
            assert client.post("/mcp", json={}).status_code == 401
            assert client.get("/health/live").status_code == 200
            assert client.get("/metrics").status_code == 200
            assert client.get("/api/customers").status_code == 401


async def count_queued_emails(scenario):
    return await scenario.database.fetchval(
        "SELECT count(*) FROM outbox_events WHERE tenant_id = $1 AND event_type = 'notification.requested'",
        scenario.first.tenant_id,
    )


def test_a_late_agent_can_still_read_but_no_longer_send():
    """After 80% of the time our API may have given up on the agent and send the e-mail itself."""

    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            token = token_for(scenario.settings, scenario.first, lifetime_seconds=60)
            now = time.time()
            async with mcp_session(app, token) as session:
                with pytest.MonkeyPatch.context() as patch:
                    patch.setattr(mcp_service.time, "time", lambda: now + 49)
                    late_send = await session.call_tool("send_email", EMAIL)
                    late_read = await session.call_tool("get_order_history", {})
                assert late_send.isError and "Nothing was sent" in late_send.content[0].text
                assert not late_read.isError
                assert await count_queued_emails(scenario) == 0
                assert not (await session.call_tool("send_email", EMAIL)).isError
                assert await count_queued_emails(scenario) == 1

    asyncio.run(run())


def test_email_that_failed_once_can_be_sent_again_but_only_once(monkeypatch):
    real_save = send_email_module.save_event_to_outbox
    failures = [ConnectionError("database blip")]

    async def save_after_one_failure(connection, event):
        if failures:
            raise failures.pop()
        await real_save(connection, event)

    monkeypatch.setattr(send_email_module, "save_event_to_outbox", save_after_one_failure)

    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            await allow_tools(scenario, scenario.first)
            async with mcp_session(app, token_for(scenario.settings, scenario.first)) as session:
                results = [await session.call_tool("send_email", EMAIL) for _ in range(3)]
            assert [result.isError for result in results] == [True, False, False]
            assert await count_queued_emails(scenario) == 1
            (invocation,) = await list_invocations(scenario, scenario.first)
            assert (invocation["status"], invocation["error_message"]) == ("succeeded", None)

    asyncio.run(run())


def test_customer_text_from_emails_is_not_copied_into_events():
    async def run():
        async with tool_scenario() as scenario, running_app(scenario) as app:
            caller = scenario.first
            await allow_tools(scenario, caller)
            await scenario.database.execute(
                """
                INSERT INTO customer_emails
                    (tenant_id, customer_id, provider_event_id, from_email, subject, body_text, received_at)
                VALUES ($1, $2, 'e1', 'robin@example.com', 'Hi', 'SECRET-TEXT', now())
                """,
                caller.tenant_id,
                caller.customer_id,
            )
            async with mcp_session(app, token_for(scenario.settings, caller)) as session:
                result = await session.call_tool("get_email_context", {})
            assert "SECRET-TEXT" in result.content[0].text
            envelopes = await scenario.database.fetch(
                "SELECT envelope::text AS envelope FROM outbox_events WHERE tenant_id = $1", caller.tenant_id
            )
            assert len(envelopes) == 2  # tool.requested and tool.succeeded
            assert not any("SECRET-TEXT" in row["envelope"] for row in envelopes)

    asyncio.run(run())
