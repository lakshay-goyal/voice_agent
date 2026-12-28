"""get_company_context: agent answer, local fallback in time, permissions and tenants.

Tests with `tool_scenario` need Postgres (everything is rolled back); the others need nothing.
"""

import asyncio
import gc
import json
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.tools import get_company_context as tool_module
from services.api_service.tools.base_tool import Tool, ToolArgumentError, ToolContext
from services.api_service.tools.context_repository import has_email_on_this_call
from services.api_service.tools.gateway import TOOL_TIMEOUT_SECONDS, ToolCallRequest, ToolGateway
from services.api_service.tools.get_company_context import GetCompanyContextTool
from services.api_service.tools.get_customer_memory import GetCustomerMemoryTool
from services.api_service.tools.get_email_context import GetEmailContextTool
from services.api_service.tools.get_order_history import GetOrderHistoryTool
from services.api_service.tools.local_evidence import (
    NOT_ALLOWED_NOTE,
    NOT_CHECKED_NOTE,
    PART_TIMEOUT_SECONDS,
    LocalEvidenceCollector,
)
from services.api_service.tools.registry import ToolRegistry
from services.api_service.tools.search_policies import SearchPoliciesTool
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.context_agent import ContextAnswer
from shared.context_agent.fake_agent import FakeContextAgent
from tests.live_tool_support import make_test_settings, tool_scenario

TOOL_NAMES_BY_PART = {
    "policies": "search_policies",
    "orders": "get_order_history",
    "memories": "get_customer_memory",
    "emails": "get_email_context",
}
GOOD_ANSWER = ContextAnswer(True, "Yes, within 30 days.", ("Refunds",), ("e-mail queued",))
NO_ANSWER = ContextAnswer(False, "I could not find that.")
UNAVAILABLE = FakeContextAgent(unavailable=True)


class FakeDatabase:
    """Allows every tool; `email_on_call` is the answer of has_email_on_this_call."""

    def __init__(self, email_on_call=False):
        self.email_on_call = email_on_call

    async def fetchval(self, query, *arguments):
        if "tenant_tool_permissions" in query:
            return True
        if isinstance(self.email_on_call, Exception):
            raise self.email_on_call
        return self.email_on_call

    async def fetchrow(self, query, *arguments):
        return None  # no agent config: the fallback assistant offers every tool


class FakeTool(Tool):
    """One evidence part that answers, fails or hangs."""

    def __init__(self, part, items=(), error=None, delay_seconds=0.0):
        self.name = TOOL_NAMES_BY_PART[part]
        self.result = {"found": bool(items), part: list(items)}
        self.error = error
        self.delay_seconds = delay_seconds
        self.was_cancelled = False

    async def run(self, context, arguments):
        try:
            await asyncio.sleep(self.delay_seconds)
        except asyncio.CancelledError:
            self.was_cancelled = True
            raise
        if self.error:
            raise self.error
        return self.result


def make_tools(**changes) -> dict[str, Tool]:
    return {part: changes.get(part) or FakeTool(part, [f"{part}-fact"]) for part in TOOL_NAMES_BY_PART}


def fake_context(database=None, **settings) -> ToolContext:
    return ToolContext(
        database or FakeDatabase(), make_test_settings(**settings), uuid4(), uuid4(), uuid4(), None, "test"
    )


def run_tool(agent, context=None, collector=None, question="Can I get a refund?"):
    tool = GetCompanyContextTool(agent, collector or LocalEvidenceCollector(make_tools()))
    return asyncio.run(tool.run(context or fake_context(), {"question": question}))


# ----------------------------------------------------------------------
# Agent answer and fallback
# ----------------------------------------------------------------------


def test_agent_answer_is_returned_and_slow_local_work_is_stopped():
    slow_orders = FakeTool("orders", delay_seconds=30)
    agent = FakeContextAgent(GOOD_ANSWER, delay_seconds=0.02)
    context = fake_context()
    result = run_tool(agent, context, LocalEvidenceCollector(make_tools(orders=slow_orders)))
    assert result == {
        "source": "context_agent",
        "answered": True,
        "answer": "Yes, within 30 days.",
        "sources": ["Refunds"],
        "actions": ["e-mail queued"],
    }
    assert slow_orders.was_cancelled
    assert (agent.questions[0].tenant_id, agent.questions[0].call_id) == (context.tenant_id, context.call_id)


def test_unavailable_agent_gives_local_evidence_with_instructions():
    result = run_tool(UNAVAILABLE)
    assert (result["source"], result["answered"]) == ("local_evidence", False)
    assert result["evidence"]["policies"] == ["policies-fact"]
    assert result["evidence"]["orders"] == ["orders-fact"]
    assert result["email_already_sent"] is False
    assert "only from this evidence" in result["message"]
    json.dumps(result)


def test_agent_without_an_answer_is_combined_with_local_evidence():
    result = run_tool(FakeContextAgent(NO_ANSWER))
    assert (result["source"], result["answered"]) == ("context_agent", False)
    assert result["answer"] == "I could not find that."
    assert result["evidence"]["memories"] == ["memories-fact"]


def test_slow_agent_falls_back_at_the_configured_time():
    started = time.perf_counter()
    result = run_tool(
        FakeContextAgent(GOOD_ANSWER, delay_seconds=30), fake_context(context_agent_timeout_seconds=0.1)
    )
    assert result["source"] == "local_evidence"
    assert time.perf_counter() - started < 1


def test_whole_tool_stays_below_the_gateway_limit_even_with_a_wrong_setting(monkeypatch):
    worst_case = max(tool_module.MAX_AGENT_SECONDS, PART_TIMEOUT_SECONDS)
    assert worst_case + tool_module.EMAIL_CHECK_TIMEOUT_SECONDS < TOOL_TIMEOUT_SECONDS

    monkeypatch.setattr(tool_module, "MAX_AGENT_SECONDS", 0.1)
    started = time.perf_counter()
    result = run_tool(
        FakeContextAgent(GOOD_ANSWER, delay_seconds=30), fake_context(context_agent_timeout_seconds=60)
    )
    assert result["source"] == "local_evidence"
    assert time.perf_counter() - started < 1


def test_misspelled_provider_still_gives_local_evidence():
    result = run_tool(None, fake_context(context_agent_provider="evee"))
    assert result["source"] == "local_evidence"


def test_call_that_the_gateway_stops_leaves_no_task_or_unread_error_behind():
    problems = []

    async def run():
        asyncio.get_running_loop().set_exception_handler(lambda loop, details: problems.append(details))
        slow_tools = make_tools(orders=FakeTool("orders", delay_seconds=30))
        tool = GetCompanyContextTool(
            FakeContextAgent(GOOD_ANSWER, delay_seconds=30), LocalEvidenceCollector(slow_tools)
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(tool.run(fake_context(), {"question": "Refund?"}), 0.05)
        gc.collect()
        return asyncio.all_tasks() - {asyncio.current_task()}

    assert asyncio.run(run()) == set()
    assert problems == []


@pytest.mark.parametrize("question", [None, "", "   ", 5, ["a"]])
def test_question_must_be_a_text(question):
    with pytest.raises(ToolArgumentError):
        run_tool(UNAVAILABLE, question=question)


# ----------------------------------------------------------------------
# Local evidence
# ----------------------------------------------------------------------


def test_one_failing_and_one_hanging_part_never_hurt_the_others():
    tools = make_tools(
        orders=FakeTool("orders", error=RuntimeError("bug")), emails=FakeTool("emails", delay_seconds=30)
    )
    evidence = asyncio.run(LocalEvidenceCollector(tools, 0.1).collect(fake_context(), "Refund?"))
    assert evidence.parts["policies"] == ["policies-fact"]
    assert evidence.parts["memories"] == ["memories-fact"]
    assert evidence.parts["orders"] == evidence.parts["emails"] == []
    # "We could not look" must not sound like "there is nothing".
    assert evidence.notes == {"orders": NOT_CHECKED_NOTE, "emails": NOT_CHECKED_NOTE}


@pytest.mark.parametrize(
    ("email_on_call", "expected"), [(True, True), (False, False), (OSError("database down"), False)]
)
def test_result_says_when_this_call_already_has_an_email(email_on_call, expected):
    result = run_tool(UNAVAILABLE, fake_context(FakeDatabase(email_on_call)))
    assert result["email_already_sent"] is expected
    assert ("do not send it again" in result["message"]) is expected


# ----------------------------------------------------------------------
# With Postgres, through the real tools
# ----------------------------------------------------------------------


class OneQueryAtATimeDatabase:
    """The evidence parts query at the same time, but the rolled-back test has a single connection."""

    def __init__(self, database):
        self.database = database
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self):
        async with self.lock, self.database.transaction() as connection:
            yield connection

    async def fetch(self, *arguments):
        async with self.lock:
            return await self.database.fetch(*arguments)

    async def fetchrow(self, *arguments):
        async with self.lock:
            return await self.database.fetchrow(*arguments)

    async def fetchval(self, *arguments):
        async with self.lock:
            return await self.database.fetchval(*arguments)


async def add_facts(database, tenant, label, store) -> None:
    """One policy, memory, e-mail and order that carry the tenant's label."""
    await database.execute(
        """INSERT INTO knowledge_articles (tenant_id, title, content, category)
           VALUES ($1, 'Refund policy', $2, 'policy')""",
        tenant.tenant_id,
        f"{label} refund within 30 days",
    )
    await database.execute(
        """INSERT INTO customer_memories (tenant_id, customer_id, kind, content, source_key)
           VALUES ($1, $2, 'note', $3, $4)""",
        tenant.tenant_id,
        tenant.customer_id,
        f"{label} memory",
        f"note:{uuid4()}",
    )
    await database.execute(
        """INSERT INTO customer_emails (tenant_id, customer_id, provider_event_id, from_email, subject,
                                        body_text, received_at)
           VALUES ($1, $2, $3, $4, $5, 'text', now())""",
        tenant.tenant_id,
        tenant.customer_id,
        str(uuid4()),
        tenant.email,
        f"{label} e-mail",
    )
    store.add_order(
        tenant.store_id,
        {"order_id": f"{label}-order", "customer_phone": tenant.phone, "status": "shipped", "items": []},
    )
    for tool_name in ("get_company_context", *TOOL_NAMES_BY_PART.values()):
        await database.execute(
            "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, $2, true)",
            tenant.tenant_id,
            tool_name,
        )


async def switch_off(database, tenant, tool_name) -> None:
    await database.execute(
        "UPDATE tenant_tool_permissions SET allowed = false WHERE tenant_id = $1 AND tool_name = $2",
        tenant.tenant_id,
        tool_name,
    )


def make_real_tool(store) -> GetCompanyContextTool:
    tools = {
        "policies": SearchPoliciesTool(),
        "orders": GetOrderHistoryTool(store),
        "memories": GetCustomerMemoryTool(),
        "emails": GetEmailContextTool(),
    }
    return GetCompanyContextTool(UNAVAILABLE, LocalEvidenceCollector(tools))


def collect_for_first_tenant(change=None) -> dict:
    """Two tenants with the same caller; the first one asks. `change` can alter the data before."""

    async def run():
        async with tool_scenario() as scenario:
            store = InMemoryCommerceProvider()
            await add_facts(scenario.database, scenario.first, "FIRST", store)
            await add_facts(scenario.database, scenario.second, "SECOND", store)
            context = scenario.context(scenario.first)
            if change:
                await change(scenario, context)
            context.database = OneQueryAtATimeDatabase(scenario.database)
            return await make_real_tool(store).run(context, {"question": "refund within 30 days"})

    return asyncio.run(run())


def test_evidence_holds_all_four_parts_of_this_tenant_only():
    result = collect_for_first_tenant()
    evidence = json.dumps(result["evidence"])
    for fact in ("FIRST refund", "FIRST memory", "FIRST e-mail", "FIRST-order"):
        assert fact in evidence
    assert "SECOND" not in evidence
    assert result["evidence_notes"] == {}


def test_tool_that_the_tenant_switched_off_is_not_in_the_evidence():
    async def change(scenario, context):
        await switch_off(scenario.database, scenario.first, "get_order_history")

    result = collect_for_first_tenant(change)
    assert result["evidence"]["orders"] == []
    assert result["evidence_notes"] == {"orders": NOT_ALLOWED_NOTE}
    assert result["evidence"]["policies"]


def test_tool_that_the_agent_config_does_not_offer_is_not_in_the_evidence():
    async def change(scenario, context):
        context.agent_config_id = await scenario.database.fetchval(
            """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, enabled_tools)
               VALUES ($1, 'Small agent', 'Help', 'Hi', $2) RETURNING id""",
            scenario.first.tenant_id,
            ["get_company_context", "search_policies"],
        )

    result = collect_for_first_tenant(change)
    assert result["evidence"]["policies"]
    assert set(result["evidence_notes"]) == {"orders", "memories", "emails"}
    assert "FIRST-order" not in json.dumps(result)


def test_gateway_runs_the_tool_and_refuses_it_when_switched_off():
    async def run():
        async with tool_scenario() as scenario:
            store = InMemoryCommerceProvider()
            await add_facts(scenario.database, scenario.first, "FIRST", store)
            await add_facts(scenario.database, scenario.second, "SECOND", store)
            await switch_off(scenario.database, scenario.second, "get_company_context")
            gateway = ToolGateway(
                OneQueryAtATimeDatabase(scenario.database),
                ToolRegistry([make_real_tool(store)]),
                scenario.settings,
            )
            answers = []
            for tenant in (scenario.first, scenario.second):
                call = {
                    "id": tenant.call_id,
                    "tenant_id": tenant.tenant_id,
                    "customer_id": tenant.customer_id,
                }
                request = ToolCallRequest(f"tc-{uuid4()}", "get_company_context", {"question": "refund"})
                answers.append(await gateway.run_tool_call(call, request))
            return answers

    allowed, refused = asyncio.run(run())
    assert "FIRST-order" in allowed["result"]
    assert refused["error"] == "not_authorized"


@pytest.mark.parametrize(
    ("tool_name", "status", "result", "expected"),
    [
        ("send_email", "requested", None, True),
        ("send_email", "succeeded", {"queued": True}, True),
        ("send_email", "succeeded", {"queued": False}, False),
        ("send_email", "failed", None, False),
        ("search_policies", "succeeded", {"queued": True}, False),
    ],
)
def test_only_an_email_that_is_on_its_way_from_this_call_counts(tool_name, status, result, expected):
    async def run():
        async with tool_scenario() as scenario:
            first, second = scenario.first, scenario.second
            await scenario.database.execute(
                """INSERT INTO tool_invocations (tenant_id, call_id, provider_tool_call_id, tool_name,
                                                 status, result)
                   VALUES ($1, $2, $3, $4, $5, $6)""",
                first.tenant_id,
                first.call_id,
                f"mcp:{uuid4()}",
                tool_name,
                status,
                result,
            )
            own = await has_email_on_this_call(scenario.database, first.tenant_id, first.call_id)
            wrong_tenant = await has_email_on_this_call(scenario.database, second.tenant_id, first.call_id)
            other_call = await has_email_on_this_call(scenario.database, second.tenant_id, second.call_id)
            return own, wrong_tenant, other_call

    assert asyncio.run(run()) == (expected, False, False)
