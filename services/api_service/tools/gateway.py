"""
Secure Tool Gateway - authorizes and runs the agent's tools during a LIVE call.

The caller is waiting on the phone, so this answers synchronously and never
waits for the event bus. For every tool call we:

  1. save a tool_invocations row (status 'requested') + `tool.requested` event
     in ONE transaction, BEFORE anything runs. A duplicate provider tool call id
     (Vapi retried the webhook) stops here and gets the stored answer back.
  2. AUTHORIZE: the tenant must be allowed to use the tool
     (tenant_tool_permissions) and the call's agent config must enable it.
     Denied -> row 'failed' with error "not_authorized" + `tool.failed`.
  3. run the tool, never longer than TOOL_TIMEOUT_SECONDS. The tool receives
     the tenant id (from our calls row) and the tool_invocation_id, which side
     effect tools use as an idempotency key.
  4. update the row (succeeded / failed) + `tool.succeeded` / `tool.failed`
     in ONE transaction.
  5. return the live result directly to Vapi.

One webhook may carry several tool calls. They run at the same time, a few at once, and share
one time budget, so the whole answer reaches Vapi before Vapi stops waiting.

The `call` dict is our calls row (it carries the trusted tenant_id).
"""

import asyncio
import json
import time
from dataclasses import dataclass
from uuid import UUID

from services.api_service.tools import repository
from services.api_service.tools.authorization import NOT_AUTHORIZED_ERROR, ToolAuthorizer
from services.api_service.tools.base_tool import ToolContext
from services.api_service.tools.metrics import (
    TOOL_AUTHORIZATION_DENIED_TOTAL,
    TOOL_CALL_SECONDS,
    TOOL_CALLS_TOTAL,
)
from services.api_service.tools.registry import ToolRegistry
from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer
from shared.voice.tool_catalog import PRIVATE_RESULT, PRIVATE_RESULT_TOOL_NAMES

TOOL_TIMEOUT_SECONDS = 8.0
# Vapi waits 20 seconds for the whole webhook (its default); keep some of it for our database work.
WEBHOOK_BUDGET_SECONDS = 15.0
# The API has 10 database connections for ALL live calls, so one webhook must not use them all.
MAX_PARALLEL_TOOL_CALLS = 4
NO_TIME_LEFT_MESSAGE = "There was no time left to run this tool. Please try it again."

logger = get_logger(__name__)
tracer = get_tracer(__name__)


@dataclass
class ToolCallRequest:
    """One tool call from the provider, already cleaned up by the webhook normalizer."""

    provider_tool_call_id: str
    tool_name: str
    arguments: dict
    retry_failed: bool = False  # run again when an earlier try with this id failed


@dataclass
class ToolExecutionResult:
    """What happened when a tool ran: a result, or an error message + outcome label."""

    result: dict | None
    error_message: str | None
    outcome: str  # succeeded | failed | timed_out


def success_response(provider_tool_call_id: str, result: dict) -> dict:
    # Vapi wants the result as a STRING, so we turn the dict into JSON text.
    return {"toolCallId": provider_tool_call_id, "result": json.dumps(result, default=str)}


def error_response(provider_tool_call_id: str, error_message: str) -> dict:
    return {"toolCallId": provider_tool_call_id, "error": error_message}


def result_for_event(tool_name: str, result: dict) -> dict:
    """
    Events are copied into the stream, the audit log and metrics, where nobody can delete one
    customer's text again. So e-mail and memory text stays in tool_invocations, which
    retention_cleanup empties after a day.
    """
    return PRIVATE_RESULT if tool_name in PRIVATE_RESULT_TOOL_NAMES else result


def _to_uuid(value) -> UUID | None:
    if value is None or isinstance(value, UUID):
        return value
    return UUID(str(value))


class ToolGateway:
    """Authorize, execute, and record tool calls while the caller waits for a result."""

    def __init__(self, database: Database, registry: ToolRegistry, settings: Settings):
        self.database = database
        self.registry = registry
        self.settings = settings
        self.authorizer = ToolAuthorizer(database)

    async def run_tool_calls(self, call: dict, requests: list[ToolCallRequest]) -> list[dict]:
        """Run the tool calls of one webhook at the same time; answers are in request order."""
        deadline = time.monotonic() + WEBHOOK_BUDGET_SECONDS
        free_slots = asyncio.Semaphore(MAX_PARALLEL_TOOL_CALLS)

        async def run_in_slot(request: ToolCallRequest) -> dict:
            async with free_slots:
                return await self.run_tool_call(call, request, deadline)

        # The same id twice in one webhook is one tool call: run it once, answer it twice.
        unique_requests: dict[str, ToolCallRequest] = {}
        for request in requests:
            if request.provider_tool_call_id in unique_requests:
                TOOL_CALLS_TOTAL.labels(tool_name=request.tool_name, outcome="duplicate").inc()
            else:
                unique_requests[request.provider_tool_call_id] = request

        # return_exceptions: let every tool finish and record its result before we report a failure.
        answers = await asyncio.gather(
            *(run_in_slot(request) for request in unique_requests.values()), return_exceptions=True
        )
        for answer in answers:
            if isinstance(answer, BaseException):
                raise answer
        answers_by_id = dict(zip(unique_requests, answers))
        return [answers_by_id[request.provider_tool_call_id] for request in requests]

    async def run_tool_call(
        self, call: dict, request: ToolCallRequest, deadline: float | None = None
    ) -> dict:
        """Run one tool call. `deadline` (time.monotonic) can only shorten the normal tool timeout."""
        tenant_id = _to_uuid(call["tenant_id"])
        with tracer.start_as_current_span(f"tool {request.tool_name}") as span:
            span.set_attribute("tool.name", request.tool_name)
            span.set_attribute("tool.provider_tool_call_id", request.provider_tool_call_id)
            span.set_attribute("call.id", str(call["id"]))
            span.set_attribute("tenant.id", str(tenant_id))

            # 1. Capture the request BEFORE doing anything else.
            invocation_id = await self._save_requested(call, request)
            if invocation_id is None:
                # Same tool call arrived twice: answer with what we stored the first time.
                TOOL_CALLS_TOTAL.labels(tool_name=request.tool_name, outcome="duplicate").inc()
                span.set_attribute("tool.outcome", "duplicate")
                return await self.stored_response(request.provider_tool_call_id, tenant_id)
            span.set_attribute("tool.invocation_id", str(invocation_id))

            # 2. Authorize.
            decision = await self.authorizer.authorize(
                tenant_id, _to_uuid(call.get("agent_config_id")), request.tool_name
            )
            if not decision.allowed:
                await self._save_failed(call, invocation_id, request, NOT_AUTHORIZED_ERROR, 0)
                TOOL_AUTHORIZATION_DENIED_TOTAL.labels(
                    tool_name=request.tool_name, reason=decision.reason
                ).inc()
                TOOL_CALLS_TOTAL.labels(tool_name=request.tool_name, outcome="denied").inc()
                span.set_attribute("tool.outcome", "denied")
                span.set_attribute("tool.denied_reason", decision.reason)
                logger.warning(
                    "Tool call not authorized",
                    extra={
                        "tool_name": request.tool_name,
                        "tenant_id": str(tenant_id),
                        "reason": decision.reason,
                    },
                )
                return error_response(request.provider_tool_call_id, NOT_AUTHORIZED_ERROR)

            # 3. Execute (with a timeout).
            started = time.perf_counter()
            execution = await self._execute(call, invocation_id, request, deadline)
            duration_seconds = time.perf_counter() - started
            duration_ms = int(duration_seconds * 1000)

            TOOL_CALL_SECONDS.labels(tool_name=request.tool_name, outcome=execution.outcome).observe(
                duration_seconds
            )
            TOOL_CALLS_TOTAL.labels(tool_name=request.tool_name, outcome=execution.outcome).inc()
            span.set_attribute("tool.duration_ms", duration_ms)
            span.set_attribute("tool.outcome", execution.outcome)

            # 4. Record the outcome. 5. Answer Vapi directly.
            if execution.error_message is None:
                await self._save_succeeded(call, invocation_id, request, execution.result, duration_ms)
                return success_response(request.provider_tool_call_id, execution.result)

            await self._save_failed(call, invocation_id, request, execution.error_message, duration_ms)
            return error_response(request.provider_tool_call_id, execution.error_message)

    async def stored_response(self, provider_tool_call_id: str, tenant_id: UUID | str | None = None) -> dict:
        """Build the answer for a duplicate tool call from the tool_invocations table (same tenant only)."""
        row = None
        if tenant_id is not None:
            row = await repository.get_tool_invocation_by_provider_id(
                self.database, _to_uuid(tenant_id), provider_tool_call_id
            )
        if row is None or row["status"] == "requested":
            return error_response(provider_tool_call_id, "This tool call is still being processed")
        if row["status"] == "succeeded":
            return success_response(provider_tool_call_id, row["result"])
        return error_response(provider_tool_call_id, row["error_message"] or "Tool failed")

    # ------------------------------------------------------------------
    # Small helpers (one job each)
    # ------------------------------------------------------------------

    async def _execute(
        self, call: dict, invocation_id: UUID, request: ToolCallRequest, deadline: float | None
    ) -> ToolExecutionResult:
        """Run the tool. Never raises: every problem becomes an error message for the agent."""
        tool = self.registry.get(request.tool_name)
        if tool is None:
            return ToolExecutionResult(None, f"Unknown tool '{request.tool_name}'", "failed")

        timeout_seconds = TOOL_TIMEOUT_SECONDS
        if deadline is not None:
            timeout_seconds = min(timeout_seconds, deadline - time.monotonic())
        if timeout_seconds <= 0:
            return ToolExecutionResult(None, NO_TIME_LEFT_MESSAGE, "timed_out")

        context = ToolContext(
            database=self.database,
            settings=self.settings,
            tenant_id=_to_uuid(call["tenant_id"]),
            call_id=_to_uuid(call["id"]),
            customer_id=_to_uuid(call.get("customer_id")),
            agent_config_id=_to_uuid(call.get("agent_config_id")),
            correlation_id=str(call["id"]),
            tool_invocation_id=invocation_id,
        )
        try:
            result = await asyncio.wait_for(tool.run(context, request.arguments), timeout=timeout_seconds)
            return ToolExecutionResult(result, None, "succeeded")
        except asyncio.TimeoutError:
            return ToolExecutionResult(
                None, f"Tool timed out after {timeout_seconds:.0f} seconds", "timed_out"
            )
        except ValueError as error:
            # Bad arguments from the LLM - the message is safe to show to the agent.
            return ToolExecutionResult(None, str(error), "failed")
        except Exception:
            # Unexpected bug: log the details, but do not leak internals to the provider.
            logger.exception(
                "Tool crashed", extra={"tool_name": request.tool_name, "call_id": str(call["id"])}
            )
            return ToolExecutionResult(None, "The tool failed because of an internal error", "failed")

    def _new_event(self, call: dict, event_type: str, invocation_id: UUID, payload: dict) -> DomainEvent:
        return DomainEvent(
            event_type=event_type,
            source_service=self.settings.service_name,
            tenant_id=str(call["tenant_id"]),
            call_id=str(call["id"]),
            tool_invocation_id=str(invocation_id),
            correlation_id=str(call["id"]),
            payload=payload,
        )

    async def _save_requested(self, call: dict, request: ToolCallRequest) -> UUID | None:
        async with self.database.transaction() as connection:
            row = await repository.insert_tool_invocation(
                connection,
                _to_uuid(call["tenant_id"]),
                _to_uuid(call["id"]),
                request.provider_tool_call_id,
                request.tool_name,
                request.arguments,
            )
            if row is None:
                if not request.retry_failed:
                    return None
                # No second tool.requested: it is still the same request.
                return await repository.reopen_failed_invocation(
                    connection, _to_uuid(call["tenant_id"]), request.provider_tool_call_id
                )
            event = self._new_event(
                call,
                EventType.TOOL_REQUESTED,
                row["id"],
                {
                    "tool_name": request.tool_name,
                    "arguments": request.arguments,
                    "provider_tool_call_id": request.provider_tool_call_id,
                },
            )
            await save_event_to_outbox(connection, event)
            return row["id"]

    async def _save_succeeded(
        self, call: dict, invocation_id: UUID, request: ToolCallRequest, result: dict, duration_ms: int
    ) -> None:
        async with self.database.transaction() as connection:
            was_finished_now = await repository.mark_tool_succeeded(
                connection, _to_uuid(call["tenant_id"]), invocation_id, result
            )
            if not was_finished_now:
                # The stuck-tool sweep already closed this row; one end event is enough.
                logger.warning(
                    "tool row already finished, not emitting again",
                    extra={"invocation_id": str(invocation_id)},
                )
                return
            event = self._new_event(
                call,
                EventType.TOOL_SUCCEEDED,
                invocation_id,
                {
                    "tool_name": request.tool_name,
                    "result": result_for_event(request.tool_name, result),
                    "duration_ms": duration_ms,
                },
            )
            await save_event_to_outbox(connection, event)

    async def _save_failed(
        self, call: dict, invocation_id: UUID, request: ToolCallRequest, error_message: str, duration_ms: int
    ) -> None:
        async with self.database.transaction() as connection:
            was_finished_now = await repository.mark_tool_failed(
                connection, _to_uuid(call["tenant_id"]), invocation_id, error_message
            )
            if not was_finished_now:
                # The stuck-tool sweep already closed this row; one end event is enough.
                logger.warning(
                    "tool row already finished, not emitting again",
                    extra={"invocation_id": str(invocation_id)},
                )
                return
            event = self._new_event(
                call,
                EventType.TOOL_FAILED,
                invocation_id,
                {
                    "tool_name": request.tool_name,
                    "error": error_message,
                    "duration_ms": duration_ms,
                },
            )
            await save_event_to_outbox(connection, event)
