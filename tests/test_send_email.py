"""The agent can only mail addresses we already know, and never twice; needs reachable Postgres."""

import asyncio
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.tools.base_tool import ToolArgumentError
from services.api_service.tools.send_email import MAX_BODY_LENGTH, MAX_SUBJECT_LENGTH, SendEmailTool
from tests.live_tool_support import tool_scenario

MESSAGE = {"to": "customer", "subject": "Your refund", "body": "It is on its way.\nBye"}


async def saved_events(scenario, tenant):
    rows = await scenario.database.fetch(
        """
        SELECT envelope FROM outbox_events
        WHERE tenant_id = $1 AND event_type = 'notification.requested' ORDER BY created_at
        """,
        tenant.tenant_id,
    )
    return [row["envelope"] for row in rows]


def test_email_to_the_customer_is_queued_with_the_calls_identity():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            context = scenario.context(caller)
            # An address in the arguments is ignored: only the address on file is used.
            result = await SendEmailTool().run(context, {**MESSAGE, "email": "attacker@example.com"})
            assert result == {"queued": True, "to": "r***@example.com"}

            (event,) = await saved_events(scenario, caller)
            assert event["tenant_id"] == str(caller.tenant_id)
            assert event["call_id"] == str(caller.call_id)
            assert event["correlation_id"] == str(caller.call_id)
            assert event["tool_invocation_id"] == str(context.tool_invocation_id)
            assert event["payload"] == {
                "channel": "email",
                "recipient": "robin@example.com",
                "subject": "Your refund",
                "body": "It is on its way.\nBye",
                "template": "agent_email",
            }

    asyncio.run(run())


def test_running_the_same_invocation_twice_queues_one_email():
    async def run():
        async with tool_scenario() as scenario:
            context = scenario.context(scenario.first)
            first = await SendEmailTool().run(context, MESSAGE)
            assert await SendEmailTool().run(context, MESSAGE) == first
            assert len(await saved_events(scenario, scenario.first)) == 1
            # Another invocation is another e-mail.
            await SendEmailTool().run(scenario.context(scenario.first), MESSAGE)
            assert len(await saved_events(scenario, scenario.first)) == 2

    asyncio.run(run())


def test_support_team_email_goes_to_the_tenant_or_else_the_platform_address():
    async def run():
        async with tool_scenario() as scenario:
            message = {**MESSAGE, "to": "support_team"}
            # An unknown caller may still ask us to inform the team.
            context = scenario.context(scenario.first)
            context.customer_id = None
            assert (await SendEmailTool().run(context, message))["to"] == "p***@example.com"
            await scenario.database.execute(
                "UPDATE tenants SET alert_email = 'ops@first.test' WHERE id = $1", scenario.first.tenant_id
            )
            assert (await SendEmailTool().run(scenario.context(scenario.first), message))["to"] == (
                "o***@first.test"
            )
            # The other tenant is not affected by that address.
            other = await SendEmailTool().run(scenario.context(scenario.second), message)
            assert other["to"] == "p***@example.com"

    asyncio.run(run())


def test_missing_or_unusable_address_queues_nothing_and_says_so():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            for address in (
                None,
                "",
                "no-at-sign",
                "a@example.com, b@example.com",
                "a@example.com\nBcc: b@x.y",
            ):
                await scenario.database.execute(
                    "UPDATE customers SET email = $2 WHERE id = $1", caller.customer_id, address
                )
                result = await SendEmailTool().run(scenario.context(caller), MESSAGE)
                assert result["queued"] is False, address
                assert "no e-mail address on file" in result["message"]
            assert await saved_events(scenario, caller) == []

    asyncio.run(run())


def test_unknown_customer_and_another_tenants_customer_get_no_email():
    async def run():
        async with tool_scenario() as scenario:
            unknown = scenario.context(scenario.first)
            unknown.customer_id = None
            foreign = scenario.context(scenario.first, customer_id=scenario.second.customer_id)
            for context in (unknown, foreign):
                assert (await SendEmailTool().run(context, MESSAGE))["queued"] is False
            assert await saved_events(scenario, scenario.first) == []

    asyncio.run(run())


def test_subject_cannot_carry_extra_mail_headers_and_long_text_is_cut():
    async def run():
        async with tool_scenario() as scenario:
            await SendEmailTool().run(
                scenario.context(scenario.first),
                {"to": "customer", "subject": "Hi\r\nBcc: evil@example.com\u2028there", "body": "b" * 9000},
            )
            await SendEmailTool().run(
                scenario.context(scenario.first), {"to": "customer", "subject": "s" * 900, "body": "b"}
            )
            events = await saved_events(scenario, scenario.first)
            payloads = {event["payload"]["subject"]: event["payload"]["body"] for event in events}
            assert payloads == {
                "Hi Bcc: evil@example.com there": "b" * MAX_BODY_LENGTH,
                "s" * MAX_SUBJECT_LENGTH: "b",
            }

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad_arguments",
    [
        {"to": "attacker@example.com"},
        {"to": None},
        {"to": ["customer"]},
        {"subject": "\r\n"},
        {"subject": ""},
        {"body": "   "},
    ],
)
def test_bad_arguments_are_explained_and_queue_nothing(bad_arguments):
    async def run():
        async with tool_scenario() as scenario:
            with pytest.raises(ToolArgumentError):
                await SendEmailTool().run(scenario.context(scenario.first), {**MESSAGE, **bad_arguments})
            assert await saved_events(scenario, scenario.first) == []

    asyncio.run(run())
