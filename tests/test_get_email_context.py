"""The caller's e-mail thread, both directions, and nobody else's; needs reachable Postgres."""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.tools.get_email_context import GetEmailContextTool
from tests.live_tool_support import add_customer, moment, tool_scenario


async def add_received(database, tenant, subject, day, body="Hello", customer_id="own"):
    await database.execute(
        """
        INSERT INTO customer_emails (tenant_id, customer_id, provider_event_id, from_email,
                                     subject, body_text, received_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        """,
        tenant.tenant_id,
        tenant.customer_id if customer_id == "own" else customer_id,
        str(uuid4()),
        tenant.email,
        subject,
        body,
        moment(day),
    )


async def add_notification(
    database, tenant, subject, day, recipient=None, channel="email", status="sent", call_id=None
):
    await database.execute(
        """
        INSERT INTO notifications (tenant_id, source_event_id, channel, recipient, subject, body, status, sent_at, call_id)
        VALUES ($1, $2, $3, $4, $5, 'Our answer', $6, $7, $8)
        """,
        tenant.tenant_id,
        uuid4(),
        channel,
        recipient or tenant.email,
        subject,
        status,
        moment(day),
        call_id,
    )


def test_received_and_sent_emails_are_merged_newest_first():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            await add_received(scenario.database, caller, "Where is it?", 1)
            await add_notification(scenario.database, caller, "It is on its way", 2, "ROBIN@Example.com")
            await add_received(scenario.database, caller, "Thanks", 3, body="Thank\n\n  you  " + "x" * 900)
            result = await GetEmailContextTool().run(scenario.context(caller), {})
            assert result["found"] is True
            assert [(email["direction"], email["subject"]) for email in result["emails"]] == [
                ("received", "Thanks"),
                ("sent", "It is on its way"),
                ("received", "Where is it?"),
            ]
            assert result["emails"][1] == {
                "date": "2026-11-02",
                "direction": "sent",
                "subject": "It is on its way",
                "excerpt": "Our answer",
            }
            assert result["emails"][0]["excerpt"].startswith("Thank you x")
            assert len(result["emails"][0]["excerpt"]) == 500

            newest_only = await GetEmailContextTool().run(scenario.context(caller), {"limit": 0})
            assert [email["subject"] for email in newest_only["emails"]] == ["Thanks"]

    asyncio.run(run())


def test_only_sent_emails_to_the_callers_own_address_count():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            await add_notification(scenario.database, caller, "Someone else", 1, "other@example.com")
            await add_notification(scenario.database, caller, "A text message", 1, channel="sms")
            await add_notification(scenario.database, caller, "Never left", 1, status="failed")
            await add_notification(scenario.database, caller, "Unknown delivery", 1, status="unknown")
            await add_received(scenario.database, caller, "Unrecognised sender", 1, customer_id=None)
            result = await GetEmailContextTool().run(scenario.context(caller), {})
            assert result["found"] is False
            assert result["emails"] == []

    asyncio.run(run())


def test_customer_without_an_address_does_not_match_other_emails():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            await scenario.database.execute(
                "UPDATE customers SET email = NULL WHERE tenant_id = $1", caller.tenant_id
            )
            await add_notification(scenario.database, caller, "Old address", 1)
            assert (await GetEmailContextTool().run(scenario.context(caller), {}))["found"] is False

    asyncio.run(run())


def test_same_address_at_another_tenant_stays_private():
    async def run():
        async with tool_scenario() as scenario:
            await add_received(scenario.database, scenario.second, "Other tenant", 1)
            await add_notification(scenario.database, scenario.second, "Other tenant", 2)
            for customer_id in (scenario.first.customer_id, scenario.second.customer_id):
                result = await GetEmailContextTool().run(
                    scenario.context(scenario.first, customer_id=customer_id), {}
                )
                assert result["emails"] == []

    asyncio.run(run())


def test_unknown_caller_gets_a_message():
    async def run():
        async with tool_scenario() as scenario:
            context = scenario.context(scenario.first)
            context.customer_id = None
            result = await GetEmailContextTool().run(context, {})
            assert result["found"] is False
            assert "not a known customer" in result["message"]

    asyncio.run(run())


def test_shared_address_never_shows_what_was_sent_to_the_other_customer():
    """A family or a company may share one address; the call tells whose e-mail it was."""

    async def run():
        async with tool_scenario() as scenario:
            caller, database = scenario.first, scenario.database
            other = await add_customer(database, caller.tenant_id, "+15557770002", "Robin@example.com")
            other_call = await database.fetchval(
                """
                INSERT INTO calls (tenant_id, customer_id, direction, status)
                VALUES ($1, $2, 'inbound', 'finalized') RETURNING id
                """,
                caller.tenant_id,
                other,
            )
            await add_notification(database, caller, "Refund of the other customer", 1, call_id=other_call)
            await add_notification(database, caller, "Own summary", 2, call_id=caller.call_id)
            await add_notification(database, caller, "From no call at all", 3)

            for customer_id, expected in ((caller.customer_id, "Own"), (other, "Refund of the other")):
                result = await GetEmailContextTool().run(scenario.context(caller, customer_id), {})
                subjects = [email["subject"] for email in result["emails"]]
                assert len(subjects) == 1 and subjects[0].startswith(expected)

    asyncio.run(run())
