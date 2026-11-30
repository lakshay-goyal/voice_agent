"""Prove delivery claims, rollback and duplicate races; needs local Postgres."""

import asyncio
import os
import smtplib
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import Settings
from shared.events import DomainEvent, EventType
from services.notification_service import consumer as consumer_module, metrics, repository
from services.notification_service.channel_router import UnsupportedChannelError
from services.notification_service.consumer import NotificationConsumer
from tests.test_notification_repository import (
    ACME,
    GLOBEX,
    notification_database,
    row,
    seed_notification,
    source_events,
)


class FakeChannelRouter:
    """Record observable provider deliveries and run a competing delivery during send."""

    def __init__(self, database, errors=(), on_send=None, delay=0):
        self.database = database
        self.errors = list(errors)
        self.on_send = on_send
        self.delay = delay
        self.deliveries = []
        self.source_id = None

    async def send(self, channel, recipient, subject, body):
        stored = await self.database.fetchrow(
            "SELECT * FROM notifications WHERE source_event_id=$1", self.source_id
        )
        self.deliveries.append(
            (channel, recipient, subject, body, self.database.open_transactions, dict(stored))
        )
        await asyncio.sleep(self.delay)
        if self.on_send:
            await self.on_send()
        if self.errors:
            error = self.errors.pop(0)
            if error:
                raise error
        if channel == "fax":
            raise UnsupportedChannelError("unsupported channel")


def event(**overrides):
    values = dict(
        event_type=EventType.NOTIFICATION_REQUESTED,
        tenant_id=ACME,
        payload={"recipient": "bob@example.com", "subject": "Subject", "body": "Body"},
    )
    values.update(overrides)
    return DomainEvent(**values)


def make_consumer(database, source, **router_options):
    router = FakeChannelRouter(database, **router_options)
    router.source_id = source.event_id
    worker = NotificationConsumer(
        database,
        object(),
        Settings(
            _env_file=None, service_name="notification-service", support_team_email="support@example.com"
        ),
        router,
    )
    return worker, router


def count(counter, *labels):
    return counter.labels(*labels)._value.get()


async def stored_for(database, source):
    return await database.fetchrow("SELECT * FROM notifications WHERE source_event_id=$1", source.event_id)


async def processed(database, source):
    return await database.fetchval(
        "SELECT 1 FROM processed_events WHERE consumer_name='notification-service' AND event_id=$1",
        source.event_id,
    )


def test_tp09_slow_provider_runs_after_claim_without_transaction():
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source, delay=0.2)
            before = count(metrics.NOTIFICATIONS_SENT, "email", "sent")
            assert await worker._handle_once(source) == "success"
            sent = router.deliveries[0]
            assert sent[4] == 0
            assert sent[5]["status"] == "sending" and sent[5]["sending_started_at"]
            stored = await stored_for(database, source)
            assert (stored["status"], stored["attempts"]) == ("sent", 1)
            events = await source_events(database, source.event_id)
            assert len(events) == 1 and events[0]["event_type"] == EventType.NOTIFICATION_SENT
            assert events[0]["envelope"]["payload"] == {
                "notification_id": str(stored["id"]),
                "channel": "email",
                "recipient": "bob@example.com",
            }
            assert count(metrics.NOTIFICATIONS_SENT, "email", "sent") == before + 1

    asyncio.run(scenario())


def test_tp10_committed_processed_marker_skips_preparation():
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source)
            assert await worker._handle_once(source) == "success"
            assert await worker._handle_once(source) == "duplicate"
            assert len(router.deliveries) == 1
            assert len(await source_events(database, source.event_id)) == 1

    asyncio.run(scenario())


def test_tp11_competing_prepare_cannot_send_claimed_row():
    async def scenario():
        async with notification_database() as database:
            source = event()
            second, second_router = make_consumer(database, source)

            async def compete():
                assert await second.prepare(source) is None

            first, router = make_consumer(database, source, on_send=compete)
            before = count(metrics.NOTIFICATION_DELIVERY_SKIPS, "sending")
            await first._handle_once(source)
            assert len(router.deliveries) == 1 and not second_router.deliveries
            assert count(metrics.NOTIFICATION_DELIVERY_SKIPS, "sending") == before + 1

    asyncio.run(scenario())


def test_tp12_record_failure_leaves_claim_and_redelivery_never_resends(monkeypatch):
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source)
            original = repository.mark_notification_sent

            async def fail(*args):
                raise asyncpg.PostgresError("record unavailable")

            monkeypatch.setattr(repository, "mark_notification_sent", fail)
            with pytest.raises(asyncpg.PostgresError):
                await worker._handle_once(source)
            assert not await processed(database, source)
            monkeypatch.setattr(repository, "mark_notification_sent", original)
            assert await worker._handle_once(source) == "success"
            assert len(router.deliveries) == 1
            assert (await stored_for(database, source))["status"] == "sending"
            assert not await source_events(database, source.event_id)
            assert await processed(database, source)

    asyncio.run(scenario())


def test_tp13_claim_database_error_sends_nothing():
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source)
            database.fail_next_transaction = True
            with pytest.raises(OSError, match="db down"):
                await worker._handle_once(source)
            assert not router.deliveries
            assert await stored_for(database, source) is None
            assert not await processed(database, source)

    asyncio.run(scenario())


def test_tp14_losing_processed_race_still_records_known_delivery():
    async def scenario():
        async with notification_database() as database:
            source = event()
            second, second_router = make_consumer(database, source)

            async def compete():
                assert await second._handle_once(source) == "success"

            first, router = make_consumer(database, source, on_send=compete)
            assert await first._handle_once(source) == "duplicate"
            assert len(router.deliveries) == 1 and not second_router.deliveries
            assert (await stored_for(database, source))["status"] == "sent"
            assert len(await source_events(database, source.event_id)) == 1

    asyncio.run(scenario())


def test_tp15_permanent_failure_is_masked_and_acknowledged():
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, _ = make_consumer(
                database, source, errors=[smtplib.SMTPRecipientsRefused({"bob@example.com": (550, b"no")})]
            )
            before = count(metrics.NOTIFICATIONS_SENT, "email", "failed")
            assert await worker._handle_once(source) == "success"
            stored = await stored_for(database, source)
            assert (stored["status"], stored["attempts"]) == ("failed", 1)
            assert "bob@example.com" not in stored["error_message"]
            events = await source_events(database, source.event_id)
            assert len(events) == 1 and events[0]["event_type"] == EventType.NOTIFICATION_FAILED
            assert events[0]["envelope"]["payload"]["error"] == stored["error_message"]
            assert count(metrics.NOTIFICATIONS_SENT, "email", "failed") == before + 1

    asyncio.run(scenario())


def test_tp16_unsupported_channel_records_failure_once():
    async def scenario():
        async with notification_database() as database:
            source = event(payload={"recipient": "bob@example.com", "channel": "fax"})
            worker, router = make_consumer(database, source)
            assert await worker._handle_once(source) == "success"
            stored = await stored_for(database, source)
            assert (stored["status"], stored["attempts"]) == ("failed", 1)
            assert len(router.deliveries) == 1
            assert (await source_events(database, source.event_id))[0][
                "event_type"
            ] == EventType.NOTIFICATION_FAILED

    asyncio.run(scenario())


def test_tp17_failed_alert_counts_its_severity():
    async def scenario():
        async with notification_database() as database:
            source = event(event_type=EventType.ALERT_RAISED, payload={"severity": "critical"})
            worker, _ = make_consumer(database, source, errors=[smtplib.SMTPException("refused")])
            before = count(metrics.NOTIFICATION_ALERTS, "critical", "failed")
            assert await worker._handle_once(source) == "success"
            assert (await stored_for(database, source))["status"] == "failed"
            assert len(await source_events(database, source.event_id)) == 1
            assert count(metrics.NOTIFICATION_ALERTS, "critical", "failed") == before + 1

    asyncio.run(scenario())


def test_tp18_temporary_failure_retries_and_records_attempts():
    async def scenario():
        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source, errors=[ConnectionError("temporary")])
            before = count(metrics.NOTIFICATION_SEND_RETRIES, "email")
            await worker._handle_once(source)
            stored = await stored_for(database, source)
            assert (stored["status"], stored["attempts"]) == ("sent", 2)
            assert len(router.deliveries) == 2
            assert count(metrics.NOTIFICATION_SEND_RETRIES, "email") == before + 1

    asyncio.run(scenario())


def test_tp19_late_result_cannot_overwrite_sweep_unknown():
    async def scenario():
        from services.notification_service.stuck_sweep import StuckNotificationSweeper

        async with notification_database() as database:
            source = event()

            async def sweep_during_send():
                await database.execute(
                    "UPDATE notifications SET sending_started_at=now()-interval '11 minutes' WHERE tenant_id=$1 AND source_event_id=$2",
                    ACME,
                    source.event_id,
                )
                await StuckNotificationSweeper(database, Settings()).sweep()

            worker, _ = make_consumer(database, source, on_send=sweep_during_send)
            before = count(metrics.NOTIFICATION_DELIVERY_SKIPS, "late_result")
            prepared = await worker.prepare(source)
            assert prepared.recorded is False
            assert (await stored_for(database, source))["status"] == "unknown"
            assert not [
                item
                for item in await source_events(database, source.event_id)
                if item["event_type"] == EventType.NOTIFICATION_SENT
            ]
            assert count(metrics.NOTIFICATION_DELIVERY_SKIPS, "late_result") == before + 1

    asyncio.run(scenario())


def test_tp20_invalid_tenants_are_acknowledged_without_notification():
    async def scenario():
        async with notification_database() as database:
            before = count(metrics.NOTIFICATION_DELIVERY_SKIPS, "invalid_tenant")
            for tenant in (None, "not-a-uuid"):
                source = event(tenant_id=tenant)
                worker, router = make_consumer(database, source)
                assert await worker._handle_once(source) == "success"
                assert await stored_for(database, source) is None
                assert not router.deliveries
            assert count(metrics.NOTIFICATION_DELIVERY_SKIPS, "invalid_tenant") == before + 2

    asyncio.run(scenario())


def test_tp21_unknown_tenant_claim_fails_before_send():
    async def scenario():
        async with notification_database() as database:
            source = event(tenant_id=str(uuid4()))
            worker, router = make_consumer(database, source)
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                await worker._handle_once(source)
            assert not router.deliveries and await stored_for(database, source) is None

    asyncio.run(scenario())


def test_tp22_missing_recipient_writes_nothing_and_skips_alert():
    async def scenario():
        async with notification_database() as database:
            await database.execute("UPDATE tenants SET alert_email=NULL WHERE id=$1", ACME)
            before = count(metrics.NOTIFICATION_ALERTS, "warning", "skipped")
            for source in (event(payload={}), event(event_type=EventType.ALERT_RAISED, payload={})):
                worker, router = make_consumer(database, source)
                worker.settings.support_team_email = ""
                assert await worker._handle_once(source) == "success"
                assert not router.deliveries and await stored_for(database, source) is None
            assert count(metrics.NOTIFICATION_ALERTS, "warning", "skipped") == before + 1

    asyncio.run(scenario())


def test_tp23_alert_selects_tenant_email_then_support_fallback():
    async def scenario():
        async with notification_database() as database:
            before = count(metrics.NOTIFICATION_ALERTS, "warning", "sent")
            for address, expected in [("ops@acme.test", "ops@acme.test"), (None, "support@example.com")]:
                await database.execute("UPDATE tenants SET alert_email=$2 WHERE id=$1", ACME, address)
                source = event(
                    event_type=EventType.ALERT_RAISED,
                    payload={"alert_name": "Delivery", "severity": "warning"},
                )
                worker, router = make_consumer(database, source)
                await worker._handle_once(source)
                assert router.deliveries[0][1:3] == (expected, "[ALERT][warning] Delivery")
            assert count(metrics.NOTIFICATION_ALERTS, "warning", "sent") == before + 2

    asyncio.run(scenario())


def test_tp24_wrong_tenant_or_finished_source_never_resends(caplog):
    async def scenario():
        async with notification_database() as database:
            existing = await seed_notification(database, status="sent")
            for tenant, reason in [(GLOBEX, "missing"), (ACME, "sent")]:
                source = event(tenant_id=tenant, event_id=str(existing["source_event_id"]))
                worker, router = make_consumer(database, source)
                before = count(metrics.NOTIFICATION_DELIVERY_SKIPS, reason)
                await worker._handle_once(source)
                await database.execute(
                    "DELETE FROM processed_events WHERE consumer_name='notification-service' AND event_id=$1",
                    source.event_id,
                )
                assert not router.deliveries
                assert (await row(database, str(existing["id"])))["status"] == "sent"
                assert not await source_events(database, source.event_id)
                assert count(metrics.NOTIFICATION_DELIVERY_SKIPS, reason) == before + 1
            assert not await database.fetchval(
                "SELECT 1 FROM notifications WHERE tenant_id=$1 AND source_event_id=$2",
                GLOBEX,
                str(existing["source_event_id"]),
            )
            assert any(record.levelname == "WARNING" for record in caplog.records)
            assert "bob@example.com" not in caplog.text

    asyncio.run(scenario())


def test_tp25_consumer_hooks_write_nothing():
    async def scenario():
        from services.notification_service.delivery import DeliveryResult, PreparedDelivery
        from services.notification_service.notification_request import NotificationRequest

        async with notification_database() as database:
            source = event()
            worker, router = make_consumer(database, source)
            prepared = PreparedDelivery(
                str(uuid4()),
                NotificationRequest("email", "bob@example.com", "", "", None),
                DeliveryResult(1),
                True,
            )
            await worker.handle_event(source, database.connection)
            await worker.handle_prepared(source, database.connection, prepared)
            assert not router.deliveries and await stored_for(database, source) is None
            assert not await source_events(database, source.event_id)

    asyncio.run(scenario())


@pytest.mark.parametrize("failed", [False, True])
def test_tp37_record_outbox_failure_rolls_back_state_and_metrics(monkeypatch, failed):
    async def scenario():
        async with notification_database() as database:
            source = event(event_type=EventType.ALERT_RAISED, payload={"severity": "critical"})
            worker, router = make_consumer(
                database, source, errors=[smtplib.SMTPException("refused")] if failed else []
            )
            status = "failed" if failed else "sent"
            before = count(metrics.NOTIFICATIONS_SENT, "email", status)
            alerts_before = count(metrics.NOTIFICATION_ALERTS, "critical", status)

            async def fail_save(*args):
                raise asyncpg.PostgresError("outbox down")

            monkeypatch.setattr(consumer_module, "save_event_to_outbox", fail_save)
            with pytest.raises(asyncpg.PostgresError):
                await worker._handle_once(source)
            assert (await stored_for(database, source))["status"] == "sending"
            assert not await source_events(database, source.event_id)
            assert count(metrics.NOTIFICATIONS_SENT, "email", status) == before
            assert count(metrics.NOTIFICATION_ALERTS, "critical", status) == alerts_before
            assert await worker._handle_once(source) == "success"
            assert len(router.deliveries) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_tp38_terminal_claim_never_resends(status):
    async def scenario():
        async with notification_database() as database:
            existing = await seed_notification(database, status=status)
            source = event(event_id=str(existing["source_event_id"]))
            worker, router = make_consumer(database, source)
            before = count(metrics.NOTIFICATION_DELIVERY_SKIPS, status)
            assert await worker.prepare(source) is None
            assert not router.deliveries
            assert dict(await stored_for(database, source)) == dict(existing)
            assert count(metrics.NOTIFICATION_DELIVERY_SKIPS, status) == before + 1

    asyncio.run(scenario())


def test_tp41_alert_email_read_uses_pool_outside_transaction(monkeypatch):
    async def scenario():
        async with notification_database() as database:
            original = repository.get_tenant_alert_email

            async def outside_transaction(connection, tenant_id):
                assert database.open_transactions == 0
                return await original(connection, tenant_id)

            monkeypatch.setattr(repository, "get_tenant_alert_email", outside_transaction)
            await database.execute("UPDATE tenants SET alert_email='ops@acme.test' WHERE id=$1", ACME)
            source = event(event_type=EventType.ALERT_RAISED, payload={"alert_name": "Delivery"})
            worker, router = make_consumer(database, source)
            await worker._handle_once(source)
            assert router.deliveries[0][1] == "ops@acme.test"
            assert (await stored_for(database, source))["status"] == "sent"

    asyncio.run(scenario())
