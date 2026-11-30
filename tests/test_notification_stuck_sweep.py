"""Prove bounded, tenant-atomic unknown-delivery repair; Postgres except payload test."""

import asyncio
import json
import os

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import Settings
from shared.events import EventType
from services.notification_service import metrics, repository
from tests.test_notification_repository import (
    ACME,
    GLOBEX,
    notification_database,
    seed_notification,
    source_events,
)


def sweep_module():
    from services.notification_service import stuck_sweep

    return stuck_sweep


def settings(**overrides):
    return Settings(_env_file=None, service_name="notification-service", **overrides)


async def status(database, stored):
    return await database.fetchval(
        "SELECT status FROM notifications WHERE tenant_id=$1 AND id=$2", stored["tenant_id"], stored["id"]
    )


async def alerts_for(database, stored):
    rows = await database.fetch(
        "SELECT * FROM outbox_events WHERE tenant_id=$1 AND event_type='alert.raised'", stored["tenant_id"]
    )
    return [
        item
        for item in rows
        if str(stored["id"]) in item["envelope"]["payload"].get("details", {}).get("notification_ids", [])
    ]


def unknown_count():
    return metrics.NOTIFICATIONS_SENT.labels("email", "unknown")._value.get()


def test_tp02_alert_payload_bounds_ids_and_contains_no_recipients():
    payload = sweep_module().build_delivery_unknown_alert_payload(
        [f"n{number}" for number in range(1, 26)], 10
    )
    assert payload["alert_name"] == "notification_delivery_unknown"
    assert payload["severity"] == "warning"
    assert payload["details"] == {
        "count": 25,
        "notification_ids": [f"n{number}" for number in range(1, 21)],
        "timeout_minutes": 10,
    }
    assert "@" not in json.dumps(payload) and "+1" not in json.dumps(payload)


def test_tp26_sweep_marks_only_old_sending_and_preserves_event_headers():
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            call_id = await database.fetchval(
                "INSERT INTO calls (tenant_id, direction, customer_phone, status) VALUES ($1,'inbound','+15551234567','ended') RETURNING id",
                ACME,
            )
            old = [await seed_notification(database, call_id=call_id) for _ in range(2)]
            young = await seed_notification(database, age=2)
            sent = await seed_notification(database, status="sent")
            before = unknown_count()
            assert await module.StuckNotificationSweeper(database, settings()).sweep() >= 2
            for stored in old:
                assert await status(database, stored) == "unknown"
                events = await source_events(database, stored["source_event_id"])
                assert len(events) == 1 and events[0]["event_type"] == EventType.NOTIFICATION_FAILED
                envelope = events[0]["envelope"]
                assert envelope["payload"] == {
                    "notification_id": str(stored["id"]),
                    "channel": "email",
                    "recipient": "bob@example.com",
                    "error": "delivery_unknown",
                }
                assert envelope["tenant_id"] == ACME and envelope["call_id"] == str(call_id)
                assert envelope["correlation_id"] == str(call_id)
                assert (
                    await database.fetchval(
                        "SELECT error_message FROM notifications WHERE tenant_id=$1 AND id=$2",
                        ACME,
                        stored["id"],
                    )
                    == "delivery_unknown"
                )
            assert await status(database, young) == "sending" and await status(database, sent) == "sent"
            assert unknown_count() >= before + 2

    asyncio.run(scenario())


def test_tp27_one_tenant_alert_covers_only_non_alert_sources():
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            old = [await seed_notification(database) for _ in range(2)]
            alert = await seed_notification(database, source_type=EventType.ALERT_RAISED)
            await module.StuckNotificationSweeper(database, settings()).sweep()
            alerts = await alerts_for(database, old[0])
            assert len(alerts) == 1
            payload = alerts[0]["envelope"]["payload"]
            assert {str(item["id"]) for item in old}.issubset(payload["details"]["notification_ids"])
            assert str(alert["id"]) not in payload["details"]["notification_ids"]
            assert payload["details"]["count"] >= 2
            assert alerts[0]["envelope"]["source_service"] == "notification-service"
            assert "bob@example.com" not in json.dumps(payload)
            failed = (await source_events(database, alert["source_event_id"]))[0]["envelope"]
            assert failed["call_id"] is None and failed["correlation_id"]

    asyncio.run(scenario())


def test_tp28_sweep_keeps_tenants_and_alerts_separate():
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            acme = await seed_notification(database)
            globex = await seed_notification(database, tenant_id=GLOBEX)
            await module.StuckNotificationSweeper(database, settings()).sweep()
            for own, other in [(acme, globex), (globex, acme)]:
                assert await status(database, own) == "unknown"
                failed = (await source_events(database, own["source_event_id"]))[0]["envelope"]
                assert failed["tenant_id"] == str(own["tenant_id"])
                alerts = await alerts_for(database, own)
                assert len(alerts) == 1
                assert str(other["id"]) not in alerts[0]["envelope"]["payload"]["details"]["notification_ids"]

    asyncio.run(scenario())


def test_tp29_stuck_alerts_do_not_create_alert_loops(monkeypatch):
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            stored = await seed_notification(database, source_type=EventType.ALERT_RAISED)

            async def only_alert_candidate(*args):
                return [{"id": stored["id"], "tenant_id": stored["tenant_id"]}]

            monkeypatch.setattr(repository, "find_stuck_sending_notifications", only_alert_candidate)
            before = await database.fetchval(
                "SELECT count(*) FROM outbox_events WHERE tenant_id=$1 AND event_type='alert.raised'", ACME
            )
            await module.StuckNotificationSweeper(database, settings()).sweep()
            assert await status(database, stored) == "unknown"
            assert len(await source_events(database, stored["source_event_id"])) == 1
            assert not await alerts_for(database, stored)
            after = await database.fetchval(
                "SELECT count(*) FROM outbox_events WHERE tenant_id=$1 AND event_type='alert.raised'", ACME
            )
            assert after == before

    asyncio.run(scenario())


def test_tp30_repeated_sweep_is_idempotent_and_batch_is_bounded(monkeypatch):
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            stored = await seed_notification(database, age=60)
            sweeper = module.StuckNotificationSweeper(database, settings())
            await sweeper.sweep()
            before = len(await source_events(database, stored["source_event_id"]))
            await sweeper.sweep()
            assert len(await source_events(database, stored["source_event_id"])) == before == 1
            rows = [await seed_notification(database, age=60) for _ in range(2)]
            monkeypatch.setattr(module, "MAX_ROWS_PER_RUN", 1)
            assert await sweeper.sweep() <= 1
            assert sum([await status(database, item) == "unknown" for item in rows]) <= 1

    asyncio.run(scenario())


def test_tp31_timeout_setting_controls_age_and_defaults_to_ten_minutes(monkeypatch):
    async def scenario():
        module = sweep_module()
        monkeypatch.delenv("NOTIFICATION_SENDING_TIMEOUT_MINUTES", raising=False)
        assert settings().notification_sending_timeout_minutes == 10
        async with notification_database() as database:
            stored = await seed_notification(database)
            await module.StuckNotificationSweeper(
                database, settings(notification_sending_timeout_minutes=30)
            ).sweep()
            assert await status(database, stored) == "sending"

    asyncio.run(scenario())


def test_tp32_later_tenant_failure_keeps_earlier_tenant_commit(monkeypatch):
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            acme = await seed_notification(database, age=60)
            globex = await seed_notification(database, tenant_id=GLOBEX, age=59)
            original = repository.mark_notification_delivery_unknown

            async def fail_globex(connection, tenant_id, *args):
                if str(tenant_id) == GLOBEX:
                    raise asyncpg.PostgresError("globex failed")
                return await original(connection, tenant_id, *args)

            monkeypatch.setattr(repository, "mark_notification_delivery_unknown", fail_globex)
            with pytest.raises(asyncpg.PostgresError):
                await module.StuckNotificationSweeper(database, settings()).sweep()
            assert await status(database, acme) == "unknown"
            assert await source_events(database, acme["source_event_id"])
            assert await status(database, globex) == "sending"
            assert not await source_events(database, globex["source_event_id"])

    asyncio.run(scenario())


def test_tp39_finished_scan_candidate_is_not_repaired_or_alerted(monkeypatch):
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            stored = await seed_notification(database)

            async def finish_during_scan(*args):
                await database.execute(
                    "UPDATE notifications SET status='sent' WHERE tenant_id=$1 AND id=$2", ACME, stored["id"]
                )
                return [{"tenant_id": stored["tenant_id"], "id": stored["id"]}]

            monkeypatch.setattr(repository, "find_stuck_sending_notifications", finish_during_scan)
            before = unknown_count()
            assert await module.StuckNotificationSweeper(database, settings()).sweep() == 0
            assert await status(database, stored) == "sent"
            assert not await source_events(database, stored["source_event_id"])
            assert not await alerts_for(database, stored)
            assert unknown_count() == before

    asyncio.run(scenario())


def test_tp40_aggregate_alert_failure_rolls_back_whole_tenant_batch(monkeypatch):
    async def scenario():
        module = sweep_module()
        async with notification_database() as database:
            rows = [await seed_notification(database, age=60) for _ in range(2)]
            original = module.save_event_to_outbox

            async def fail_alert(connection, event):
                if event.event_type == EventType.ALERT_RAISED:
                    raise asyncpg.PostgresError("alert outbox failed")
                await original(connection, event)

            monkeypatch.setattr(module, "save_event_to_outbox", fail_alert)
            before = unknown_count()
            with pytest.raises(asyncpg.PostgresError):
                await module.StuckNotificationSweeper(database, settings()).sweep()
            for stored in rows:
                assert await status(database, stored) == "sending"
                assert not await source_events(database, stored["source_event_id"])
            assert unknown_count() == before

    asyncio.run(scenario())
