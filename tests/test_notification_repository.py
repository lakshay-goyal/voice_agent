"""Prove notification claims and tenant-scoped status guards; needs local Postgres.

Every fixture is rolled back so live workers cannot consume its events.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import Settings
from shared.database.connection import Database
from shared.tenancy import DEFAULT_TENANT_ID, SECOND_TENANT_ID
from services.notification_service import repository

ACME = DEFAULT_TENANT_ID
GLOBEX = SECOND_TENANT_ID


class SavepointDatabase:
    """Expose caller transactions as savepoints under an outer rollback."""

    def __init__(self, connection):
        self.connection = connection
        self.open_transactions = 0
        self.fail_next_transaction = False

    @asynccontextmanager
    async def transaction(self):
        if self.fail_next_transaction:
            self.fail_next_transaction = False
            raise OSError("db down")
        async with self.connection.transaction():
            self.open_transactions += 1
            try:
                yield self.connection
            finally:
                self.open_transactions -= 1

    async def fetch(self, query, *args):
        return await self.connection.fetch(query, *args)

    async def fetchrow(self, query, *args):
        return await self.connection.fetchrow(query, *args)

    async def fetchval(self, query, *args):
        # TP41: tenant alert lookup must borrow the pool outside a transaction.
        if "alert_email" in query:
            assert self.open_transactions == 0
        return await self.connection.fetchval(query, *args)

    async def execute(self, query, *args):
        return await self.connection.execute(query, *args)


@asynccontextmanager
async def notification_database():
    database = Database(Settings().database_url)
    try:
        await database.connect()
    except (OSError, asyncpg.PostgresError) as error:
        pytest.skip(f"Postgres unavailable: {error}")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                yield SavepointDatabase(connection)
            finally:
                await transaction.rollback()
    finally:
        await database.close()


async def claim(database, source_event_id=None, tenant_id=ACME):
    return await repository.claim_notification_for_sending(
        database.connection,
        tenant_id,
        source_event_id or str(uuid4()),
        "notification.requested",
        None,
        "email",
        "bob@example.com",
        "Subject",
        "Body",
        "summary",
    )


async def row(database, notification_id):
    return await database.fetchrow(
        "SELECT * FROM notifications WHERE tenant_id=$1 AND id=$2", ACME, notification_id
    )


async def seed_notification(
    database, tenant_id=ACME, status="sending", age=11, source_type="notification.requested", call_id=None
):
    return await database.fetchrow(
        """INSERT INTO notifications
        (tenant_id, source_event_id, source_event_type, call_id, channel, recipient, subject, body, status, sending_started_at)
        VALUES ($1,$2,$3,$4,'email','bob@example.com','Subject','Body',$5,now()-make_interval(mins => $6)) RETURNING *""",
        tenant_id,
        str(uuid4()),
        source_type,
        call_id,
        status,
        age,
    )


async def source_events(database, source_id):
    return await database.fetch(
        "SELECT * FROM outbox_events WHERE envelope->>'causation_id'=$1", str(source_id)
    )


def test_tp03_schema_has_sending_clock_index_and_status_check():
    async def scenario():
        async with notification_database() as database:
            assert await database.fetchval(
                "SELECT 1 FROM information_schema.columns WHERE table_name='notifications' AND column_name='sending_started_at'"
            )
            index = await database.fetchval(
                "SELECT indexdef FROM pg_indexes WHERE indexname='idx_notifications_tenant_status_sending'"
            )
            assert "(tenant_id, status, sending_started_at)" in index
            with pytest.raises(asyncpg.CheckViolationError):
                async with database.transaction():
                    await seed_notification(database, status="bogus")

    asyncio.run(scenario())


def test_tp04_new_claim_commits_sending_facts():
    async def scenario():
        async with notification_database() as database:
            notification_id = await claim(database)
            stored = await row(database, notification_id)
            assert stored["status"] == "sending"
            assert stored["sending_started_at"] is not None
            assert [
                stored[key]
                for key in ("channel", "recipient", "subject", "body", "template", "source_event_type")
            ] == ["email", "bob@example.com", "Subject", "Body", "summary", "notification.requested"]

    asyncio.run(scenario())


def test_tp05_only_pending_rows_can_be_claimed_once():
    async def scenario():
        async with notification_database() as database:
            source_id = str(uuid4())
            notification_id = await claim(database, source_id)
            before = dict(await row(database, notification_id))
            assert await claim(database, source_id) is None
            assert dict(await row(database, notification_id)) == before
            pending = await seed_notification(database, status="pending")
            assert await claim(database, str(pending["source_event_id"])) == str(pending["id"])
            assert await claim(database, str(pending["source_event_id"])) is None

    asyncio.run(scenario())


def test_tp06_foreign_tenant_cannot_claim_or_read_source():
    async def scenario():
        async with notification_database() as database:
            source_id = str(uuid4())
            notification_id = await claim(database, source_id)
            before = dict(await row(database, notification_id))
            assert await claim(database, source_id, GLOBEX) is None
            assert await repository.get_notification_status(database.connection, GLOBEX, source_id) is None
            assert dict(await row(database, notification_id)) == before
            assert not await database.fetchval(
                "SELECT 1 FROM notifications WHERE tenant_id=$1 AND source_event_id=$2", GLOBEX, source_id
            )

    asyncio.run(scenario())


def test_tp07_results_only_change_sending_rows_of_the_owner():
    async def scenario():
        async with notification_database() as database:
            notification_id = await claim(database)
            assert (
                await repository.mark_notification_sent(database.connection, ACME, notification_id, 2) is True
            )
            stored = await row(database, notification_id)
            assert (stored["status"], stored["attempts"]) == ("sent", 2)
            assert stored["sent_at"]
            assert (
                await repository.mark_notification_failed(
                    database.connection, ACME, notification_id, 3, "error"
                )
                is False
            )
            unknown = await seed_notification(database, status="unknown")
            assert (
                await repository.mark_notification_sent(database.connection, ACME, str(unknown["id"]), 1)
                is False
            )
            sending = await seed_notification(database)
            assert (
                await repository.mark_notification_sent(database.connection, GLOBEX, str(sending["id"]), 1)
                is False
            )
            assert (await row(database, str(sending["id"])))["status"] == "sending"

    asyncio.run(scenario())


def test_tp08_sweep_candidates_and_updates_recheck_age_status_and_tenant():
    async def scenario():
        async with notification_database() as database:
            old = await claim(database)
            await database.execute(
                "UPDATE notifications SET sending_started_at=now()-interval '11 minutes' WHERE tenant_id=$1 AND id=$2",
                ACME,
                old,
            )
            young = await seed_notification(database, age=2)
            candidates = await repository.find_stuck_sending_notifications(database, 10, 100000)
            assert any(str(item["id"]) == old and str(item["tenant_id"]) == ACME for item in candidates)
            assert young["id"] not in [item["id"] for item in candidates]
            assert (
                await repository.mark_notification_delivery_unknown(
                    database.connection, GLOBEX, old, 10, "delivery_unknown"
                )
                is None
            )
            assert (
                await repository.mark_notification_delivery_unknown(
                    database.connection, ACME, str(young["id"]), 10, "delivery_unknown"
                )
                is None
            )
            changed = await repository.mark_notification_delivery_unknown(
                database.connection, ACME, old, 10, "delivery_unknown"
            )
            assert changed["status"] == "unknown"
            assert changed["error_message"] == "delivery_unknown"
            assert (
                changed["channel"] == "email"
                and changed["recipient"] == "bob@example.com"
                and changed["source_event_id"]
            )
            assert (await row(database, old))["status"] == "unknown"
            assert (
                await repository.mark_notification_delivery_unknown(
                    database.connection, ACME, old, 10, "delivery_unknown"
                )
                is None
            )
            sent = await seed_notification(database, status="sent")
            assert (
                await repository.mark_notification_delivery_unknown(
                    database.connection, ACME, str(sent["id"]), 10, "delivery_unknown"
                )
                is None
            )

    asyncio.run(scenario())
