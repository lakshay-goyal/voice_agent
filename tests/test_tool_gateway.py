"""
The tool gateway answers all tool calls of one webhook together, in order and in time.

No Docker needed: tool_invocations is an in-memory fake and the tools only sleep.
"""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.tools import gateway as gateway_module
from services.api_service.tools.authorization import AuthorizationDecision
from services.api_service.tools.base_tool import Tool
from services.api_service.tools.gateway import ToolCallRequest, ToolGateway
from services.api_service.tools.registry import ToolRegistry
from shared.config import Settings

CALL = {"id": uuid4(), "tenant_id": uuid4(), "customer_id": None, "agent_config_id": None}


class FakeDatabase:
    @asynccontextmanager
    async def transaction(self):
        yield self


class FakeInvocations:
    """tool_invocations: one row per (tenant, provider tool call id), like the unique index."""

    def __init__(self, monkeypatch):
        self.rows = {}
        self.event_types = []
        self.fail_for = None
        for name in (
            "insert_tool_invocation",
            "mark_tool_succeeded",
            "mark_tool_failed",
            "get_tool_invocation_by_provider_id",
        ):
            monkeypatch.setattr(gateway_module.repository, name, getattr(self, name))
        monkeypatch.setattr(gateway_module, "save_event_to_outbox", self.save_event)

    async def insert_tool_invocation(self, connection, tenant_id, call_id, provider_id, tool_name, arguments):
        if provider_id == self.fail_for:
            raise ConnectionError("database is gone")
        if (tenant_id, provider_id) in self.rows:
            return None
        row = {"id": uuid4(), "status": "requested", "result": None, "error_message": None}
        self.rows[(tenant_id, provider_id)] = row
        return row

    async def mark_tool_succeeded(self, connection, tenant_id, invocation_id, result):
        return self._finish(invocation_id, status="succeeded", result=result)

    async def mark_tool_failed(self, connection, tenant_id, invocation_id, error_message):
        return self._finish(invocation_id, status="failed", error_message=error_message)

    def _finish(self, invocation_id, **changes):
        next(row for row in self.rows.values() if row["id"] == invocation_id).update(changes)
        return True

    async def get_tool_invocation_by_provider_id(self, database, tenant_id, provider_id):
        return self.rows.get((tenant_id, provider_id))

    async def save_event(self, connection, event):
        self.event_types.append(event.event_type)

    def statuses(self) -> list[str]:
        return [row["status"] for row in self.rows.values()]


class SleepingTool(Tool):
    """Sleeps for `seconds`, then echoes its label. Remembers how many ran at the same time."""

    name = "sleeping"

    def __init__(self):
        self.labels = []
        self.running = 0
        self.most_running = 0

    async def run(self, context, arguments):
        self.labels.append(arguments["label"])
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            await asyncio.sleep(arguments["seconds"])
        finally:
            self.running -= 1
        return {"label": arguments["label"]}


class AllowEverything:
    async def authorize(self, tenant_id, agent_config_id, tool_name):
        return AuthorizationDecision(True, "allowed")


@pytest.fixture
def invocations(monkeypatch):
    return FakeInvocations(monkeypatch)


def run_calls(tool: SleepingTool, requests: list[ToolCallRequest]) -> tuple[list[dict], float]:
    tool_gateway = ToolGateway(FakeDatabase(), ToolRegistry([tool]), Settings())
    tool_gateway.authorizer = AllowEverything()
    started = time.perf_counter()
    results = asyncio.run(tool_gateway.run_tool_calls(CALL, requests))
    return results, time.perf_counter() - started


def request(tool_call_id: str, seconds: float = 0) -> ToolCallRequest:
    return ToolCallRequest(tool_call_id, "sleeping", {"label": tool_call_id, "seconds": seconds})


def test_tool_calls_run_together_and_answer_in_request_order(invocations):
    results, seconds = run_calls(SleepingTool(), [request("slow", 0.3), request("fast"), request("mid", 0.2)])

    assert [result["toolCallId"] for result in results] == ["slow", "fast", "mid"]
    assert [json.loads(result["result"])["label"] for result in results] == ["slow", "fast", "mid"]
    assert seconds < 0.45  # one after the other would take 0.5 s


def test_one_webhook_never_takes_the_whole_connection_pool(invocations):
    tool = SleepingTool()
    results, _ = run_calls(tool, [request(f"t{number}", 0.02) for number in range(12)])

    assert len(results) == 12
    assert 1 < tool.most_running <= 4


def test_same_tool_call_twice_in_one_webhook_runs_once(invocations):
    tool = SleepingTool()
    results, _ = run_calls(tool, [request("same", 0.05), request("other"), request("same", 0.05)])

    assert sorted(tool.labels) == ["other", "same"]
    assert [result["toolCallId"] for result in results] == ["same", "other", "same"]
    assert results[0] == results[2]
    assert "result" in results[2]


def test_all_answers_arrive_inside_the_webhook_time_budget(invocations, monkeypatch):
    monkeypatch.setattr(gateway_module, "WEBHOOK_BUDGET_SECONDS", 0.3)
    tool = SleepingTool()

    results, seconds = run_calls(tool, [request(f"t{number}", 5) for number in range(6)])

    assert seconds < 1
    assert len(results) == 6 and all("error" in result for result in results)
    assert tool.labels == ["t0", "t1", "t2", "t3"]  # the last two never started
    assert invocations.statuses() == ["failed"] * 6  # every row is closed, nothing left for the sweeper
    assert invocations.event_types.count("tool.failed") == 6


def test_database_failure_fails_the_webhook_after_the_other_tools_finished(invocations):
    invocations.fail_for = "broken"
    with pytest.raises(ConnectionError):
        run_calls(SleepingTool(), [request("broken"), request("fine", 0.05)])
    assert invocations.statuses() == ["succeeded"]


def test_no_tool_calls_give_no_answers(invocations):
    assert run_calls(SleepingTool(), [])[0] == []
