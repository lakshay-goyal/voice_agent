"""Prove which calls use a concurrency slot, with the real dispatcher and SQL; Postgres needed."""

import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.config import Settings
from services.call_dispatcher.dispatcher import CallDispatcher
from services.call_dispatcher.eligibility_repository import count_live_outbound_calls
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents
from services.call_dispatcher.reconciliation import DispatchReconciler
from services.call_dispatcher.repository import DispatchRepository
from services.call_dispatcher.voice_providers.base import ProviderCall
from tests.test_call_repository import GLOBEX, SavepointDatabase, database_test


class SingleConnectionDatabase(SavepointDatabase):
    """Run pool-style queries on the test's connection, so everything is rolled back at the end."""

    async def fetchrow(self, query, *arguments):
        return await self.connection.fetchrow(query, *arguments)

    async def fetch(self, query, *arguments):
        return await self.connection.fetch(query, *arguments)


class FakeVoiceProvider:
    """Accept dials, or fail them with a known or an uncertain outcome."""

    name = "fake-concurrency"

    def __init__(self):
        self.dial_error = None
        self.lookup_error = None
        self.known_call = None

    async def start_outbound_call(self, request):
        if self.dial_error:
            raise self.dial_error
        return str(uuid4())

    async def find_call_by_idempotency_key(self, key):
        if self.lookup_error:
            raise self.lookup_error
        return self.known_call


class DialingTenant:
    """One new tenant with one concurrency slot, and the real dispatcher that dials for it."""

    def __init__(self, connection):
        self.connection = connection
        self.provider = FakeVoiceProvider()
        settings = Settings(_env_file=None, telemetry_enabled=False, max_call_attempts=3)
        database = SingleConnectionDatabase(connection)
        repository = DispatchRepository(database)
        events = DispatchEvents(settings)
        recorder = DialFailureRecorder(settings, repository, events)
        self.dispatcher = CallDispatcher(settings, database, repository, self.provider, events, recorder)
        self.reconciler = DispatchReconciler(settings, database, repository, self.provider, events, recorder)

    async def create(self):
        self.tenant_id = await self.connection.fetchval(
            "INSERT INTO tenants (slug, name, max_concurrent_calls) VALUES ($1, 'One slot', 1) RETURNING id",
            f"one-slot-{uuid4()}",
        )
        self.customer_id = await self.connection.fetchval(
            """INSERT INTO customers (tenant_id, full_name, phone_number, consent_status)
               VALUES ($1, 'Customer', $2, 'granted') RETURNING id""",
            self.tenant_id,
            "+" + str(uuid4().int)[:14],
        )
        await self.connection.execute(
            "INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message) VALUES ($1,'A','Help','Hi')",
            self.tenant_id,
        )
        return self

    async def add_job(self, status="pending"):
        return await self.connection.fetchval(
            """INSERT INTO call_jobs (tenant_id, customer_id, reason, status)
               VALUES ($1, $2, 'Test call', $3) RETURNING id""",
            self.tenant_id,
            self.customer_id,
            status,
        )

    async def dial(self, job_id):
        # The task queue delivers a retry when it is due; the test does not wait for that.
        await self.connection.execute("UPDATE call_jobs SET scheduled_at = now() WHERE id = $1", job_id)
        outcome = await self.dispatcher.dial_call_job(str(job_id), str(self.tenant_id), None)
        return outcome.outcome

    async def live_calls(self):
        return await count_live_outbound_calls(self.tenant_id, self.connection)


@database_test
async def test_failed_dials_do_not_block_the_tenant_for_ever(connection):
    tenant = await DialingTenant(connection).create()
    first_job, second_job = await tenant.add_job(), await tenant.add_job()

    tenant.provider.dial_error = ConnectionError("503 from the provider")
    assert await tenant.dial(first_job) == "retry_scheduled"
    assert await tenant.live_calls() == 0

    # Neither the other job nor the retry of the failed one is refused: the one slot is free.
    assert await tenant.dial(second_job) == "retry_scheduled"
    tenant.provider.dial_error = None
    assert await tenant.dial(first_job) == "dialed"

    # Now a real call uses the slot, so the limit still works.
    assert await tenant.live_calls() == 1
    assert await tenant.dial(second_job) == "deferred"


@database_test
async def test_uncertain_dial_keeps_its_slot_until_it_is_reconciled(connection):
    tenant = await DialingTenant(connection).create()
    uncertain_job, waiting_job = await tenant.add_job(), await tenant.add_job()
    tenant.provider.dial_error = TimeoutError("answer lost")
    tenant.provider.lookup_error = ConnectionError("lookup unavailable")
    assert await tenant.dial(uncertain_job) == "uncertain"

    # The customer may be on the phone: the row is 'queued' without a provider id, but it counts.
    assert await tenant.live_calls() == 1
    assert await tenant.dial(waiting_job) == "deferred"

    stale_job = dict(await connection.fetchrow("SELECT * FROM call_jobs WHERE id = $1", uncertain_job))
    tenant.provider.lookup_error = None
    tenant.provider.known_call = ProviderCall(str(uuid4()), "ringing", {})
    assert await tenant.reconciler.reconcile_one_dial(stale_job) is True
    assert await tenant.live_calls() == 1  # the provider has the call


@database_test
async def test_uncertain_dial_frees_its_slot_when_the_provider_never_placed_it(connection):
    tenant = await DialingTenant(connection).create()
    job_id = await tenant.add_job()
    tenant.provider.dial_error = TimeoutError("answer lost")
    tenant.provider.lookup_error = ConnectionError("lookup unavailable")
    await tenant.dial(job_id)
    stale_job = dict(await connection.fetchrow("SELECT * FROM call_jobs WHERE id = $1", job_id))

    tenant.provider.lookup_error = None
    assert await tenant.reconciler.reconcile_one_dial(stale_job) is True
    assert await tenant.live_calls() == 0


@database_test
async def test_only_calls_that_may_be_on_the_phone_use_a_slot(connection):
    tenant = await DialingTenant(connection).create()
    cases = [
        # call status, job status (None = no job), provider knows the call, uses a slot?
        ("queued", "dialing", False, 1),
        ("queued", "pending", False, 0),
        ("queued", "claimed", False, 0),
        ("queued", "blocked", False, 0),
        ("queued", "pending", True, 1),  # a webhook proved that the "failed" dial is a real call
        ("queued", None, False, 1),
        ("ringing", "pending", False, 1),
        ("in_progress", "dialed", True, 1),
        ("ended", "dialed", True, 0),
        ("failed", "failed", False, 0),
    ]
    for call_status, job_status, provider_knows_call, expected in cases:
        before = await tenant.live_calls()
        job_id = await tenant.add_job(job_status) if job_status else None
        await connection.execute(
            """INSERT INTO calls (tenant_id, direction, status, call_job_id, provider_call_id)
               VALUES ($1, 'outbound', $2, $3, $4)""",
            tenant.tenant_id,
            call_status,
            job_id,
            str(uuid4()) if provider_knows_call else None,
        )
        used = await tenant.live_calls() - before
        assert used == expected, (call_status, job_status, provider_knows_call)


@database_test
async def test_calls_of_one_tenant_never_use_a_slot_of_another(connection):
    tenant = await DialingTenant(connection).create()
    before = await count_live_outbound_calls(GLOBEX, connection)
    assert await tenant.dial(await tenant.add_job()) == "dialed"
    assert await tenant.live_calls() == 1
    assert await count_live_outbound_calls(GLOBEX, connection) == before
