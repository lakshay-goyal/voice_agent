"""Prove object-before-row retention, failures, isolation and bounds.

Unit rows need no Docker. Postgres rows use rollback-only transactions and
skip when the development database is unreachable or busy.
"""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.config import Settings, get_settings
from shared.database.connection import Database
from shared.storage.base import StorageProvider, StoredObject
from shared.storage.local_provider import LocalStorageProvider
from services.scheduler import repository
from services.scheduler.jobs import retention_cleanup as cleanup
from services.scheduler.jobs.base import JobContext
from services.scheduler.jobs.registry import build_job_registry
from services.scheduler.metrics import SCHEDULER_RETENTION_ROWS_DELETED

NOW = datetime.now(timezone.utc)
TENANT_A, TENANT_B = UUID(int=1013), UUID(int=2013)


def artifact(tenant_id=TENANT_A, age=40, key=None):
    artifact_id = uuid4()
    return {
        "id": artifact_id,
        "tenant_id": tenant_id,
        "storage_key": key or f"tenants/{tenant_id}/calls/{artifact_id}/transcript.json",
        "created_at": NOW - timedelta(days=age),
    }


class FakeArtifactDatabase:
    def __init__(self, rows):
        self.rows = list(rows)
        self.delete_zero = set()
        self.fail_row_delete = False
        self.storage = None

    async def fetch(self, query, tenant_id, retention_days, limit):
        rows = [
            row
            for row in self.rows
            if row["tenant_id"] == tenant_id and row["created_at"] < NOW - timedelta(days=retention_days)
        ]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]))[:limit]

    async def execute(self, query, tenant_id, artifact_id, storage_key):
        if self.storage is not None:
            assert not await self.storage.exists(storage_key), "object must be gone before row deletion"
        if self.fail_row_delete:
            raise ConnectionError("row delete failed")
        if artifact_id in self.delete_zero:
            return "DELETE 0"
        matching = [
            row
            for row in self.rows
            if (row["tenant_id"], row["id"], row["storage_key"]) == (tenant_id, artifact_id, storage_key)
        ]
        if not matching:
            return "DELETE 0"
        self.rows.remove(matching[0])
        return "DELETE 1"

    def transaction(self):
        raise AssertionError("object cleanup must not open a transaction")


class FakeStorage(StorageProvider):
    def __init__(self, rows=()):
        self.objects = {row["storage_key"]: b"artifact" for row in rows}
        self.fail_keys = set()
        self.hang_keys = set()
        self.cancel_keys = set()
        self.database = None

    async def put_object(self, key, data, content_type):
        self.objects[key] = data
        return StoredObject(key, len(data), content_type)

    async def get_object(self, key):
        return self.objects[key]

    async def exists(self, key):
        return key in self.objects

    async def delete_object(self, key):
        if self.database is not None:
            assert any(row["storage_key"] == key for row in self.database.rows)
        if key in self.cancel_keys:
            raise asyncio.CancelledError
        if key in self.fail_keys:
            raise OSError(f"denied for {key} SECRET-DETAIL")
        if key in self.hang_keys:
            await asyncio.sleep(60)
        self.objects.pop(key, None)


class FakeRetentionDatabase(FakeArtifactDatabase):
    def __init__(self, rows=(), tenants=None, ready=False):
        super().__init__(rows)
        self.ready = ready
        self.tenants = (
            tenants
            if tenants is not None
            else [
                {
                    "id": TENANT_A,
                    "audit_retention_days": 30,
                    "artifact_retention_days": 30,
                    "memory_retention_days": 365,
                }
            ]
        )
        self.bookkeeping = {
            (table, tenant_id): 1
            for table in ("audit_log", "inbox_events", "processed_events")
            for tenant_id in [*(tenant["id"] for tenant in self.tenants), None]
        }

    async def fetchval(self, query):
        return 2 if "information_schema" in query else ("call_artifacts" if self.ready else None)

    async def fetch(self, query, *args):
        if "FROM tenants" in query:
            return self.tenants
        return await super().fetch(query, *args)

    async def execute(self, query, *args):
        if "DELETE FROM call_artifacts" in query:
            return await super().execute(query, *args)
        if "UPDATE tool_invocations" in query:
            return "UPDATE 0"
        table = query.split("DELETE FROM ")[1].split()[0]
        return f"DELETE {self.bookkeeping.pop((table, args[0]), 0)}"


def run_cleanup(database, storage, **kwargs):
    return asyncio.run(cleanup.cleanup_expired_call_artifacts(database, storage, TENANT_A, 30, **kwargs))


def run_job(database, storage):
    return asyncio.run(cleanup.RetentionCleanupJob(storage).run(JobContext(database, Settings(), None)))


@pytest.mark.parametrize(
    "key,tenant_id,expected",
    [
        (f"tenants/{TENANT_A}/calls/c/x.json", TENANT_A, True),
        (f"tenants/{TENANT_A}/calls/c/x.json", TENANT_B, False),
        (f"tenants/{TENANT_A}x/calls/c/x.json", TENANT_A, False),
        (f"tenants/{TENANT_A}", TENANT_A, False),
    ],
)
def test_tp01_tenant_prefix_requires_complete_id(key, tenant_id, expected):
    assert cleanup.storage_key_belongs_to_tenant(key, tenant_id) is expected


def test_tp02_expired_files_and_rows_are_deleted(tmp_path):
    rows = [artifact() for _ in range(3)]
    database, storage = FakeArtifactDatabase(rows), LocalStorageProvider(str(tmp_path))

    async def scenario():
        for row in rows:
            await storage.put_object(row["storage_key"], b"artifact", "application/json")
        result = await cleanup.cleanup_expired_call_artifacts(database, storage, TENANT_A, 30)
        assert result == cleanup.ArtifactCleanupResult(3, 0, False)
        assert database.rows == []
        for row in rows:
            assert not await storage.exists(row["storage_key"])

    asyncio.run(scenario())


def test_tp03_missing_object_finishes_row():
    database = FakeArtifactDatabase([artifact()])
    result = run_cleanup(database, FakeStorage())
    assert result.rows_deleted == 1 and result.objects_failed == 0
    assert database.rows == []


def test_tp04_failed_object_keeps_row_and_retries():
    rows = [artifact(age=43 - index) for index in range(3)]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    storage.fail_keys.add(rows[1]["storage_key"])
    result = run_cleanup(database, storage)
    assert (result.rows_deleted, result.objects_failed, result.aborted) == (2, 1, False)
    assert database.rows == [rows[1]]
    assert set(storage.objects) == {rows[1]["storage_key"]}
    storage.fail_keys.clear()
    assert run_cleanup(database, storage).rows_deleted == 1
    assert not database.rows and not storage.objects


def test_tp05_hanging_object_times_out():
    rows = [artifact()]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    storage.hang_keys.update(storage.objects)
    started = time.monotonic()
    result = run_cleanup(database, storage, delete_timeout_seconds=0.05)
    assert time.monotonic() - started < 1
    assert result.objects_failed == 1 and database.rows == rows


def test_tp06_invalid_storage_key_keeps_row(tmp_path):
    rows = [artifact(key=f"tenants/{TENANT_A}/calls/../x")]
    database = FakeArtifactDatabase(rows)
    result = run_cleanup(database, LocalStorageProvider(str(tmp_path)))
    assert result.objects_failed == 1 and database.rows == rows


def test_tp07_foreign_object_is_untouched(tmp_path):
    row = artifact(key=f"tenants/{TENANT_B}/calls/c/recording.wav")
    storage = LocalStorageProvider(str(tmp_path))

    async def scenario():
        await storage.put_object(row["storage_key"], b"other tenant", "audio/wav")
        database = FakeArtifactDatabase([row])
        result = await cleanup.cleanup_expired_call_artifacts(database, storage, TENANT_A, 30)
        assert result.objects_failed == 1 and database.rows == [row]
        assert await storage.get_object(row["storage_key"]) == b"other tenant"

    asyncio.run(scenario())


def test_tp08_warnings_contain_ids_and_error_types_only(caplog):
    rows = [artifact(age=42), artifact(key=f"tenants/{TENANT_B}/calls/c/recording.wav")]
    storage = FakeStorage(rows)
    storage.fail_keys.add(rows[0]["storage_key"])
    with caplog.at_level(logging.WARNING):
        run_cleanup(FakeArtifactDatabase(rows), storage)
    records = [record for record in caplog.records if record.name == cleanup.__name__]
    assert len(records) == 2
    assert {record.error_type for record in records} == {"OSError", "key_outside_tenant"}
    assert {record.artifact_id for record in records} == {str(row["id"]) for row in rows}
    assert all(record.tenant_id == str(TENANT_A) for record in records)
    for record in records:
        text = str(record.__dict__) + record.getMessage()
        assert "SECRET-DETAIL" not in text
        assert all(row["storage_key"] not in text for row in rows)


def test_tp09_other_tenant_rows_and_objects_survive():
    rows = [artifact(), artifact(TENANT_B)]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    assert run_cleanup(database, storage).rows_deleted == 1
    assert database.rows == [rows[1]] and set(storage.objects) == {rows[1]["storage_key"]}


def test_tp10_bounded_oldest_batch_leaves_fresh_rows():
    rows = [artifact(age=age) for age in [40, 42, 43, 41, 1]]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    assert run_cleanup(database, storage, limit=2).rows_deleted == 2
    assert set(row["id"] for row in database.rows) == {rows[i]["id"] for i in [0, 3, 4]}
    assert run_cleanup(database, storage, limit=2).rows_deleted == 2
    assert database.rows == [rows[4]] and set(storage.objects) == {rows[4]["storage_key"]}


def test_tp11_lost_row_race_is_not_counted():
    row = artifact()
    database, storage = FakeArtifactDatabase([row]), FakeStorage([row])
    database.delete_zero.add(row["id"])
    result = run_cleanup(database, storage)
    assert result.rows_deleted == 0 and result.objects_failed == 0
    assert not storage.objects


def test_tp12_provider_is_lazy_cached_and_injectable(tmp_path):
    assert "retention_cleanup" in build_job_registry(Settings(storage_provider="not-a-provider"))
    job = cleanup.RetentionCleanupJob()
    settings = Settings(storage_provider="local", storage_local_root=str(tmp_path))
    storage = job.storage_provider(settings)
    assert isinstance(storage, LocalStorageProvider)
    assert job.storage_provider(settings) is storage
    injected = FakeStorage()
    assert cleanup.RetentionCleanupJob(injected).storage_provider(settings) is injected


class SavepointDatabase:
    def __init__(self, connection):
        self.connection = connection

    def transaction(self):
        return self.connection.transaction()

    async def fetch(self, *args):
        return await self.connection.fetch(*args)

    async def fetchrow(self, *args):
        return await self.connection.fetchrow(*args)

    async def fetchval(self, *args):
        return await self.connection.fetchval(*args)

    async def execute(self, *args):
        return await self.connection.execute(*args)


@asynccontextmanager
async def postgres_database():
    database = Database(get_settings().database_url)
    try:
        try:
            await database.connect()
        except (OSError, asyncpg.PostgresConnectionError, asyncio.TimeoutError) as error:
            pytest.skip(f"Postgres unavailable: {type(error).__name__}")
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await connection.execute("SET LOCAL lock_timeout = '3s'")
                yield SavepointDatabase(connection)
            except asyncpg.LockNotAvailableError:
                pytest.skip("dev database busy")
            finally:
                await transaction.rollback()
    finally:
        await database.close()


async def insert_tenant(database):
    tenant_id = uuid4()
    await database.execute(
        "INSERT INTO tenants (id, slug, name, audit_retention_days, artifact_retention_days) "
        "VALUES ($1, $2, 'retention test', 30, 30)",
        tenant_id,
        f"retention-{tenant_id}",
    )
    return tenant_id


async def insert_artifact(database, tenant_id, age=40):
    call_id, artifact_id = uuid4(), uuid4()
    key = f"tenants/{tenant_id}/calls/{call_id}/transcript.json"
    await database.execute(
        "INSERT INTO calls (id, tenant_id, direction) VALUES ($1, $2, 'inbound')", call_id, tenant_id
    )
    await database.execute(
        "INSERT INTO call_artifacts (id, tenant_id, call_id, kind, storage_key, content_type, created_at) "
        "VALUES ($1, $2, $3, 'transcript', $4, 'application/json', now() - make_interval(days => $5))",
        artifact_id,
        tenant_id,
        call_id,
        key,
        age,
    )
    return {"id": artifact_id, "tenant_id": tenant_id, "storage_key": key}


async def row_exists(database, row):
    return (
        await database.fetchval(
            "SELECT count(*) FROM call_artifacts WHERE tenant_id=$1 AND id=$2", row["tenant_id"], row["id"]
        )
        == 1
    )


def test_tp13_bad_provider_fails_before_any_deletion():
    async def scenario():
        async with postgres_database() as database:
            tenant_id = await insert_tenant(database)
            row = await insert_artifact(database, tenant_id)
            event_id = uuid4()
            await database.execute(
                "INSERT INTO audit_log (tenant_id,event_id,event_type,source_service,payload,occurred_at) "
                "VALUES ($1,$2,'test','test','{}',now()-interval '40 days')",
                tenant_id,
                event_id,
            )
            with pytest.raises(ValueError):
                await cleanup.RetentionCleanupJob().run(
                    JobContext(database, Settings(storage_provider="not-a-provider"), None)
                )
            assert await row_exists(database, row)
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM audit_log WHERE tenant_id=$1 AND event_id=$2", tenant_id, event_id
                )
                == 1
            )

    asyncio.run(scenario())


def test_tp14_repository_selects_only_tenant_expired_rows_in_order():
    async def scenario():
        async with postgres_database() as database:
            tenant_a, tenant_b = await insert_tenant(database), await insert_tenant(database)
            younger = await insert_artifact(database, tenant_a, 41)
            older = await insert_artifact(database, tenant_a, 42)
            await insert_artifact(database, tenant_a, 1)
            await insert_artifact(database, tenant_b, 42)
            rows = await repository.find_expired_call_artifacts(database, tenant_a, 30, 10)
            assert [dict(row) for row in rows] == [older, younger]

    asyncio.run(scenario())


def test_tp15_repository_limits_oldest_rows():
    async def scenario():
        async with postgres_database() as database:
            tenant_id = await insert_tenant(database)
            rows = [await insert_artifact(database, tenant_id, age) for age in [40, 41, 42]]
            selected = await repository.find_expired_call_artifacts(database, tenant_id, 30, 2)
            assert [dict(row) for row in selected] == [rows[2], rows[1]]

    asyncio.run(scenario())


def test_tp16_row_delete_is_scoped_and_counts_only_winner():
    async def scenario():
        async with postgres_database() as database:
            tenant_a, tenant_b = await insert_tenant(database), await insert_tenant(database)
            row = await insert_artifact(database, tenant_a)
            assert not await repository.delete_call_artifact_row(
                database, tenant_b, row["id"], row["storage_key"]
            )
            assert await row_exists(database, row)
            assert not await repository.delete_call_artifact_row(
                database, tenant_a, row["id"], f"tenants/{tenant_a}/other"
            )
            assert await row_exists(database, row)
            assert await repository.delete_call_artifact_row(
                database, tenant_a, row["id"], row["storage_key"]
            )
            assert not await row_exists(database, row)
            assert not await repository.delete_call_artifact_row(
                database, tenant_a, row["id"], row["storage_key"]
            )

    asyncio.run(scenario())


async def postgres_job_scenario(failed=False):
    async with postgres_database() as database:
        tenant_a, tenant_b = await insert_tenant(database), await insert_tenant(database)
        expired = [await insert_artifact(database, tenant, 40) for tenant in [tenant_a, tenant_b]]
        fresh = [await insert_artifact(database, tenant, 1) for tenant in [tenant_a, tenant_b]]
        storage = FakeStorage(expired + fresh)
        if failed:
            storage.fail_keys.add(expired[0]["storage_key"])
        result = await cleanup.RetentionCleanupJob(storage).run(JobContext(database, Settings(), None))
        assert result["call_artifacts_checked"] is True
        assert result["call_artifact_cleanup_aborted"] is False
        assert set(result["deleted"]) == {
            "audit_log",
            "inbox_events",
            "processed_events",
            "call_artifacts",
            "customer_emails",
            "customer_memories",
            "tool_results",
            "scheduled_job_runs",
        }
        assert result["tenants"] >= 2
        assert (
            result["call_artifact_objects_failed"] >= 1
            if failed
            else result["call_artifact_objects_failed"] == 0
        )
        if not failed:
            assert result["deleted"]["call_artifacts"] >= 2
        for index, row in enumerate(expired):
            kept = failed and index == 0
            assert await row_exists(database, row) is kept
            assert await storage.exists(row["storage_key"]) is kept
        for row in fresh:
            assert await row_exists(database, row)
            assert await storage.exists(row["storage_key"])


def test_tp17_job_deletes_only_expired_artifacts_for_both_tenants():
    asyncio.run(postgres_job_scenario())


def test_tp18_job_counts_failure_and_continues_other_tenant():
    asyncio.run(postgres_job_scenario(failed=True))


def test_tp19_absent_table_never_creates_provider():
    result = asyncio.run(
        cleanup.RetentionCleanupJob().run(
            JobContext(FakeRetentionDatabase(), Settings(storage_provider="not-a-provider"), None)
        )
    )
    assert result["call_artifacts_checked"] is False
    assert result["call_artifact_objects_failed"] == 0
    assert result["call_artifact_cleanup_aborted"] is False


def test_tp20_cutoff_bounds_hangs_and_success_resets_streak():
    rows = [artifact(age=60 - index) for index in range(20)]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    storage.hang_keys.update(storage.objects)
    started = time.monotonic()
    result = run_cleanup(database, storage, delete_timeout_seconds=0.05)
    assert time.monotonic() - started < 1
    assert result == cleanup.ArtifactCleanupResult(0, 5, True) and database.rows == rows
    storage.hang_keys.clear()
    storage.fail_keys = {rows[index]["storage_key"] for index in [0, 1, 3]}
    assert run_cleanup(database, storage) == cleanup.ArtifactCleanupResult(17, 3, False)


def test_tp21_cutoff_skips_other_tenant_artifacts_but_finishes_bookkeeping(caplog):
    rows = [artifact(age=50 - index) for index in range(6)] + [artifact(TENANT_B)]
    tenants = [
        {
            "id": tenant,
            "audit_retention_days": 30,
            "artifact_retention_days": 30,
            "memory_retention_days": 365,
        }
        for tenant in [TENANT_A, TENANT_B]
    ]
    database, storage = FakeRetentionDatabase(rows, tenants, ready=True), FakeStorage(rows)
    storage.fail_keys.update(row["storage_key"] for row in rows[:6])
    with caplog.at_level(logging.WARNING):
        result = run_job(database, storage)
    assert result["call_artifact_cleanup_aborted"] is True
    assert result["call_artifact_objects_failed"] == 5
    assert database.rows == rows and len(storage.objects) == 7
    assert database.bookkeeping == {("audit_log", None): 1}
    assert result["deleted"] == {
        "audit_log": 2,
        "inbox_events": 3,
        "processed_events": 3,
        "call_artifacts": 0,
        "customer_emails": 0,
        "customer_memories": 0,
        "tool_results": 0,
        "scheduled_job_runs": 0,
    }
    assert (
        sum(
            record.getMessage() == "retention stopped artifact cleanup: storage keeps failing"
            for record in caplog.records
        )
        == 1
    )


@pytest.mark.parametrize("storage_failures", [False, True])
def test_tp22_key_guards_neither_increment_nor_reset_streak(storage_failures):
    rows = [artifact(age=60 - index) for index in range(8)]
    for index in [2, 3, 4]:
        rows[index]["storage_key"] = f"tenants/{TENANT_B}/calls/{index}/x.json"
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    if storage_failures:
        storage.fail_keys.update(storage.objects)
    result = run_cleanup(database, storage)
    assert result.aborted is storage_failures
    assert result.objects_failed == (8 if storage_failures else 3)
    assert result.rows_deleted == (0 if storage_failures else 5)


def test_tp23_row_delete_failure_retries_missing_object():
    rows = [artifact()]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    database.fail_row_delete = True
    with pytest.raises(ConnectionError):
        run_cleanup(database, storage)
    assert database.rows == rows and not storage.objects
    database.fail_row_delete = False
    assert run_cleanup(database, storage) == cleanup.ArtifactCleanupResult(1, 0, False)
    assert database.rows == []


def test_tp24_object_precedes_row_without_transaction():
    rows = [artifact()]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    database.storage, storage.database = storage, database
    assert run_cleanup(database, storage) == cleanup.ArtifactCleanupResult(1, 0, False)


def test_tp25_cancellation_preserves_rows_and_later_objects(caplog):
    rows = [artifact(age=42), artifact(age=41)]
    database, storage = FakeArtifactDatabase(rows), FakeStorage(rows)
    storage.cancel_keys.add(rows[0]["storage_key"])
    with caplog.at_level(logging.WARNING), pytest.raises(asyncio.CancelledError):
        run_cleanup(database, storage)
    assert database.rows == rows and len(storage.objects) == 2
    assert not [record for record in caplog.records if record.name == cleanup.__name__]


def test_tp26_repository_ties_cutoff_zero_retention_and_empty_selection():
    async def scenario():
        async with postgres_database() as database:
            tenant_id = await insert_tenant(database)
            tied = [await insert_artifact(database, tenant_id, 40) for _ in range(3)]
            cutoff = await insert_artifact(database, tenant_id, 30)
            future = await insert_artifact(database, tenant_id, -1)
            rows = await repository.find_expired_call_artifacts(database, tenant_id, 30, 10)
            assert [row["id"] for row in rows] == sorted(row["id"] for row in tied)
            result = await cleanup.cleanup_expired_call_artifacts(database, FakeStorage(), tenant_id, 30)
            assert result == cleanup.ArtifactCleanupResult(3, 0, False)
            assert await row_exists(database, cutoff) and await row_exists(database, future)
            assert await cleanup.cleanup_expired_call_artifacts(
                database, FakeStorage(), tenant_id, 30
            ) == cleanup.ArtifactCleanupResult(0, 0, False)
            rows = await repository.find_expired_call_artifacts(database, tenant_id, 0, 10)
            assert [row["id"] for row in rows] == [cutoff["id"]]

    asyncio.run(scenario())


def test_tp27_actual_delete_metric_matches_result():
    rows = [artifact(), artifact()]
    database, storage = FakeRetentionDatabase(rows, ready=True), FakeStorage(rows)
    database.delete_zero.add(rows[0]["id"])
    metric = SCHEDULER_RETENTION_ROWS_DELETED.labels(table="call_artifacts")
    before = metric._value.get()
    result = run_job(database, storage)
    assert result["deleted"]["call_artifacts"] == 1
    assert metric._value.get() - before == 1


async def insert_customer(database, tenant_id):
    return await database.fetchval(
        "INSERT INTO customers (tenant_id, full_name, phone_number) VALUES ($1, 'R', $2) RETURNING id",
        tenant_id,
        "+1" + str(uuid4().int)[:10],
    )


async def insert_email(database, tenant_id, age, received_age=0):
    return await database.fetchval(
        """INSERT INTO customer_emails (tenant_id, provider_event_id, from_email, received_at, created_at)
           VALUES ($1, $2, 'a@example.com', now() - make_interval(days => $3), now() - make_interval(days => $4))
           RETURNING id""",
        tenant_id,
        str(uuid4()),
        received_age,
        age,
    )


async def insert_memory(database, tenant_id, customer_id, age):
    return await database.fetchval(
        """INSERT INTO customer_memories (tenant_id, customer_id, kind, content, source_key, occurred_at)
           VALUES ($1, $2, 'note', 'x', $3, now() - make_interval(days => $4)) RETURNING id""",
        tenant_id,
        customer_id,
        f"note:{uuid4()}",
        age,
    )


async def remaining_ids(database, table, tenant_id):
    rows = await database.fetch(f"SELECT id FROM {table} WHERE tenant_id = $1", tenant_id)
    return {row["id"] for row in rows}


def test_emails_and_memories_follow_each_tenants_own_retention():
    async def scenario():
        async with postgres_database() as database:
            short, long = await insert_tenant(database), await insert_tenant(database)
            await database.execute("UPDATE tenants SET memory_retention_days = 60 WHERE id = $1", short)
            await database.execute(
                "UPDATE tenants SET memory_retention_days = 300, artifact_retention_days = 90 WHERE id = $1",
                long,
            )
            await insert_email(database, short, age=40)
            fresh_email = await insert_email(database, short, age=5, received_age=400)
            other_email = await insert_email(database, long, age=40)
            short_customer = await insert_customer(database, short)
            await insert_memory(database, short, short_customer, 100)
            fresh_memory = await insert_memory(database, short, short_customer, 40)
            other_memory = await insert_memory(database, long, await insert_customer(database, long), 100)
            metrics = {
                table: SCHEDULER_RETENTION_ROWS_DELETED.labels(table=table)
                for table in ("customer_emails", "customer_memories")
            }
            before = {table: metric._value.get() for table, metric in metrics.items()}

            job = cleanup.RetentionCleanupJob(FakeStorage())
            result = await job.run(JobContext(database, Settings(), None))

            assert await remaining_ids(database, "customer_emails", short) == {fresh_email}
            assert await remaining_ids(database, "customer_emails", long) == {other_email}
            assert await remaining_ids(database, "customer_memories", short) == {fresh_memory}
            assert await remaining_ids(database, "customer_memories", long) == {other_memory}
            for table, metric in metrics.items():
                assert result["deleted"][table] >= 1
                assert metric._value.get() - before[table] == result["deleted"][table]

    asyncio.run(scenario())


def test_old_job_runs_are_pruned_but_the_rows_other_code_reads_survive():
    async def scenario():
        async with postgres_database() as database:
            job_name = f"test-job-{uuid4()}"

            async def insert_run(name, age, status="succeeded", details=None):
                return await database.fetchval(
                    """INSERT INTO scheduled_job_runs (job_name, status, details, started_at)
                       VALUES ($1, $2, $3, now() - make_interval(days => $4)) RETURNING id""",
                    name,
                    status,
                    details or {},
                    age,
                )

            await database.execute("DELETE FROM scheduled_job_runs")  # rolled back with the test
            pruned = [
                await insert_run(job_name, 50),
                await insert_run(job_name, 35, "failed"),
                await insert_run("dead_letter_alerts", 90, details={"alerted_up_to_dead_letter_id": 3}),
                await insert_run("dead_letter_alerts", 60),
                # A failed run is never read back as "last alert", so it must not shadow the real one.
                await insert_run("dead_letter_alerts", 55, "failed", {"alerted_up_to_dead_letter_id": 9}),
            ]
            newest_success = await insert_run(job_name, 40)
            last_alert = await insert_run(
                "dead_letter_alerts", 70, details={"alerted_up_to_dead_letter_id": 7}
            )
            recent = [
                await insert_run("dead_letter_alerts", 1),
                await insert_run("dead_letter_alerts", 29, "failed"),
            ]

            job = cleanup.RetentionCleanupJob(FakeStorage())
            result = await job.run(JobContext(database, Settings(), None))

            rows = await database.fetch("SELECT id FROM scheduled_job_runs")
            assert {row["id"] for row in rows} == {newest_success, last_alert, *recent}
            assert result["deleted"]["scheduled_job_runs"] == len(pruned)
            assert await repository.fetch_last_alerted_dead_letter_id(database, "dead_letter_alerts") == 7

    asyncio.run(scenario())


def test_customer_text_in_tool_results_is_cleared_after_a_day():
    async def add_result(database, tenant_id, tool_name, hours):
        return await database.fetchval(
            """INSERT INTO tool_invocations
                   (tenant_id, provider_tool_call_id, tool_name, status, result, finished_at)
               VALUES ($1, $2, $3, 'succeeded', '{"text": "KEEP"}', now() - make_interval(hours => $4))
               RETURNING id""",
            tenant_id,
            str(uuid4()),
            tool_name,
            hours,
        )

    async def scenario():
        async with postgres_database() as database:
            tenant = await insert_tenant(database)
            expired = await add_result(database, tenant, "get_email_context", 25)
            fresh = await add_result(database, tenant, "get_email_context", 23)
            harmless = await add_result(database, tenant, "get_order_history", 25)
            job = cleanup.RetentionCleanupJob(FakeStorage())
            await job.run(JobContext(database, Settings(), None))
            second_run = await job.run(JobContext(database, Settings(), None))

            rows = await database.fetch(
                "SELECT id, result::text AS result FROM tool_invocations WHERE tenant_id = $1", tenant
            )
            kept = {row["id"] for row in rows if "KEEP" in row["result"]}
            assert {row["id"] for row in rows} == {expired, fresh, harmless}
            assert kept == {fresh, harmless}
            assert second_run["deleted"]["tool_results"] == 0

    asyncio.run(scenario())
