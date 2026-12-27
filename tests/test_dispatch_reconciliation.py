"""Prove reconciliation using local fakes and Postgres; Postgres cases require the stack."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from prometheus_client import REGISTRY
from tests.test_call_repository import (
    database_test,
    insert_call,
    insert_report,
    stored_call,
    SavepointDatabase,
    ACME,
)
from shared.config import Settings
from services.call_dispatcher.job_events import DispatchEvents
from services.call_dispatcher.reconciliation import DispatchReconciler
from services.call_dispatcher.repository import DispatchRepository


class FakeDatabase:
    def __init__(self):
        self.events = []
        self.active = False
        self.transactions = 0

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        self.active = True
        yield self
        self.active = False

    async def execute(self, sql, *args):
        assert self.active
        self.events.append(args[3])

    async def fetchval(self, sql, *args):
        """The only single-value query here finishes the timed-out call's job."""
        assert self.active and "UPDATE call_jobs" in sql
        return args[0]


class FakeRepository:
    def __init__(self, database, failed=(), missing=(), grace=10):
        self.database, self.failed, self.missing, self.grace = database, failed, missing, grace

    async def fail_calls_missing_webhooks(self, connection, **kwargs):
        assert connection is self.database and connection.active
        return self.failed

    async def mark_reports_missing(self, connection, grace_minutes, limit):
        assert connection is self.database and connection.active
        return self.missing if grace_minutes == self.grace else []


def missing_call(**overrides):
    row = dict(
        id=uuid4(),
        tenant_id=uuid4(),
        call_job_id=uuid4(),
        started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ended_at=datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
        ended_reason="customer-ended-call",
    )
    return row | overrides


def reconciler(database, repository, **settings):
    config = Settings(_env_file=None, provider_status_poll_enabled=False, **settings)
    return DispatchReconciler(config, database, repository, None, DispatchEvents(config), None)


def test_tp13_failed_and_missing_events_share_one_transaction():
    database = FakeDatabase()
    missing = missing_call()
    failed = missing_call(provider_call_id="provider")
    worker = reconciler(database, FakeRepository(database, [failed], [missing]))
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert database.transactions == 1
    assert [event["event_type"] for event in database.events] == ["call.failed", "call.report.missing"]
    event = database.events[1]
    assert event["tenant_id"] == str(missing["tenant_id"])
    assert event["call_id"] == event["correlation_id"] == str(missing["id"])
    assert event["payload"] == dict(
        reason="report_timeout",
        started_at=missing["started_at"].isoformat(),
        ended_at=missing["ended_at"].isoformat(),
        ended_reason="customer-ended-call",
        call_job_id=str(missing["call_job_id"]),
    )


def test_tp14_missing_event_allows_absent_start_and_job():
    database = FakeDatabase()
    row = missing_call(started_at=None, ended_at=None, call_job_id=None)
    assert asyncio.run(reconciler(database, FakeRepository(database, missing=[row])).reconcile_calls()) == 1
    assert database.events[0]["payload"]["started_at"] is None
    assert database.events[0]["payload"]["ended_at"] is None
    assert database.events[0]["payload"]["call_job_id"] is None


def test_tp15_configured_report_grace_controls_selection(monkeypatch):
    monkeypatch.delenv("REPORT_GRACE_MINUTES", raising=False)
    assert Settings(_env_file=None).report_grace_minutes == 10
    database = FakeDatabase()
    worker = reconciler(
        database, FakeRepository(database, missing=[missing_call()], grace=3), report_grace_minutes=3
    )
    assert asyncio.run(worker.reconcile_calls()) == 1
    assert database.events[0]["event_type"] == "call.report.missing"


def test_tp34_missing_report_repair_is_counted():
    labels = {"job": "reconcile_calls", "action": "report_missing"}
    before = REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) or 0
    database = FakeDatabase()
    asyncio.run(reconciler(database, FakeRepository(database, missing=[missing_call()])).reconcile_calls())
    assert REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) == before + 1


class PollDatabase(FakeDatabase):
    """Commit event lists per action and discard writes on failure."""

    def __init__(self):
        super().__init__()
        self.open_transactions = 0

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        self.open_transactions += 1
        self.active = True
        before = list(self.events)
        try:
            yield self
        except BaseException:
            self.events = before
            raise
        finally:
            self.open_transactions -= 1
            self.active = False


class StatusProvider:
    """Return configured provider answers and expose transaction state at I/O."""

    name = "fake"

    def __init__(self, database, answers=None, on_poll=None):
        self.database, self.answers, self.on_poll = database, answers or {}, on_poll
        self.transaction_counts = []

    async def get_call_status(self, provider_call_id):
        self.transaction_counts.append(self.database.open_transactions)
        if self.on_poll:
            await self.on_poll(provider_call_id)
        answer = self.answers.get(provider_call_id)
        if isinstance(answer, Exception):
            raise answer
        return answer


def poll_metric(kind):
    return (
        REGISTRY.get_sample_value(
            "call_dispatcher_provider_status_polls_total", {"provider": "fake", "result": kind}
        )
        or 0
    )


def status_answer(kind="in-progress", ended_at=None):
    from services.call_dispatcher.voice_providers.base import ProviderCallStatus

    return ProviderCallStatus("provider", kind, "customer-ended-call", None, ended_at)


def candidate(status="in_progress", provider="provider"):
    return missing_call(
        status=status,
        provider_call_id=provider,
        updated_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        report_missing_at=None,
    )


def poll_harness(monkeypatch, silent=(), reports=(), answers=None, on_poll=None):
    from services.call_dispatcher import reconciliation as module

    database = PollDatabase()
    rows = {row["id"]: dict(row) for row in [*silent, *reports]}

    async def find_silent(*args):
        assert database.open_transactions == 0
        return [dict(row) for row in silent]

    async def find_reports(*args):
        assert database.open_transactions == 0
        return [dict(row) for row in reports]

    async def fail(connection, *args, tenant_id, call_id, **kwargs):
        row = rows[call_id]
        if row.get("error"):
            raise row["error"]
        if row.get("skip"):
            return []
        row["status"] = "failed"
        row["ended_reason"] = "missed_webhook_timeout"
        return [row]

    async def mark(connection, *args, tenant_id, call_id, **kwargs):
        row = rows[call_id]
        if row.get("skip"):
            return []
        row["report_missing_at"] = datetime.now(timezone.utc)
        return [row]

    async def touch(tenant, connection, call_id, expected_status):
        row = rows[call_id]
        if row["status"] != expected_status:
            return False
        row["updated_at"] = datetime.now(timezone.utc)
        return True

    async def marker(tenant, connection, call_id, raw):
        row = rows[call_id]
        return not row.get("skip", False)

    for name, fn in [
        ("find_calls_missing_webhooks", find_silent),
        ("find_reports_missing", find_reports),
        ("fail_calls_missing_webhooks", fail),
        ("mark_reports_missing", mark),
        ("touch_active_call", touch),
        ("insert_provider_ended_marker", marker),
    ]:
        monkeypatch.setattr(module.call_repository, name, fn)
    provider = StatusProvider(database, answers, on_poll)
    config = Settings(_env_file=None, provider_status_poll_enabled=True)
    worker = DispatchReconciler(config, database, None, provider, DispatchEvents(config), None)
    return worker, database, rows


def test_t10_tp16_active_call_gets_new_window(monkeypatch):
    row = candidate()
    worker, database, rows = poll_harness(monkeypatch, [row], answers={"provider": status_answer()})
    before = poll_metric("active")
    assert asyncio.run(worker.reconcile_calls()) == 0
    assert worker.voice_provider.transaction_counts == [0]
    assert rows[row["id"]]["status"] == "in_progress" and rows[row["id"]]["updated_at"] > row["updated_at"]
    assert database.events == [] and poll_metric("active") == before + 1


def test_t10_tp17_unknown_and_unavailable_fail(monkeypatch):
    from services.call_dispatcher.voice_providers.base import VoiceProviderUnavailableError

    calls = [candidate(provider=p) for p in ["x", "y"]]
    worker, database, rows = poll_harness(monkeypatch, calls, answers={"y": VoiceProviderUnavailableError()})
    before = {kind: poll_metric(kind) for kind in ["unknown", "unavailable"]}
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert all(rows[c["id"]]["status"] == "failed" for c in calls)
    assert [e["event_type"] for e in database.events] == ["call.failed"] * 2
    assert all(e["payload"]["reason"] == "missed_webhook_timeout" for e in database.events)
    assert all(poll_metric(k) == v + 1 for k, v in before.items())


def test_t10_tp18_no_provider_id_uses_timeout_without_poll(monkeypatch):
    worker, database, rows = poll_harness(
        monkeypatch, [candidate(provider=None)], [candidate(status="ended", provider=None)]
    )
    before = {k: poll_metric(k) for k in ["active", "ended", "unknown", "unavailable", "deferred"]}
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert sorted(e["event_type"] for e in database.events) == ["call.failed", "call.report.missing"]
    assert {k: poll_metric(k) for k in before} == before


def test_t10_tp19_poll_count_defers_remainder(monkeypatch):
    from services.call_dispatcher import reconciliation as module

    monkeypatch.setattr(module, "PROVIDER_POLLS_PER_RUN", 2)
    calls = [candidate(provider=str(i)) for i in range(3)]
    worker, database, rows = poll_harness(monkeypatch, calls)
    before = poll_metric("deferred")
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert rows[calls[2]["id"]] == calls[2] and len(database.events) == 2
    assert poll_metric("deferred") == before + 1


def test_t10_tp20_exhausted_budget_defers_every_poll(monkeypatch):
    from services.call_dispatcher import reconciliation as module

    monkeypatch.setattr(module, "PROVIDER_POLL_BUDGET_SECONDS", 0)
    calls = [candidate(provider=str(i)) for i in range(3)]
    worker, database, rows = poll_harness(monkeypatch, calls)
    before = poll_metric("deferred")
    assert asyncio.run(worker.reconcile_calls()) == 0
    assert database.events == [] and all(rows[c["id"]] == c for c in calls)
    assert poll_metric("deferred") == before + 3


def test_t10_tp21_poll_slots_alternate_lists(monkeypatch):
    from services.call_dispatcher import reconciliation as module

    monkeypatch.setattr(module, "PROVIDER_POLLS_PER_RUN", 2)
    calls = [candidate(provider=str(i)) for i in range(3)]
    report = candidate(status="ended", provider="report")
    worker, database, rows = poll_harness(monkeypatch, calls, [report])
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert rows[report["id"]]["report_missing_at"] is not None
    assert sum(rows[c["id"]]["status"] == "failed" for c in calls) == 1


def test_t10_tp22_active_missing_report_gets_new_grace(monkeypatch):
    row = candidate(status="ended")
    worker, database, rows = poll_harness(monkeypatch, reports=[row], answers={"provider": status_answer()})
    assert asyncio.run(worker.reconcile_calls()) == 0
    assert rows[row["id"]]["report_missing_at"] is None and rows[row["id"]]["updated_at"] > row["updated_at"]
    assert database.events == []


def test_t10_tp23_recheck_lost_race_saves_nothing(monkeypatch):
    for answer in [None, status_answer("ended")]:
        row = candidate() | {"skip": True}
        worker, database, rows = poll_harness(monkeypatch, [row], answers={"provider": answer})
        assert asyncio.run(worker.reconcile_calls()) == 0
        assert database.events == [] and rows[row["id"]] == row


def test_t10_tp24_database_error_keeps_prior_commit(monkeypatch):
    import asyncpg
    import pytest

    calls = [
        candidate(provider="first"),
        candidate(provider="second") | {"error": asyncpg.PostgresError("failed")},
    ]
    worker, database, rows = poll_harness(monkeypatch, calls)
    with pytest.raises(asyncpg.PostgresError):
        asyncio.run(worker.reconcile_calls())
    assert rows[calls[0]["id"]]["status"] == "failed" and len(database.events) == 1
    assert rows[calls[1]["id"]] == calls[1]


def test_t10_tp25_poll_flag_defaults_and_disabled_path(monkeypatch):
    monkeypatch.delenv("PROVIDER_STATUS_POLL_ENABLED", raising=False)
    assert Settings(_env_file=None).provider_status_poll_enabled is True
    monkeypatch.setenv("PROVIDER_STATUS_POLL_ENABLED", "false")
    assert Settings(_env_file=None).provider_status_poll_enabled is False
    before = {k: poll_metric(k) for k in ["active", "ended", "unknown", "unavailable", "deferred"]}
    database = FakeDatabase()
    repository = FakeRepository(database, [missing_call(provider_call_id="p")], [missing_call()])
    assert asyncio.run(reconciler(database, repository).reconcile_calls()) == 2
    assert database.transactions == 1 and len(database.events) == 2
    assert {k: poll_metric(k) for k in before} == before


def postgres_worker(connection, monkeypatch, answers, on_poll=None):
    from services.call_dispatcher import reconciliation as module

    monkeypatch.setattr(module, "ROWS_PER_RUN", 100000)
    monkeypatch.setattr(module, "PROVIDER_POLLS_PER_RUN", 100000)
    database = SavepointDatabase(connection)
    provider = StatusProvider(database, answers, on_poll)
    settings = Settings(_env_file=None, service_name="call-dispatcher", provider_status_poll_enabled=True)
    return DispatchReconciler(settings, database, None, provider, DispatchEvents(settings), None)


async def call_events(connection, call):
    return await connection.fetch(
        "SELECT envelope FROM outbox_events WHERE tenant_id=$1 AND envelope->>'call_id'=$2 ORDER BY created_at",
        call["tenant_id"],
        str(call["id"]),
    )


@database_test
async def test_t10_tp26_provider_ended_is_atomic_utc_event(connection, monkeypatch=None):
    # database_test does not inject fixtures: scope monkeypatch explicitly.
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        call = await insert_call(connection, status="ringing")
        ended = datetime.fromisoformat("2026-11-30T12:05:00+02:00")
        worker = postgres_worker(connection, patch, {call["provider_call_id"]: status_answer("ended", ended)})
        labels = {"job": "reconcile_calls", "action": "provider_ended"}
        before = REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) or 0
        await worker.reconcile_calls()
        assert all(count == 0 for count in worker.voice_provider.transaction_counts)
        assert (await stored_call(connection, call))["status"] == "ringing"
        events = await call_events(connection, call)
        assert len(events) == 1
        event = events[0]["envelope"]
        assert event["event_type"] == "call.ended" and event["source_service"] == "call-dispatcher"
        assert event["correlation_id"] == str(call["id"])
        assert event["payload"] == dict(
            provider_call_id=call["provider_call_id"],
            ended_reason="customer-ended-call",
            ended_at="2026-11-30T10:05:00+00:00",
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM inbox_events WHERE tenant_id=$1 AND provider_event_key=$2",
                ACME,
                f"call-event:{call['id']}:call.ended",
            )
            == 1
        )
        assert REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) == before + 1


@database_test
async def test_t10_tp27_api_marker_during_poll_prevents_duplicate(connection):
    import pytest
    from services.call_dispatcher import call_repository

    with pytest.MonkeyPatch.context() as patch:
        call = await insert_call(connection, status="ringing")

        async def on_poll(provider_id):
            if provider_id == call["provider_call_id"]:
                await call_repository.insert_provider_ended_marker(ACME, connection, call["id"], {})

        worker = postgres_worker(
            connection, patch, {call["provider_call_id"]: status_answer("ended")}, on_poll
        )
        await worker.reconcile_calls()
        await worker.reconcile_calls()
        assert await call_events(connection, call) == []
        assert (await stored_call(connection, call))["status"] == "ringing"
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM inbox_events WHERE tenant_id=$1 AND provider_event_key=$2",
                ACME,
                f"call-event:{call['id']}:call.ended",
            )
            == 1
        )


@database_test
async def test_t10_tp28_real_active_call_is_not_failed(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        call = await insert_call(connection, status="in_progress", age=61)
        worker = postgres_worker(connection, patch, {call["provider_call_id"]: status_answer()})
        await worker.reconcile_calls()
        stored = await stored_call(connection, call)
        assert stored["status"] == "in_progress" and stored["updated_at"] > call["updated_at"]
        assert await call_events(connection, call) == []


@database_test
async def test_t10_tp29_moved_call_spared_unknown_call_failed(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        moved = await insert_call(connection, status="ringing")
        failed = await insert_call(connection, status="ringing", job=True)

        async def on_poll(provider_id):
            if provider_id == moved["provider_call_id"]:
                await connection.execute(
                    "UPDATE calls SET status='ended',updated_at=now() WHERE tenant_id=$1 AND id=$2",
                    ACME,
                    moved["id"],
                )

        worker = postgres_worker(connection, patch, {}, on_poll)
        await worker.reconcile_calls()
        assert (await stored_call(connection, moved))["status"] == "ended" and await call_events(
            connection, moved
        ) == []
        assert (await stored_call(connection, failed))["ended_reason"] == "missed_webhook_timeout"
        events = await call_events(connection, failed)
        assert len(events) == 1 and events[0]["envelope"]["payload"] == dict(
            reason="missed_webhook_timeout",
            call_job_id=str(failed["call_job_id"]),
            provider_call_id=failed["provider_call_id"],
        )


@database_test
async def test_t10_tp30_reports_active_ended_and_raced(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        active, ended, raced = [await insert_call(connection) for _ in range(3)]

        async def on_poll(provider_id):
            if provider_id == raced["provider_call_id"]:
                await insert_report(connection, raced)

        worker = postgres_worker(
            connection,
            patch,
            {active["provider_call_id"]: status_answer(), ended["provider_call_id"]: status_answer("ended")},
            on_poll,
        )
        await worker.reconcile_calls()
        for call in [active, raced]:
            assert (await stored_call(connection, call))["report_missing_at"] is None
            assert await call_events(connection, call) == []
        assert (await stored_call(connection, ended))["report_missing_at"] is not None
        events = await call_events(connection, ended)
        assert len(events) == 1 and events[0]["envelope"]["event_type"] == "call.report.missing"


@database_test
async def test_t10_tp32_outbox_failure_rolls_back_ended_marker(connection):
    import pytest
    import asyncpg
    from services.call_dispatcher import reconciliation as module

    with pytest.MonkeyPatch.context() as patch:
        call = await insert_call(connection, status="ringing")
        worker = postgres_worker(connection, patch, {call["provider_call_id"]: status_answer("ended")})
        original = module.save_event_to_outbox

        async def broken_outbox(conn, event):
            if str(event.call_id) == str(call["id"]):
                raise asyncpg.PostgresError("outbox failed")
            await original(conn, event)

        patch.setattr(module, "save_event_to_outbox", broken_outbox)
        with pytest.raises(asyncpg.PostgresError):
            await worker.reconcile_calls()
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM inbox_events WHERE provider_event_key=$1",
                f"call-event:{call['id']}:call.ended",
            )
            == 0
        )
        assert await call_events(connection, call) == []
        patch.setattr(module, "save_event_to_outbox", original)
        await worker.reconcile_calls()
        assert len(await call_events(connection, call)) == 1


def test_t10_tp33_active_touch_does_not_overwrite_moved_call(monkeypatch):
    call = candidate()
    worker, database, rows = poll_harness(monkeypatch, [call], answers={"provider": status_answer()})

    async def move(provider_id):
        rows[call["id"]]["status"] = "ended"

    worker.voice_provider.on_poll = move
    assert asyncio.run(worker.reconcile_calls()) == 0
    assert rows[call["id"]]["status"] == "ended" and rows[call["id"]]["updated_at"] == call["updated_at"]
    assert database.events == []


def test_t10_tp34_budget_boundary_preserves_no_id_action(monkeypatch):
    from services.call_dispatcher import reconciliation as module

    clock = [0.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    calls = [candidate(provider="first"), candidate(provider="deferred"), candidate(provider=None)]
    worker, database, rows = poll_harness(monkeypatch, calls)

    async def advance(provider_id):
        clock[0] = 20.0

    worker.voice_provider.on_poll = advance
    before = poll_metric("deferred")
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert rows[calls[1]["id"]] == calls[1] and rows[calls[2]["id"]]["status"] == "failed"
    assert poll_metric("deferred") == before + 1


@database_test
async def test_t10_tp36_missing_end_time_uses_utc_poll_time(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        call = await insert_call(connection, status="ringing")
        worker = postgres_worker(connection, patch, {call["provider_call_id"]: status_answer("ended")})
        before = datetime.now(timezone.utc)
        await worker.reconcile_calls()
        after = datetime.now(timezone.utc)
        event = (await call_events(connection, call))[0]["envelope"]
        timestamp = event["payload"]["ended_at"]
        parsed = datetime.fromisoformat(timestamp)
        assert parsed.utcoffset().total_seconds() == 0 and before <= parsed <= after
        raw = await connection.fetchval(
            "SELECT raw_payload FROM inbox_events WHERE provider_event_key=$1",
            f"call-event:{call['id']}:call.ended",
        )
        assert raw["ended_at"] == timestamp


# Spec 16: capped abandoned-claim recovery.
class RecoveryDatabase(PollDatabase):
    """Discard both buffered state and events on transaction failure."""

    def __init__(self, jobs):
        super().__init__()
        self.jobs = {row["id"]: dict(row) for row in jobs}
        self.calls = {
            row["call_id"]: {"status": "queued", "ended_reason": None} for row in jobs if row["call_id"]
        }

    @asynccontextmanager
    async def transaction(self):
        from copy import deepcopy

        before = deepcopy((self.jobs, self.calls))
        try:
            async with super().transaction():
                yield self
        except BaseException:
            self.jobs, self.calls = before
            raise


class RecoveryRepository:
    """Apply the specified repository state changes on UUID-keyed fake rows."""

    def __init__(self, database, settled=False):
        self.database, self.settled = database, settled

    async def lock_stuck_claimed_jobs(self, connection, stuck_minutes, limit):
        assert connection.active
        return [dict(row) for row in connection.jobs.values() if row["status"] == "claimed"][:limit]

    async def reset_claimed_job(self, connection, tenant_id, job_id):
        row = connection.jobs[job_id]
        if self.settled or row["status"] != "claimed" or row["tenant_id"] != tenant_id:
            return None
        row.update(
            status="pending",
            scheduled_at=datetime.now(timezone.utc),
            recovery_resets=row["recovery_resets"] + 1,
            last_error="reset by recovery: stuck in claimed",
        )
        return dict(row)

    async def mark_job_failed(self, connection, tenant_id, job_id, call_id, key, error):
        assert call_id is None and key is None
        assert connection.jobs[job_id]["tenant_id"] == tenant_id
        connection.jobs[job_id].update(status="failed", last_error=error)

    async def fail_undialed_call(self, connection, tenant_id, call_id):
        row = connection.calls.get(call_id)
        if row and row["status"] in ("queued", "ringing"):
            row.update(status="failed", ended_reason="error")
            return True
        return False


def recovery_row(resets=0, call=False):
    return dict(
        id=uuid4(),
        tenant_id=uuid4(),
        call_id=uuid4() if call else None,
        attempts=2,
        recovery_resets=resets,
        status="claimed",
    )


def recovery_worker(database, repository=None, cap=3):
    from services.call_dispatcher.repository import DispatchRepository

    config = Settings(_env_file=None, max_stuck_job_resets=cap, stuck_job_minutes=5)
    repository = repository or (
        RecoveryRepository(database)
        if isinstance(database, RecoveryDatabase)
        else DispatchRepository(database)
    )
    return DispatchReconciler(config, database, repository, None, DispatchEvents(config), None)


def recovery_metrics():
    return tuple(
        REGISTRY.get_sample_value(name, labels) or 0
        for name, labels in (
            ("call_dispatcher_repairs_total", {"job": "recover_stuck_jobs", "action": "reset"}),
            ("call_dispatcher_repairs_total", {"job": "recover_stuck_jobs", "action": "gave_up"}),
            ("call_jobs_failed_total", {"will_retry": "false"}),
        )
    )


def test_t16_tp01_cap_decision_counts_allowed_resets():
    from services.call_dispatcher.reconciliation import decide_stuck_job_action

    for resets, cap, action in (
        (0, 3, "reset"),
        (2, 3, "reset"),
        (3, 3, "give_up"),
        (5, 3, "give_up"),
        (0, 0, "give_up"),
        (0, -1, "give_up"),
    ):
        assert decide_stuck_job_action(resets, cap) == action


def test_t16_tp02_give_up_message_and_configured_cap(monkeypatch):
    from services.call_dispatcher.reconciliation import stuck_job_give_up_error

    assert stuck_job_give_up_error(3) == "gave up: stuck in claimed after 3 recovery resets"
    monkeypatch.delenv("MAX_STUCK_JOB_RESETS", raising=False)
    assert Settings(_env_file=None).max_stuck_job_resets == 3
    monkeypatch.setenv("MAX_STUCK_JOB_RESETS", "4")
    assert Settings(_env_file=None).max_stuck_job_resets == 4


def test_t16_tp08_first_recovery_resets_job_and_commits_retry_event():
    row = recovery_row()
    database = RecoveryDatabase([row])
    before = recovery_metrics()
    assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 1
    stored = database.jobs[row["id"]]
    assert (stored["status"], stored["recovery_resets"]) == ("pending", 1)
    assert len(database.events) == 1 and database.transactions == 1
    event = database.events[0]
    assert event["call_id"] is None and event["correlation_id"] == str(row["id"])
    assert event["tenant_id"] == str(row["tenant_id"])
    assert event["payload"] == dict(
        call_job_id=str(row["id"]),
        attempt=2,
        will_retry=True,
        resets=1,
        error="stuck in claimed (dispatcher stopped before dialing)",
        next_attempt_at=stored["scheduled_at"].isoformat(),
    )
    assert recovery_metrics() == (before[0] + 1, before[1], before[2])


def test_t16_tp09_cap_fails_undialed_call_and_counts_only_committed_failure():
    row = recovery_row(3, call=True)
    database = RecoveryDatabase([row])
    before = recovery_metrics()
    assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 1
    error = "gave up: stuck in claimed after 3 recovery resets"
    assert database.jobs[row["id"]] == row | dict(status="failed", last_error=error)
    assert database.calls[row["call_id"]] == dict(status="failed", ended_reason="error")
    assert [event["event_type"] for event in database.events] == ["call_job.failed", "call.failed"]
    job_event, call_event = database.events
    assert job_event["payload"] == dict(
        call_job_id=str(row["id"]), error=error, attempt=2, will_retry=False, next_attempt_at=None, resets=3
    )
    assert call_event["payload"] == dict(reason=error, call_job_id=str(row["id"]), provider_call_id=None)
    for event in database.events:
        assert event["call_id"] == event["correlation_id"] == str(row["call_id"])
    assert recovery_metrics() == (before[0], before[1] + 1, before[2] + 1)


def test_t16_tp10_give_up_without_call_emits_only_job_failure():
    database = RecoveryDatabase([recovery_row(3)])
    assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 1
    assert [event["event_type"] for event in database.events] == ["call_job.failed"]
    assert database.events[0]["payload"]["will_retry"] is False


def test_t16_tp11_live_and_failed_calls_are_preserved():
    rows = [recovery_row(3, call=True), recovery_row(3, call=True)]
    database = RecoveryDatabase(rows)
    for row, status in zip(rows, ("in_progress", "failed")):
        database.calls[row["call_id"]]["status"] = status
    before = {key: dict(value) for key, value in database.calls.items()}
    assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 2
    assert database.calls == before
    assert [event["event_type"] for event in database.events] == ["call_job.failed"] * 2


def test_t16_tp12_settled_job_does_not_emit_or_count_reset():
    database = RecoveryDatabase([recovery_row()])
    before = recovery_metrics()
    assert (
        asyncio.run(
            recovery_worker(database, RecoveryRepository(database, settled=True)).recover_stuck_jobs()
        )
        == 0
    )
    assert database.events == [] and recovery_metrics() == before


def test_t16_tp13_mixed_batch_is_committed_together():
    rows = [recovery_row(0), recovery_row(1), recovery_row(3)]
    database = RecoveryDatabase(rows)
    assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 3
    assert database.transactions == 1 and len(database.events) == 3
    assert [database.jobs[row["id"]]["status"] for row in rows] == ["pending", "pending", "failed"]
    assert [event["payload"]["resets"] for event in database.events] == [1, 2, 3]


async def recovery_outbox(connection):
    return [
        row["envelope"]
        for row in await connection.fetch("SELECT envelope FROM outbox_events ORDER BY created_at,event_id")
    ]


async def real_recovery_fixture(connection):
    from tests.test_call_job_repository import recovery_tables, recovery_job
    from tests.test_call_repository import GLOBEX

    await recovery_tables(connection)
    rows = [
        await recovery_job(connection, resets=1),
        await recovery_job(connection, resets=3, call_status="queued"),
        await recovery_job(connection, resets=0, tenant=GLOBEX),
    ]
    return rows, recovery_worker(SavepointDatabase(connection))


@database_test
async def test_t16_tp14_outbox_error_rolls_back_entire_batch(connection):
    from unittest.mock import patch
    import pytest
    from services.call_dispatcher import reconciliation as module
    from tests.test_call_job_repository import job_state

    rows, worker = await real_recovery_fixture(connection)
    original, saves = module.save_event_to_outbox, 0

    async def fail_second(connection, event):
        nonlocal saves
        saves += 1
        if saves == 2:
            raise RuntimeError("outbox down")
        await original(connection, event)

    before = recovery_metrics()
    with patch.object(module, "save_event_to_outbox", fail_second):
        with pytest.raises(RuntimeError, match="outbox down"):
            await worker.recover_stuck_jobs()
    assert [await job_state(connection, row) for row in rows] == rows
    assert await recovery_outbox(connection) == []
    assert await connection.fetchval("SELECT status FROM calls WHERE id=$1", rows[1]["call_id"]) == "queued"
    assert recovery_metrics() == before


@database_test
async def test_t16_tp15_real_batch_preserves_tenant_event_identity(connection):
    from tests.test_call_job_repository import job_state

    rows, worker = await real_recovery_fixture(connection)
    assert await worker.recover_stuck_jobs() == 3
    states = [await job_state(connection, row) for row in rows]
    assert [(row["status"], row["recovery_resets"]) for row in states] == [
        ("pending", 2),
        ("failed", 3),
        ("pending", 1),
    ]
    events = await recovery_outbox(connection)
    assert len(events) == 4
    for row, resets, retry in zip(rows, (2, 3, 1), (True, False, True)):
        event = next(
            e
            for e in events
            if e["event_type"] == "call_job.failed" and e["payload"]["call_job_id"] == str(row["id"])
        )
        assert event["tenant_id"] == str(row["tenant_id"])
        assert (event["payload"]["resets"], event["payload"]["will_retry"]) == (resets, retry)
    call_event = next(e for e in events if e["event_type"] == "call.failed")
    assert call_event["call_id"] == str(rows[1]["call_id"])
    assert await connection.fetchval("SELECT status FROM calls WHERE id=$1", rows[1]["call_id"]) == "failed"


@database_test
async def test_t16_tp16_task_queue_stops_give_up_but_delivers_reset(connection):
    from shared.events.domain_event import DomainEvent
    from services.task_queue.commands import build_dial_task

    rows, worker = await real_recovery_fixture(connection)
    await worker.recover_stuck_jobs()
    events = {
        e["payload"]["call_job_id"]: DomainEvent.model_validate(e)
        for e in await recovery_outbox(connection)
        if e["event_type"] == "call_job.failed"
    }
    assert build_dial_task(events[str(rows[1]["id"])]) is None
    task = build_dial_task(events[str(rows[0]["id"])])
    assert task.payload["call_job_id"] == str(rows[0]["id"])
    assert task.tenant_id == str(rows[0]["tenant_id"])


@database_test
async def test_t16_tp17_call_failed_save_error_rolls_back_call_jobs_and_metrics(connection):
    from unittest.mock import patch
    import pytest
    from services.call_dispatcher import reconciliation as module
    from tests.test_call_job_repository import job_state

    rows, worker = await real_recovery_fixture(connection)
    original = module.save_event_to_outbox

    async def fail_after_call_changed(connection, event):
        if event.event_type == "call.failed":
            assert (
                await connection.fetchval("SELECT status FROM calls WHERE id=$1", rows[1]["call_id"])
                == "failed"
            )
            raise RuntimeError("call event down")
        await original(connection, event)

    before = recovery_metrics()
    with patch.object(module, "save_event_to_outbox", fail_after_call_changed):
        with pytest.raises(RuntimeError, match="call event down"):
            await worker.recover_stuck_jobs()
    assert [await job_state(connection, row) for row in rows] == rows
    assert await recovery_outbox(connection) == []
    assert await connection.fetchval("SELECT status FROM calls WHERE id=$1", rows[1]["call_id"]) == "queued"
    assert recovery_metrics() == before


def test_t16_tp18_ringing_fails_but_finalized_call_is_preserved():
    for status, expected, event_types in (
        ("ringing", "failed", ["call_job.failed", "call.failed"]),
        ("finalized", "finalized", ["call_job.failed"]),
    ):
        row = recovery_row(3, call=True)
        database = RecoveryDatabase([row])
        database.calls[row["call_id"]]["status"] = status
        assert asyncio.run(recovery_worker(database).recover_stuck_jobs()) == 1
        assert database.calls[row["call_id"]]["status"] == expected
        assert [event["event_type"] for event in database.events] == event_types


def test_t16_tp19_second_run_without_reclaim_has_no_effect():
    database = RecoveryDatabase([recovery_row(), recovery_row(3, call=True)])
    worker = recovery_worker(database)
    assert asyncio.run(worker.recover_stuck_jobs()) == 2
    before, events = recovery_metrics(), list(database.events)
    states = {key: dict(value) for key, value in database.jobs.items()}
    assert asyncio.run(worker.recover_stuck_jobs()) == 0
    assert database.jobs == states and database.events == events and recovery_metrics() == before


def test_t16_tp20_nonpositive_cap_gives_up_on_first_detection():
    for cap in (0, -1):
        row = recovery_row()
        database = RecoveryDatabase([row])
        assert asyncio.run(recovery_worker(database, cap=cap).recover_stuck_jobs()) == 1
        assert database.jobs[row["id"]]["status"] == "failed"
        assert database.jobs[row["id"]]["recovery_resets"] == 0
        assert database.events[0]["payload"]["will_retry"] is False


async def dialed_call_with_job(connection):
    """A silent call and its 'dialed' job, linked in both directions like start_dialing does it."""
    call = await insert_call(connection, status="in_progress", age=61, job=True)
    await connection.execute(
        "UPDATE call_jobs SET call_id=$2 WHERE id=$1 AND tenant_id=$3", call["call_job_id"], call["id"], ACME
    )
    return call


async def stored_job(connection, job_id):
    return await connection.fetchrow("SELECT * FROM call_jobs WHERE id=$1 AND tenant_id=$2", job_id, ACME)


@database_test
async def test_missed_webhook_timeout_finishes_the_dialed_job(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        for polling in [True, False]:
            call = await dialed_call_with_job(connection)
            worker = postgres_worker(connection, patch, answers={})
            worker.settings.provider_status_poll_enabled = polling
            worker.repository = DispatchRepository(worker.database)
            await worker.reconcile_calls()
            assert (await stored_call(connection, call))["status"] == "failed"
            job = await stored_job(connection, call["call_job_id"])
            assert (job["status"], job["last_error"]) == ("failed", "missed_webhook_timeout")
            events = await call_events(connection, call)
            assert [row["envelope"]["event_type"] for row in events] == ["call.failed"]


@database_test
async def test_timeout_of_an_older_call_leaves_the_jobs_newer_dial_alone(connection):
    import pytest

    with pytest.MonkeyPatch.context() as patch:
        old_call = await dialed_call_with_job(connection)
        new_call = await insert_call(connection, status="in_progress", age=0)
        await connection.execute(
            "UPDATE call_jobs SET call_id=$2 WHERE id=$1", old_call["call_job_id"], new_call["id"]
        )
        await postgres_worker(connection, patch, answers={}).reconcile_calls()
        assert (await stored_call(connection, old_call))["status"] == "failed"
        assert (await stored_job(connection, old_call["call_job_id"]))["status"] == "dialed"


@database_test
async def test_timeout_event_failure_leaves_call_and_job_unfinished(connection):
    import asyncpg
    import pytest
    from services.call_dispatcher import reconciliation as module

    async def broken_outbox(connection, event):
        raise asyncpg.PostgresError("outbox failed")

    with pytest.MonkeyPatch.context() as patch:
        call = await dialed_call_with_job(connection)
        patch.setattr(module, "save_event_to_outbox", broken_outbox)
        with pytest.raises(asyncpg.PostgresError):
            await postgres_worker(connection, patch, answers={}).reconcile_calls()
        assert (await stored_call(connection, call))["status"] == "in_progress"
        assert (await stored_job(connection, call["call_job_id"]))["status"] == "dialed"
