"""Prove trusted CRM reads and gateway outcomes; Postgres rows roll back, skipping if unavailable."""

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from services.api_service.tools.base_tool import ToolContext
from services.api_service.tools.gateway import TOOL_TIMEOUT_SECONDS, ToolCallRequest, ToolGateway
from services.api_service.tools.registry import ToolRegistry
from services.commerce_mock.routes import router
from services.commerce_mock.store_data import StoreData
from shared.config import Settings, get_settings
from shared.crm.base import CrmContact, CrmProvider, CrmUnavailableError
from shared.crm.in_memory_provider import InMemoryCrmProvider
from shared.crm.mock_http_provider import MockHttpCrmProvider
from shared.database.connection import Database

ACME = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX = UUID("00000000-0000-0000-0000-000000000002")
CUSTOMER = UUID("11111111-1111-1111-1111-111111111111")
PHONE = "+15550000001"
ABSENT = {"found": False, "contact": None}
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def crm_tool():
    # Missing production module must fail each TP row, rather than collection.
    from services.api_service.tools import lookup_crm_contact

    return lookup_crm_contact


def contact(**changes):
    return replace(
        CrmContact("CUST-1", "Alice Johnson", "alice@example.com", ("loyalty:gold",), "resolved"), **changes
    )


def memory():
    provider = InMemoryCrmProvider()
    provider.add_contact("acme-store", PHONE, contact())
    return provider


class FakeDatabase:
    def __init__(self):
        self.phones = {(ACME, CUSTOMER): PHONE, (GLOBEX, CUSTOMER): PHONE}
        self.stores = {ACME: "acme-store", GLOBEX: "globex-store"}

    async def fetchval(self, query, *args):
        if "FROM customers" in query:
            customer_id, tenant_id = args
            return self.phones.get((tenant_id, customer_id))
        if "FROM tenant_integrations" in query:
            return self.stores.get(args[0])
        raise AssertionError(query)


def context(**changes):
    return replace(
        ToolContext(FakeDatabase(), Settings(crm_provider="memory"), ACME, uuid4(), CUSTOMER, None, "test"),
        **changes,
    )


class FakeOutageCrmProvider(CrmProvider):
    async def find_contact(self, tenant_id, store_id, phone):
        raise CrmUnavailableError("CRM unavailable for " + PHONE + " alice@example.com Alice Johnson")

    async def record_call_outcome(self, tenant_id, store_id, record):
        raise AssertionError("Read tool must not write CRM")


class SlowCrmProvider(FakeOutageCrmProvider):
    async def find_contact(self, tenant_id, store_id, phone):
        await asyncio.sleep(30)


def test_tp03_memory_returns_masked_contact_and_outcome(crm_tool):
    result = asyncio.run(crm_tool.LookupCrmContactTool(memory()).run(context(), {}))
    assert result == {
        "found": True,
        "contact": {
            "name": "Alice Johnson",
            "email_masked": "a***@example.com",
            "tags": ["loyalty:gold"],
            "last_outcome": "resolved",
        },
    }


def test_tp04_http_provider_returns_json_safe_contact(crm_tool):
    app = FastAPI()
    app.include_router(router)
    app.state.store_data = StoreData()
    provider = MockHttpCrmProvider("http://commerce-mock", transport=httpx.ASGITransport(app=app))
    result = asyncio.run(crm_tool.LookupCrmContactTool(provider).run(context(), {}))
    assert result == {
        "found": True,
        "contact": {
            "name": "Alice Johnson",
            "email_masked": "a***@example.com",
            "tags": ["loyalty:gold"],
            "last_outcome": None,
        },
    }
    assert json.loads(json.dumps(result)) == result


def test_tp05_untrusted_arguments_do_not_select_phone_or_store(crm_tool):
    provider = memory()
    provider.add_contact("globex-store", "+15550200001", contact(name="Grace"))
    result = asyncio.run(
        crm_tool.LookupCrmContactTool(provider).run(
            context(), {"phone": "+15550200001", "store_id": "globex-store", "tenant_id": str(GLOBEX)}
        )
    )
    assert result["contact"]["name"] == "Alice Johnson"
    assert result["contact"]["email_masked"] == "a***@example.com"


def test_tp06_unknown_caller_never_reaches_unavailable_crm(crm_tool):
    assert (
        asyncio.run(crm_tool.LookupCrmContactTool(FakeOutageCrmProvider()).run(context(customer_id=None), {}))
        == ABSENT
    )


def test_tp07_no_store_never_reaches_unavailable_crm(crm_tool):
    ctx = context()
    ctx.database.stores.clear()
    assert asyncio.run(crm_tool.LookupCrmContactTool(FakeOutageCrmProvider()).run(ctx, {})) == ABSENT


def test_tp08_absent_and_disabled_crm_are_not_found(crm_tool):
    assert asyncio.run(crm_tool.LookupCrmContactTool(InMemoryCrmProvider()).run(context(), {})) == ABSENT
    assert (
        asyncio.run(
            crm_tool.LookupCrmContactTool().run(context(settings=Settings(crm_provider="disabled")), {})
        )
        == ABSENT
    )


@pytest.mark.parametrize(
    "email,expected",
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("not-an-email", None),
        ("call alice@example.com now", None),
        (" bob.smith+x@shop.co.uk ", "b***@shop.co.uk"),
    ],
)
def test_tp09_email_requires_full_match_and_contact_values_are_json_safe(crm_tool, email, expected):
    assert crm_tool.mask_contact_email(email) == expected
    assert crm_tool.build_contact_view(contact(name=None, email=email, tags=(), last_outcome=None)) == {
        "name": None,
        "email_masked": expected,
        "tags": [],
        "last_outcome": None,
    }


def test_tp10_crm_outage_has_fixed_safe_value_error(crm_tool):
    provider = memory()
    provider.unavailable = True
    with pytest.raises(crm_tool.CrmLookupUnavailableError) as error:
        asyncio.run(crm_tool.LookupCrmContactTool(provider).run(context(), {}))
    assert isinstance(error.value, ValueError)
    assert str(error.value) == crm_tool.CRM_UNAVAILABLE_MESSAGE


def test_tp11_crm_deadline_precedes_gateway_timeout(crm_tool):
    assert crm_tool.CRM_LOOKUP_DEADLINE_SECONDS == 6.0 < TOOL_TIMEOUT_SECONDS
    started = time.perf_counter()
    with pytest.raises(crm_tool.CrmLookupUnavailableError, match="customer records"):
        asyncio.run(
            crm_tool.LookupCrmContactTool(SlowCrmProvider(), deadline_seconds=0.05).run(context(), {})
        )
    assert time.perf_counter() - started < 1


def test_tp12_tool_logs_no_contact_pii_on_success_outage_or_timeout(crm_tool, caplog):
    with caplog.at_level(logging.DEBUG):
        asyncio.run(crm_tool.LookupCrmContactTool(memory()).run(context(), {}))
        for provider in [FakeOutageCrmProvider(), SlowCrmProvider()]:
            with pytest.raises(crm_tool.CrmLookupUnavailableError):
                asyncio.run(crm_tool.LookupCrmContactTool(provider, deadline_seconds=0.05).run(context(), {}))
    for record in caplog.records:
        text = str(record.__dict__)
        assert all(secret not in text for secret in ["5550000001", "alice@example.com", "Alice Johnson"])
    warnings = [r for r in caplog.records if r.name == crm_tool.__name__]
    assert len(warnings) == 2
    assert {r.error_type for r in warnings} == {"CrmUnavailableError", "TimeoutError"}
    assert all(
        r.levelno == logging.WARNING and r.tenant_id == str(ACME) and r.exc_info is None for r in warnings
    )


def test_tp13_provider_is_lazily_created_and_reused(crm_tool):
    tool = crm_tool.LookupCrmContactTool()
    ctx = context()
    provider = tool.crm_provider(ctx)
    assert isinstance(provider, InMemoryCrmProvider)
    assert tool.crm_provider(ctx) is provider


def test_tp14_tenant_store_isolates_identical_customer_phones(crm_tool):
    tool = crm_tool.LookupCrmContactTool(memory())
    assert asyncio.run(tool.run(context(tenant_id=GLOBEX), {})) == ABSENT
    assert asyncio.run(tool.run(context(), {}))["found"] is True


class SavepointDatabase:
    """Gateway transactions are savepoints in one rolled-back outer transaction."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection

    async def fetch(self, query, *args):
        return await self.connection.fetch(query, *args)

    async def fetchrow(self, query, *args):
        return await self.connection.fetchrow(query, *args)

    async def fetchval(self, query, *args):
        return await self.connection.fetchval(query, *args)

    async def execute(self, query, *args):
        return await self.connection.execute(query, *args)


@asynccontextmanager
async def postgres():
    database = Database(get_settings().database_url, min_size=1, max_size=1)
    try:
        await database.connect()
    except (OSError, asyncpg.PostgresError) as error:
        pytest.skip(f"Postgres unavailable: {type(error).__name__}")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await connection.execute("SET LOCAL lock_timeout = '3s'")
                await connection.execute(
                    (ROOT / "db/migrations/016_tenant_scoped_tool_call_ids.sql").read_text()
                )
                await connection.execute((ROOT / "db/migrations/021_crm_tool_permission.sql").read_text())
                yield connection
            except asyncpg.LockNotAvailableError:
                pytest.skip("dev database busy")
            finally:
                await transaction.rollback()
    finally:
        await database.close()


async def seed_call(connection, allowed=True):
    tenant, customer, config, call_id = [uuid4() for _ in range(4)]
    store = "t12-store-" + tenant.hex
    phone = "+1999" + str(int(tenant.hex[:10], 16) % 10000000).zfill(7)
    await connection.execute(
        "INSERT INTO tenants (id, name, slug) VALUES ($1, 'T12 test', $2)", tenant, "t12-" + tenant.hex
    )
    await connection.execute(
        "INSERT INTO customers (id, tenant_id, full_name, phone_number) VALUES ($1, $2, 'T12 customer', $3)",
        customer,
        tenant,
        phone,
    )
    await connection.execute(
        "INSERT INTO tenant_integrations (tenant_id, provider, external_account_id) VALUES ($1, 'commerce', $2)",
        tenant,
        store,
    )
    await connection.execute(
        "INSERT INTO agent_configs (id, tenant_id, name, system_prompt, first_message, enabled_tools) VALUES ($1, $2, 'T12', 'Help', 'Hello', $3)",
        config,
        tenant,
        ["lookup_crm_contact"],
    )
    if allowed:
        await connection.execute(
            "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, 'lookup_crm_contact', true)",
            tenant,
        )
    call = await connection.fetchrow(
        "INSERT INTO calls (id, tenant_id, customer_id, agent_config_id, direction, status, provider_call_id) VALUES ($1, $2, $3, $4, 'inbound', 'in_progress', $5) RETURNING *",
        call_id,
        tenant,
        customer,
        config,
        "t12-" + call_id.hex,
    )
    return dict(call), store, phone


async def assert_failure(connection, call, request, response, expected):
    assert response == {"toolCallId": request.provider_tool_call_id, "error": expected}
    row = await connection.fetchrow(
        "SELECT * FROM tool_invocations WHERE tenant_id=$1 AND provider_tool_call_id=$2",
        call["tenant_id"],
        request.provider_tool_call_id,
    )
    assert row["status"] == "failed" and row["error_message"] == expected
    envelope = await connection.fetchval(
        "SELECT envelope FROM outbox_events WHERE tenant_id=$1 AND event_type='tool.failed' AND envelope->>'tool_invocation_id'=$2",
        call["tenant_id"],
        str(row["id"]),
    )
    assert envelope["payload"]["error"] == expected
    assert envelope["payload"]["tool_name"] == "lookup_crm_contact"
    assert envelope["payload"]["duration_ms"] >= 0


def test_tp15_gateway_saves_masked_success_and_outbox(crm_tool):
    async def scenario():
        async with postgres() as connection:
            call, store, phone = await seed_call(connection)
            provider = InMemoryCrmProvider()
            provider.add_contact(store, phone, contact())
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(provider)]),
                Settings(),
            )
            request = ToolCallRequest("t12-" + uuid4().hex, "lookup_crm_contact", {})
            response = await gateway.run_tool_call(call, request)
            result = json.loads(response["result"])
            assert result["contact"]["email_masked"] == "a***@example.com"
            row = await connection.fetchrow(
                "SELECT * FROM tool_invocations WHERE tenant_id=$1 AND provider_tool_call_id=$2",
                call["tenant_id"],
                request.provider_tool_call_id,
            )
            assert row["status"] == "succeeded" and row["result"] == result
            envelope = await connection.fetchval(
                "SELECT envelope FROM outbox_events WHERE tenant_id=$1 AND event_type='tool.succeeded' AND envelope->>'tool_invocation_id'=$2",
                call["tenant_id"],
                str(row["id"]),
            )
            assert envelope["payload"]["result"] == result

    asyncio.run(scenario())


@pytest.mark.parametrize("scenario", ["outage", "slow", "denied"])
def test_tp16_tp17_tp18_gateway_saves_safe_failure(crm_tool, scenario):
    async def run_scenario():
        async with postgres() as connection:
            call, _, _ = await seed_call(connection, allowed=scenario != "denied")
            provider = SlowCrmProvider() if scenario == "slow" else FakeOutageCrmProvider()
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(provider, deadline_seconds=0.05)]),
                Settings(),
            )
            request = ToolCallRequest("t12-" + uuid4().hex, "lookup_crm_contact", {})
            started = time.perf_counter()
            response = await gateway.run_tool_call(call, request)
            if scenario == "slow":
                assert time.perf_counter() - started < 2
            expected = "not_authorized" if scenario == "denied" else crm_tool.CRM_UNAVAILABLE_MESSAGE
            await assert_failure(connection, call, request, response, expected)

    asyncio.run(run_scenario())


def test_tp19_gateway_duplicate_returns_first_result(crm_tool):
    async def scenario():
        async with postgres() as connection:
            call, store, phone = await seed_call(connection)
            provider = InMemoryCrmProvider()
            provider.add_contact(store, phone, contact())
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(provider)]),
                Settings(),
            )
            request = ToolCallRequest("t12-" + uuid4().hex, "lookup_crm_contact", {})
            first = await gateway.run_tool_call(call, request)
            provider.add_contact(store, phone, contact(tags=("changed",)))
            second = await gateway.run_tool_call(call, request)
            assert first["toolCallId"] == second["toolCallId"]
            assert json.loads(first["result"]) == json.loads(second["result"])
            assert json.loads(second["result"])["contact"]["tags"] == ["loyalty:gold"]
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM tool_invocations WHERE tenant_id=$1 AND provider_tool_call_id=$2",
                    call["tenant_id"],
                    request.provider_tool_call_id,
                )
                == 1
            )

    asyncio.run(scenario())


def test_tp20_gateway_cannot_read_other_tenant_store(crm_tool):
    async def scenario():
        async with postgres() as connection:
            call_a, store_a, phone_a = await seed_call(connection)
            call_b, _, _ = await seed_call(connection)
            await connection.execute(
                "UPDATE customers SET phone_number=$1 WHERE tenant_id=$2 AND id=$3",
                phone_a,
                call_b["tenant_id"],
                call_b["customer_id"],
            )
            provider = InMemoryCrmProvider()
            provider.add_contact(store_a, phone_a, contact())
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(provider)]),
                Settings(),
            )
            request = ToolCallRequest(
                "t12-" + uuid4().hex,
                "lookup_crm_contact",
                {"store_id": store_a, "tenant_id": str(call_a["tenant_id"])},
            )
            assert json.loads((await gateway.run_tool_call(call_b, request))["result"]) == ABSENT

    asyncio.run(scenario())


def test_tp23_other_tenant_customer_never_reaches_crm(crm_tool):
    ctx = context()
    del ctx.database.phones[(ACME, CUSTOMER)]
    assert asyncio.run(crm_tool.LookupCrmContactTool(FakeOutageCrmProvider()).run(ctx, {})) == ABSENT


def test_tp24_bad_provider_configuration_is_safe(crm_tool, caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(crm_tool.CrmLookupUnavailableError) as error:
        asyncio.run(crm_tool.LookupCrmContactTool().run(context(settings=Settings(crm_provider="bogus")), {}))
    assert str(error.value) == crm_tool.CRM_UNAVAILABLE_MESSAGE
    warnings = [r for r in caplog.records if r.name == crm_tool.__name__]
    assert len(warnings) == 1 and warnings[0].error_type == "ValueError"
    assert warnings[0].tenant_id == str(ACME) and warnings[0].exc_info is None
    assert "bogus" not in str(warnings[0].__dict__)


def test_tp25_traces_contain_only_safe_lookup_facts(crm_tool, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(crm_tool, "tracer", tracing.get_tracer("t12"))
    for provider in [memory(), InMemoryCrmProvider()]:
        asyncio.run(crm_tool.LookupCrmContactTool(provider).run(context(), {}))
    spans = exporter.get_finished_spans()
    assert len(spans) == 2
    assert [s.attributes["crm.found"] for s in spans] == [True, False]
    for span in spans:
        assert span.name == "tool.lookup_crm_contact"
        assert span.attributes["tenant_id"] == str(ACME)
        assert all(
            secret not in str(span.attributes)
            for secret in ["5550000001", "alice@example.com", "Alice Johnson"]
        )
    tracing.shutdown()


def test_tp26_crm_exception_cause_never_leaks_into_trace(crm_tool, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    class ChainedOutage(FakeOutageCrmProvider):
        async def find_contact(self, tenant_id, store_id, phone):
            try:
                raise RuntimeError(PHONE + " alice@example.com Alice Johnson")
            except RuntimeError as error:
                raise CrmUnavailableError("CRM failed") from error

    exporter = InMemorySpanExporter()
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(crm_tool, "tracer", tracing.get_tracer("t12-error"))
    with pytest.raises(crm_tool.CrmLookupUnavailableError) as error:
        asyncio.run(crm_tool.LookupCrmContactTool(ChainedOutage()).run(context(), {}))
    assert str(error.value) == crm_tool.CRM_UNAVAILABLE_MESSAGE
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    for span in spans:
        recorded = str(
            (span.attributes, [(e.name, dict(e.attributes)) for e in span.events], span.status.description)
        )
        assert all(secret not in recorded for secret in ["5550000001", "alice@example.com", "Alice Johnson"])
    tracing.shutdown()


def test_tp27_retry_while_requested_does_not_execute_again(crm_tool):
    from services.api_service.tools import repository

    async def scenario():
        async with postgres() as connection:
            call, _, _ = await seed_call(connection)
            request = ToolCallRequest("t12-" + uuid4().hex, "lookup_crm_contact", {})
            await repository.insert_tool_invocation(
                connection,
                call["tenant_id"],
                call["id"],
                request.provider_tool_call_id,
                request.tool_name,
                {},
            )
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(FakeOutageCrmProvider())]),
                Settings(),
            )
            assert await gateway.run_tool_call(call, request) == {
                "toolCallId": request.provider_tool_call_id,
                "error": "This tool call is still being processed",
            }
            rows = await connection.fetch(
                "SELECT status FROM tool_invocations WHERE tenant_id=$1 AND provider_tool_call_id=$2",
                call["tenant_id"],
                request.provider_tool_call_id,
            )
            assert [r["status"] for r in rows] == ["requested"]
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE tenant_id=$1", call["tenant_id"]
                )
                == 0
            )

    asyncio.run(scenario())


def test_tp28_retry_after_failure_keeps_first_error(crm_tool):
    async def scenario():
        async with postgres() as connection:
            call, store, phone = await seed_call(connection)
            provider = InMemoryCrmProvider()
            provider.add_contact(store, phone, contact())
            provider.unavailable = True
            gateway = ToolGateway(
                SavepointDatabase(connection),
                ToolRegistry([crm_tool.LookupCrmContactTool(provider)]),
                Settings(),
            )
            request = ToolCallRequest("t12-" + uuid4().hex, "lookup_crm_contact", {})
            first = await gateway.run_tool_call(call, request)
            provider.unavailable = False
            assert (
                await gateway.run_tool_call(call, request)
                == first
                == {"toolCallId": request.provider_tool_call_id, "error": crm_tool.CRM_UNAVAILABLE_MESSAGE}
            )
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM tool_invocations WHERE tenant_id=$1 AND provider_tool_call_id=$2",
                    call["tenant_id"],
                    request.provider_tool_call_id,
                )
                == 1
            )

    asyncio.run(scenario())


def test_tp29_later_read_observes_new_crm_outcome(crm_tool):
    from shared.crm.base import CallOutcomeRecord

    async def scenario():
        provider = memory()
        tool = crm_tool.LookupCrmContactTool(provider)
        ctx = context()
        assert (await tool.run(ctx, {}))["contact"]["last_outcome"] == "resolved"
        assert await provider.record_call_outcome(
            ACME, "acme-store", CallOutcomeRecord("new-call", PHONE, "refund", "unresolved", "Pending")
        )
        assert (await tool.run(ctx, {}))["contact"]["last_outcome"] == "unresolved"

    asyncio.run(scenario())


@pytest.mark.parametrize("phone", [None, "", "   "])
def test_tp30_empty_trusted_phone_does_not_reach_crm(crm_tool, phone):
    ctx = context()
    ctx.database.phones[(ACME, CUSTOMER)] = phone
    assert asyncio.run(crm_tool.LookupCrmContactTool(FakeOutageCrmProvider()).run(ctx, {})) == ABSENT
