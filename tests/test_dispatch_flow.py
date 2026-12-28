"""Exercise dispatch transactions, refusal events and uncertain dials offline; no Docker needed."""

import asyncio
import os
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.config import Settings
from services.call_dispatcher.dispatcher import CallDispatcher
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents
from services.call_dispatcher.voice_providers.base import ProviderCall


class FakeDatabase:
    """Enforce transaction use and roll back recorded business state and events."""

    def __init__(self):
        self.in_transaction = False
        self.state = {"status": "pending", "events": [], "quota_alert_saved": False}
        self.fail_outbox = False
        self.permitted_tools = []
        self.permissions_error = None

    async def fetch(self, sql, *arguments):
        """The reads just before the dial; they must not hold the claim transaction open."""
        assert not self.in_transaction
        assert arguments[0] == "tenant"
        if "tenant_tool_permissions" not in sql:
            return []  # no policies and no caller memory
        if self.permissions_error:
            raise self.permissions_error
        return [{"tool_name": tool_name} for tool_name in self.permitted_tools]

    @asynccontextmanager
    async def transaction(self):
        before = deepcopy(self.state)
        self.in_transaction = True
        try:
            yield self
        except Exception:
            self.state = before
            raise
        finally:
            self.in_transaction = False

    async def execute(self, sql, *arguments):
        assert self.in_transaction
        assert "INSERT INTO outbox_events" in sql
        if self.fail_outbox:
            raise RuntimeError("outbox unavailable")
        self.state["events"].append(arguments[3])


class FakeRepository:
    """Model the job guard and supply tenant facts without a live database."""

    def __init__(self, database):
        self.database = database
        self.job = {
            "id": "job",
            "tenant_id": "tenant",
            "customer_id": "customer",
            "agent_config_id": "config",
            "attempts": 0,
            "call_id": None,
            "reason": "Discuss order ORD-123",
        }
        self.tenant = {
            "id": "tenant",
            "status": "active",
            "timezone": "UTC",
            "calling_hours_start": 0,
            "calling_hours_end": 24,
            "daily_call_quota": 100,
            "max_concurrent_calls": 5,
        }
        self.customer = {
            "id": "customer",
            "full_name": "Customer",
            "phone_number": "+15550000000",
            "do_not_call": False,
            "consent_status": "granted",
            "timezone": "UTC",
        }
        self.agent_config = {
            "id": "config",
            "name": "Support",
            "system_prompt": "Help the customer.",
            "first_message": "Hello",
            "enabled_tools": [],
        }
        self.dials_today = 0
        self.dial_plan = None

    def require_transaction(self, connection):
        assert connection is self.database
        assert self.database.in_transaction

    async def claim_job(self, job_id, tenant_id, slack_seconds):
        if (job_id, tenant_id, self.database.state["status"]) != ("job", "tenant", "pending"):
            return None
        self.database.state["status"] = "claimed"
        return dict(self.job)

    async def find_agent_config(self, tenant_id, agent_config_id):
        assert tenant_id == "tenant"
        return self.agent_config

    async def lock_tenant(self, connection, tenant_id):
        self.require_transaction(connection)
        assert tenant_id == "tenant"
        return self.tenant

    async def find_customer(self, connection, tenant_id, customer_id):
        self.require_transaction(connection)
        assert (tenant_id, customer_id) == ("tenant", "customer")
        return self.customer

    async def count_dials_between(self, connection, tenant_id, start, end):
        self.require_transaction(connection)
        return self.dials_today

    async def count_live_outbound_calls(self, connection, tenant_id):
        self.require_transaction(connection)
        return 0

    async def find_outbound_phone_number(self, connection, tenant_id):
        self.require_transaction(connection)
        return {"phone_number": "+15550000001", "provider_phone_number_id": "tenant-line"}

    async def start_dialing(self, connection, job, attempt, key, **fields):
        self.require_transaction(connection)
        self.dial_plan = (attempt, key, fields)
        self.database.state.update(status="dialing", attempt=attempt, key=key)
        return "call"

    async def mark_dialed(self, connection, tenant_id, job_id, call_id, key, provider_call_id):
        self.require_transaction(connection)
        if self.database.state["status"] != "dialing" or key != self.database.state["key"]:
            return False
        self.database.state.update(status="dialed", provider_call_id=provider_call_id)
        return True

    async def block_job(self, connection, tenant_id, job_id, reason):
        self.require_transaction(connection)
        self.database.state["status"] = "blocked"

    async def defer_job(self, connection, tenant_id, job_id, reason, next_attempt_at):
        self.require_transaction(connection)
        self.database.state.update(status="pending", scheduled_at=next_attempt_at)

    async def remember_quota_alert(self, connection, tenant_id, quota_day):
        self.require_transaction(connection)
        if self.database.state["quota_alert_saved"]:
            return False
        self.database.state["quota_alert_saved"] = True
        return True

    async def reschedule_after_failure(self, connection, tenant_id, job_id, key, error, next_attempt_at):
        self.require_transaction(connection)
        self.database.state.update(status="pending", scheduled_at=next_attempt_at)

    async def mark_job_failed(self, connection, tenant_id, job_id, call_id, key, error):
        self.require_transaction(connection)
        self.database.state["status"] = "failed"


class FakeVoiceProvider:
    """Reject network work inside transactions and simulate a lost dial response."""

    name = "fake-dispatch"

    def __init__(self, database):
        self.database = database
        self.requests = []
        self.lookups = []
        self.dial_error = None
        self.lookup_error = None
        self.existing_call = None

    async def start_outbound_call(self, request):
        assert not self.database.in_transaction
        assert self.database.state["status"] == "dialing"
        self.requests.append(request)
        if self.dial_error:
            raise self.dial_error
        return "provider-call"

    async def find_call_by_idempotency_key(self, key):
        assert not self.database.in_transaction
        self.lookups.append(key)
        if self.lookup_error:
            raise self.lookup_error
        return self.existing_call


def make_dispatcher():
    database = FakeDatabase()
    repository = FakeRepository(database)
    provider = FakeVoiceProvider(database)
    settings = Settings(telemetry_enabled=False, max_call_attempts=3)
    events = DispatchEvents(settings)
    failure_recorder = DialFailureRecorder(settings, repository, events)
    return CallDispatcher(settings, database, repository, provider, events, failure_recorder)


def event_types(dispatcher):
    return [event["event_type"] for event in dispatcher.database.state["events"]]


def dispatch(dispatcher, tenant_id="tenant"):
    return asyncio.run(dispatcher.dial_call_job("job", tenant_id, None))


def test_success_commits_before_dial_and_duplicate_delivery_never_dials_again():
    dispatcher = make_dispatcher()

    assert dispatch(dispatcher).outcome == "dialed"
    assert dispatch(dispatcher).outcome == "not_claimable"

    (request,) = dispatcher.voice_provider.requests
    assert request.call_id == "call"
    assert request.dial_idempotency_key == "job:1"
    assert request.phone_number_id == "tenant-line"
    assert request.metadata()["order_id"] == "ORD-123"
    assert event_types(dispatcher) == ["call_job.dialed"]
    (event,) = dispatcher.database.state["events"]
    assert (event["tenant_id"], event["call_id"], event["correlation_id"]) == ("tenant", "call", "call")


def test_outbound_assistant_offers_only_tools_the_tenant_may_use():
    dispatcher = make_dispatcher()
    dispatcher.repository.agent_config["enabled_tools"] = ["lookup_order", "send_email", "search_policies"]
    dispatcher.database.permitted_tools = ["search_policies", "lookup_order", "get_order_history"]

    assert dispatch(dispatcher).outcome == "dialed"
    (request,) = dispatcher.voice_provider.requests
    offered = [tool["function"]["name"] for tool in request.assistant["model"]["tools"]]
    assert offered == ["lookup_order", "search_policies"]


def test_unreadable_tool_permissions_retry_the_dial_instead_of_guessing():
    dispatcher = make_dispatcher()
    dispatcher.database.permissions_error = ConnectionError("database restarted")

    assert dispatch(dispatcher).outcome == "retry_scheduled"
    assert dispatcher.voice_provider.requests == []
    assert event_types(dispatcher) == ["call_job.failed"]


def test_wrong_tenant_never_reaches_eligibility_or_the_provider():
    dispatcher = make_dispatcher()

    assert dispatch(dispatcher, tenant_id="foreign-tenant").outcome == "not_claimable"
    assert dispatcher.database.state["status"] == "pending"
    assert dispatcher.voice_provider.requests == []
    assert event_types(dispatcher) == []


def test_missing_customer_is_terminal_without_dialing():
    dispatcher = make_dispatcher()
    dispatcher.repository.customer = None

    assert dispatch(dispatcher).outcome == "failed"
    assert dispatcher.voice_provider.requests == []
    assert event_types(dispatcher) == ["call_job.failed"]
    assert dispatcher.database.state["events"][0]["payload"]["will_retry"] is False


def test_do_not_call_blocks_job_and_saves_event_without_an_attempt():
    dispatcher = make_dispatcher()
    dispatcher.repository.customer["do_not_call"] = True

    assert dispatch(dispatcher).outcome == "blocked"
    assert dispatcher.database.state["status"] == "blocked"
    assert dispatcher.repository.dial_plan is None
    assert dispatcher.voice_provider.requests == []
    assert event_types(dispatcher) == ["call_job.blocked"]


def test_repeated_quota_deferral_saves_one_daily_alert_and_no_dial_attempt():
    dispatcher = make_dispatcher()
    dispatcher.repository.dials_today = dispatcher.repository.tenant["daily_call_quota"]

    assert dispatch(dispatcher).outcome == "deferred"
    assert dispatch(dispatcher).outcome == "deferred"
    assert dispatcher.repository.dial_plan is None
    assert dispatcher.voice_provider.requests == []
    assert event_types(dispatcher) == ["call_job.deferred", "alert.raised", "call_job.deferred"]


def test_timeout_with_an_existing_provider_call_settles_the_original_attempt():
    dispatcher = make_dispatcher()
    dispatcher.voice_provider.dial_error = TimeoutError("dial response lost")
    dispatcher.voice_provider.existing_call = ProviderCall("already-dialed", "ringing", {})

    assert dispatch(dispatcher).outcome == "dialed"
    assert dispatcher.database.state["provider_call_id"] == "already-dialed"
    assert dispatcher.voice_provider.lookups == ["job:1"]
    assert len(dispatcher.voice_provider.requests) == 1
    assert event_types(dispatcher) == ["call_job.dialed"]


def test_failed_provider_lookup_leaves_dialing_for_reconciliation():
    dispatcher = make_dispatcher()
    dispatcher.voice_provider.dial_error = TimeoutError("dial response lost")
    dispatcher.voice_provider.lookup_error = ConnectionError("lookup unavailable")

    assert dispatch(dispatcher).outcome == "uncertain"
    assert dispatch(dispatcher).outcome == "not_claimable"
    assert dispatcher.database.state["status"] == "dialing"
    assert len(dispatcher.voice_provider.requests) == 1
    assert event_types(dispatcher) == []


@pytest.mark.parametrize(
    "previous_attempts, outcome, expected_events",
    [
        (0, "retry_scheduled", ["call_job.failed"]),
        (2, "failed", ["call_job.failed", "call.failed"]),
    ],
)
def test_confirmed_failure_retries_until_the_last_attempt(previous_attempts, outcome, expected_events):
    dispatcher = make_dispatcher()
    dispatcher.repository.job["attempts"] = previous_attempts
    dispatcher.voice_provider.dial_error = ConnectionError("dial rejected")

    assert dispatch(dispatcher).outcome == outcome
    assert event_types(dispatcher) == expected_events
    event = dispatcher.database.state["events"][0]
    assert event["payload"]["attempt"] == previous_attempts + 1
    assert event["payload"]["will_retry"] is (outcome == "retry_scheduled")


def test_missing_configuration_does_not_contact_the_voice_provider():
    dispatcher = make_dispatcher()
    dispatcher.repository.agent_config = None

    assert dispatch(dispatcher).outcome == "retry_scheduled"
    assert dispatcher.voice_provider.requests == []
    assert dispatcher.voice_provider.lookups == []
    assert event_types(dispatcher) == ["call_job.failed"]


def test_refusal_rolls_back_when_its_event_cannot_be_saved():
    dispatcher = make_dispatcher()
    dispatcher.repository.customer["do_not_call"] = True
    dispatcher.database.fail_outbox = True

    with pytest.raises(RuntimeError, match="outbox unavailable"):
        dispatch(dispatcher)

    assert dispatcher.database.state["status"] == "claimed"
    assert event_types(dispatcher) == []
    assert dispatcher.voice_provider.requests == []
