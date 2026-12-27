"""
Inbound e-mail webhook: signature, trusted tenant, customer match, one-time delivery, limits.

Needs the local Postgres (rows are rolled back); skipped when it is not running.
"""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from fastapi import FastAPI

from services.api_service.email_webhooks.repository import list_received_emails
from services.api_service.email_webhooks.routes import router
from services.api_service.email_webhooks.schemas import (
    MAX_STORED_BODY_CHARACTERS,
    MAX_STORED_SUBJECT_CHARACTERS,
)
from shared.config import Settings
from shared.security.signatures import sign_body
from tests.rollback_database import insert_customer, insert_tenant, rollback_database

SECRET = "email-test-secret"


class Mailbox:
    """One tenant with a connected support mailbox, and the API in front of it."""

    def __init__(self, database, client, tenant, address):
        self.database, self.client = database, client
        self.tenant, self.address = tenant, address

    def body(self, **overrides) -> dict:
        body = {
            "event_id": f"evt-{uuid4()}",
            "to": self.address,
            "from": "alice@example.com",
            "subject": "Where is my order?",
            "text": "Order 1001 did not arrive.",
            "received_at": "2026-12-01T10:00:00Z",
        }
        body.update(overrides)
        return body

    async def send(self, body: dict, secret: str = SECRET) -> httpx.Response:
        raw_body = json.dumps(body).encode()
        headers = {"X-Email-Signature": sign_body(raw_body, secret)}
        return await self.client.post("/webhooks/email", content=raw_body, headers=headers)

    async def emails(self, tenant=None) -> list:
        return await self.database.fetch(
            "SELECT * FROM customer_emails WHERE tenant_id = $1 ORDER BY created_at", tenant or self.tenant
        )

    async def events(self) -> list[dict]:
        rows = await self.database.fetch(
            "SELECT envelope FROM outbox_events WHERE tenant_id = $1", self.tenant
        )
        return [row["envelope"] for row in rows]


@asynccontextmanager
async def open_mailbox():
    async with rollback_database() as database:
        tenant = await insert_tenant(database)
        address = f"support-{tenant}@example.com"
        await database.execute(
            "INSERT INTO tenant_integrations (tenant_id, provider, external_account_id) VALUES ($1, 'email', $2)",
            tenant,
            address,
        )
        app = FastAPI()
        app.include_router(router)
        app.state.database = database
        app.state.settings = Settings(_env_file=None, email_webhook_secret=SECRET)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            yield Mailbox(database, client, tenant, address)


def test_known_customer_email_is_saved_once_with_one_event(caplog):
    async def scenario():
        async with open_mailbox() as mailbox:
            customer = await insert_customer(mailbox.database, mailbox.tenant, "Alice@Example.com")
            body = mailbox.body(**{"from": "Alice <ALICE@example.com>", "to": mailbox.address.upper()})
            with caplog.at_level(logging.INFO):
                first = await mailbox.send(body)
                second = await mailbox.send(body)
            assert (first.status_code, first.json()) == (202, {"accepted": True})
            assert (second.status_code, second.json()) == (202, {"accepted": True})

            emails = await mailbox.emails()
            assert len(emails) == 1
            assert (emails[0]["customer_id"], emails[0]["from_email"]) == (customer, "alice@example.com")
            assert emails[0]["body_text"] == "Order 1001 did not arrive."
            events = await mailbox.events()
            assert [event["event_type"] for event in events] == ["email.received"]
            assert events[0]["payload"] == {
                "email_id": str(emails[0]["id"]),
                "customer_id": str(customer),
                "subject": "Where is my order?",
            }
            logged = " ".join(str(record.__dict__) for record in caplog.records if "E-mail" in record.message)
            assert logged and "alice" not in logged.lower() and mailbox.address not in logged
            assert "Order 1001" not in logged

    asyncio.run(scenario())


def test_inbox_keeps_the_envelope_but_not_a_second_copy_of_the_text():
    async def scenario():
        async with open_mailbox() as mailbox:
            body = mailbox.body()
            await mailbox.send(body)
            row = await mailbox.database.fetchrow(
                "SELECT * FROM inbox_events WHERE provider = 'email' AND provider_event_key = $1",
                f"email:{mailbox.tenant}:{body['event_id']}",
            )
            assert row["tenant_id"] == mailbox.tenant
            assert row["raw_payload"]["from"] == "alice@example.com"
            assert row["raw_payload"]["stored_text_characters"] == len(body["text"])
            assert body["text"] not in json.dumps(row["raw_payload"])

    asyncio.run(scenario())


@pytest.mark.parametrize("matching_customers", [0, 2])
def test_unknown_or_ambiguous_sender_belongs_to_nobody(matching_customers):
    async def scenario():
        async with open_mailbox() as mailbox:
            for _ in range(matching_customers):
                await insert_customer(mailbox.database, mailbox.tenant, "alice@example.com")
            assert (await mailbox.send(mailbox.body())).status_code == 202
            assert [email["customer_id"] for email in await mailbox.emails()] == [None]
            assert (await mailbox.events())[0]["payload"]["customer_id"] is None

    asyncio.run(scenario())


def test_customer_of_another_tenant_is_never_matched():
    async def scenario():
        async with open_mailbox() as mailbox:
            other_tenant = await insert_tenant(mailbox.database)
            other_customer = await insert_customer(mailbox.database, other_tenant, "alice@example.com")
            # A tenant id in the body is only an unknown field.
            assert (await mailbox.send(mailbox.body(tenant_id=str(other_tenant)))).status_code == 202
            assert (await mailbox.emails())[0]["customer_id"] is None
            assert await mailbox.emails(other_tenant) == []
            assert await list_received_emails(mailbox.database, other_tenant, other_customer, 10) == []

    asyncio.run(scenario())


def test_forged_or_unsigned_body_is_refused_before_parsing():
    async def scenario():
        async with open_mailbox() as mailbox:
            assert (await mailbox.send(mailbox.body(), secret="wrong")).status_code == 401
            assert (await mailbox.client.post("/webhooks/email", content=b"not json")).status_code == 401
            assert await mailbox.emails() == []

    asyncio.run(scenario())


def test_unknown_mailbox_is_refused_and_leaves_nothing_behind():
    async def scenario():
        async with open_mailbox() as mailbox:
            body = mailbox.body(to="somebody@else.example")
            assert (await mailbox.send(body)).status_code == 403
            saved = await mailbox.database.fetchval(
                "SELECT count(*) FROM inbox_events WHERE provider_event_key = $1",
                f"email:{mailbox.tenant}:{body['event_id']}",
            )
            assert saved == 0 and await mailbox.emails() == []

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "overrides",
    [
        {"from": "not an address"},
        {"to": ""},
        {"event_id": ""},
        {"received_at": "2026-12-01T10:00:00"},  # no time zone
        {"text": "x" * 1_000_001},
        {"text": None},
    ],
)
def test_invalid_body_is_400_without_repeating_it(overrides):
    async def scenario():
        async with open_mailbox() as mailbox:
            response = await mailbox.send(mailbox.body(**overrides))
            assert response.status_code == 400
            assert response.json() == {"detail": "Body is not a valid e-mail webhook"}
            assert await mailbox.emails() == []

    asyncio.run(scenario())


def test_long_text_is_cut_and_nul_characters_are_removed():
    async def scenario():
        async with open_mailbox() as mailbox:
            body = mailbox.body(subject="s\x00" + "u" * 2000, text="a\x00b" + "c" * 20_000)
            assert (await mailbox.send(body)).status_code == 202
            email = (await mailbox.emails())[0]
            assert len(email["subject"]) == MAX_STORED_SUBJECT_CHARACTERS
            assert len(email["body_text"]) == MAX_STORED_BODY_CHARACTERS
            assert email["subject"].startswith("su") and email["body_text"].startswith("abc")

    asyncio.run(scenario())


def test_retry_after_the_inbox_was_cleaned_does_not_save_it_twice():
    async def scenario():
        async with open_mailbox() as mailbox:
            body = mailbox.body()
            await mailbox.send(body)
            await mailbox.database.execute("DELETE FROM inbox_events WHERE tenant_id = $1", mailbox.tenant)
            assert (await mailbox.send(body)).status_code == 202
            assert len(await mailbox.emails()) == 1 and len(await mailbox.events()) == 1

    asyncio.run(scenario())


def test_received_emails_are_listed_newest_first():
    async def scenario():
        async with open_mailbox() as mailbox:
            customer = await insert_customer(mailbox.database, mailbox.tenant, "alice@example.com")
            for day in ("02", "04", "03"):
                await mailbox.send(mailbox.body(subject=day, received_at=f"2026-12-{day}T10:00:00Z"))
            rows = await list_received_emails(mailbox.database, mailbox.tenant, customer, 2)
            assert [row["subject"] for row in rows] == ["04", "03"]
            assert set(rows[0].keys()) == {"subject", "body_text", "received_at"}

    asyncio.run(scenario())


def test_one_email_to_two_companies_is_saved_for_both():
    """The sender's mail system gives both copies the same event id."""

    async def scenario():
        async with open_mailbox() as mailbox:
            other = await insert_tenant(mailbox.database)
            other_address = f"support-{other}@example.com"
            await mailbox.database.execute(
                "INSERT INTO tenant_integrations (tenant_id, provider, external_account_id) VALUES ($1, 'email', $2)",
                other,
                other_address,
            )
            body = mailbox.body()
            for address in (mailbox.address, other_address):
                assert (await mailbox.send({**body, "to": address})).status_code == 202
            assert len(await mailbox.emails()) == len(await mailbox.emails(other)) == 1

    asyncio.run(scenario())
