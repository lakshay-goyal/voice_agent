"""Prove repository facade tenant guards and atomic dial persistence; no Docker needed."""

import asyncio
import os
from datetime import datetime, timezone

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.call_dispatcher.repository import DispatchRepository


class RecordingConnection:
    """Return scripted database rows and retain the ordered SQL operations."""

    def __init__(self, *results):
        self.results = list(results)
        self.operations = []

    async def fetchrow(self, sql, *arguments):
        self.operations.append((sql, arguments))
        return self.results.pop(0)

    async def fetchval(self, sql, *arguments):
        return await self.fetchrow(sql, *arguments)

    async def execute(self, sql, *arguments):
        self.operations.append((sql, arguments))


def normalized_sql(operation):
    return " ".join(operation[0].split())


def test_claim_facade_preserves_atomic_due_and_tenant_guards():
    database = RecordingConnection({"id": "job", "tenant_id": "tenant"}, None)
    repository = DispatchRepository(database)

    async def scenario():
        assert await repository.claim_job("job", "tenant", 5) == {"id": "job", "tenant_id": "tenant"}
        assert await repository.claim_job("job", "another-tenant", 5) is None

    asyncio.run(scenario())
    assert database.operations[0][1] == ("job", "tenant", 5.0)
    assert database.operations[1][1] == ("job", "another-tenant", 5.0)
    sql = normalized_sql(database.operations[0])
    assert "tenant_id = $2 AND status = 'pending'" in sql
    assert "scheduled_at <= now() + make_interval(secs => $3)" in sql


def test_agent_config_fallback_stays_in_the_jobs_tenant():
    database = RecordingConnection(None, {"id": "default-config"})
    repository = DispatchRepository(database)

    result = asyncio.run(repository.find_agent_config("tenant", "foreign-config"))

    assert result == {"id": "default-config"}
    assert database.operations[0][1] == ("foreign-config", "tenant")
    assert "id = $1 AND tenant_id = $2" in normalized_sql(database.operations[0])
    assert database.operations[1][1] == ("tenant",)
    assert "WHERE tenant_id = $1" in normalized_sql(database.operations[1])


def test_repeated_settlement_does_not_change_the_call_or_attempt():
    connection = RecordingConnection(None)
    repository = DispatchRepository(database=None)

    updated = asyncio.run(
        repository.mark_dialed(connection, "tenant", "job", "call", "job:1", "provider-call")
    )

    assert updated is False
    assert len(connection.operations) == 1
    assert connection.operations[0][1] == ("job", "tenant", "job:1")
    assert "status = 'dialing' AND dial_idempotency_key = $3" in normalized_sql(connection.operations[0])


def test_successful_settlement_preserves_webhook_status_and_provider_id():
    connection = RecordingConnection("job")
    repository = DispatchRepository(database=None)

    updated = asyncio.run(
        repository.mark_dialed(connection, "tenant", "job", "call", "job:1", "provider-call")
    )

    assert updated is True
    assert len(connection.operations) == 3
    call_update, attempt_update = connection.operations[1:]
    assert call_update[1] == ("call", "tenant", "provider-call")
    assert "COALESCE(provider_call_id, $3)" in normalized_sql(call_update)
    assert "CASE WHEN status = 'queued' THEN 'ringing' ELSE status END" in normalized_sql(call_update)
    assert "WHERE id = $1 AND tenant_id = $2" in normalized_sql(call_update)
    assert attempt_update[1] == ("tenant", "job:1", "dialed", "provider-call", None)
    assert "dial_idempotency_key = $2 AND tenant_id = $1" in normalized_sql(attempt_update)


def test_retry_reuses_only_an_undialed_queued_call():
    connection = RecordingConnection("existing-call")
    repository = DispatchRepository(database=None)
    job = {"id": "job", "tenant_id": "tenant", "customer_id": "customer", "call_id": "existing-call"}

    call_id = asyncio.run(
        repository.start_dialing(connection, job, 2, "job:2", "+15550000000", "+15550000001", "config")
    )

    assert call_id == "existing-call"
    assert len(connection.operations) == 3
    assert "status = 'queued' AND provider_call_id IS NULL" in normalized_sql(connection.operations[0])
    assert connection.operations[1][1] == ("job", "tenant", 2, "job:2", "existing-call")
    assert connection.operations[2][1] == ("tenant", "job", "existing-call", 2, "job:2")


def test_retry_creates_a_new_call_when_the_previous_call_was_already_dialed():
    connection = RecordingConnection(None, "new-call")
    repository = DispatchRepository(database=None)
    job = {"id": "job", "tenant_id": "tenant", "customer_id": "customer", "call_id": "old-call"}

    call_id = asyncio.run(repository.start_dialing(connection, job, 2, "job:2", "+15550000000", None, None))

    assert call_id == "new-call"
    assert "INSERT INTO calls" in normalized_sql(connection.operations[1])
    assert connection.operations[1][1] == ("tenant", "job", "customer", None, "+15550000000", None)
    assert connection.operations[3][1] == ("tenant", "job", "new-call", 2, "job:2")


def test_retry_updates_the_job_and_attempt_without_failing_the_call():
    connection = RecordingConnection()
    repository = DispatchRepository(database=None)
    retry_at = datetime(2026, 11, 30, tzinfo=timezone.utc)

    asyncio.run(
        repository.reschedule_after_failure(connection, "tenant", "job", "job:1", "timeout", retry_at)
    )

    assert len(connection.operations) == 2
    assert connection.operations[0][1] == ("job", "tenant", retry_at, "timeout")
    assert "status = 'pending'" in normalized_sql(connection.operations[0])
    assert connection.operations[1][1] == ("tenant", "job:1", "failed", None, "timeout")


def test_t16_tp07_recovery_facade_returns_dicts_and_preserves_argument_order():
    from tests.test_call_job_repository import RecoveryRecordingConnection

    connection = RecoveryRecordingConnection()
    repository = DispatchRepository(None)

    async def scenario():
        assert await repository.reset_claimed_job(connection, "tenant", "job") == {"id": "job"}
        assert await repository.fail_undialed_call(connection, "tenant", "call") is True
        rows = await repository.lock_stuck_claimed_jobs(connection, 5, 100)
        assert rows == [{"id": "job"}] and type(rows[0]) is dict

    asyncio.run(scenario())
    assert [args for sql, args in connection.operations] == [("job", "tenant"), ("call", "tenant"), (5, 100)]
