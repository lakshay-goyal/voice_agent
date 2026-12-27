"""
Asks the Eve agent (context_agent/, on Vercel) one question over its HTTP session API.

    POST /eve/v1/session               message + outputSchema -> sessionId
    GET  /eve/v1/session/{id}/stream   NDJSON until the turn settles
    POST /eve/v1/session/{id}/cancel   when we stop waiting before that

One deadline covers all of it, because a caller is waiting on the phone. Every
problem becomes ContextAgentUnavailableError, so the tool has ONE thing to
handle. Tokens, questions and answers never reach logs, spans or error messages.
"""

import asyncio
import re
import time

import httpx

from shared.config import Settings
from shared.context_agent.base import (
    ContextAgent,
    ContextAgentUnavailableError,
    ContextAnswer,
    ContextQuestion,
)
from shared.context_agent.eve_stream import EVE_STREAM_VERSION, EveTurnReader, split_lines
from shared.context_agent.metrics import CONTEXT_AGENT_QUESTIONS_TOTAL, CONTEXT_AGENT_SECONDS
from shared.security.context_tokens import CallScope, create_agent_token
from shared.telemetry import get_logger, get_tracer

SESSION_PATH = "/eve/v1/session"
STREAM_VERSION_HEADER = "x-eve-stream-version"
# We stop waiting a little before the tokens expire, so the cancel request is still accepted.
WAIT_SHARE_OF_DEADLINE = 0.95
CANCEL_TIMEOUT_SECONDS = 2.0
# Right after the create request the stream can be missing for a moment.
STREAM_NOT_READY_STATUSES = (404, 425, 503)
MAX_STREAM_OPEN_ATTEMPTS = 4
RECONNECT_PAUSE_SECONDS = 0.1
SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")  # it becomes part of a URL

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answered": {
            "type": "boolean",
            "description": "true only when the tool results contain the answer",
        },
        "answer": {
            "type": "string",
            "description": "One to three short spoken sentences, only from tool results. "
            "When answered is false: what could not be found.",
        },
        "sources": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Policy titles, order ids, or dates of e-mails and memories that were used",
        },
        "actions": {
            "type": "array",
            "items": {"type": "string"},
            "description": "What was done, for example an e-mail that was queued; empty when nothing",
        },
    },
    "required": ["answered", "answer", "sources", "actions"],
    "additionalProperties": False,
}

logger = get_logger(__name__)
tracer = get_tracer(__name__)

# asyncio keeps only weak references to tasks, so a running cancel request is kept here.
_running_cancels: set[asyncio.Task] = set()


class EveContextAgent(ContextAgent):
    """One Eve session per question; tests hand in an httpx transport instead of a network."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.base_url = settings.context_agent_url.strip().rstrip("/")
        self.transport = transport

    async def ask(self, question: ContextQuestion, deadline_seconds: float) -> ContextAnswer:
        started = time.perf_counter()
        outcome = "cancelled"  # stays when our own caller gives up (asyncio.CancelledError)
        # record_exception=False: an HTTP exception text can quote a URL or a body.
        with tracer.start_as_current_span("context_agent.ask", record_exception=False) as span:
            span.set_attribute("tenant.id", str(question.tenant_id))
            span.set_attribute("call.id", str(question.call_id))
            try:
                async with asyncio.timeout(deadline_seconds * WAIT_SHARE_OF_DEADLINE):
                    answer = await self._ask_eve(question, deadline_seconds)
                outcome = "answered" if answer.answered else "not_answered"
                return answer
            except TimeoutError:
                outcome = "timed_out"
                raise ContextAgentUnavailableError("The agent did not answer in time") from None
            except ContextAgentUnavailableError as error:
                outcome = "unavailable"
                logger.warning(
                    "Context agent unavailable",
                    extra={"call_id": str(question.call_id), "reason": str(error)},
                )
                raise
            except Exception as error:  # noqa: BLE001 - the live call must only ever see one error type
                outcome = "unavailable"
                logger.warning(
                    "Context agent request failed",
                    extra={"call_id": str(question.call_id), "error_type": type(error).__name__},
                )
                raise ContextAgentUnavailableError("The agent could not be reached") from None
            finally:
                span.set_attribute("context_agent.outcome", outcome)
                CONTEXT_AGENT_QUESTIONS_TOTAL.labels(outcome=outcome).inc()
                CONTEXT_AGENT_SECONDS.labels(outcome=outcome).observe(time.perf_counter() - started)

    async def _ask_eve(self, question: ContextQuestion, deadline_seconds: float) -> ContextAnswer:
        headers = self._create_headers(question, deadline_seconds)
        reader = EveTurnReader()
        async with self._create_client(headers, deadline_seconds) as client:
            session_id = await self._start_session(client, question.question)
            try:
                await self._read_stream(client, session_id, reader)
                while not reader.is_finished:
                    # The lease ended or the host closed the connection; the turn is still running.
                    await asyncio.sleep(RECONNECT_PAUSE_SECONDS)
                    await self._read_stream(client, session_id, reader)
            finally:
                if reader.turn_outcome is None:
                    # Timeout, broken stream or our caller gave up: the turn may still be running.
                    self._cancel_in_background(session_id, headers)
        return reader.read_answer()

    def _create_client(self, headers: dict, timeout_seconds: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url, headers=headers, timeout=timeout_seconds, transport=self.transport
        )

    def _create_headers(self, question: ContextQuestion, deadline_seconds: float) -> dict:
        if not self.base_url or not self.settings.context_agent_secret or not self.settings.mcp_token_secret:
            raise ContextAgentUnavailableError("The agent's URL or a token secret is not configured")
        scope = CallScope(tenant_id=question.tenant_id, call_id=question.call_id)
        token = create_agent_token(self.settings, scope, lifetime_seconds=deadline_seconds)
        return {"Authorization": f"Bearer {token}"}

    async def _start_session(self, client: httpx.AsyncClient, message: str) -> str:
        response = await client.post(SESSION_PATH, json={"message": message, "outputSchema": ANSWER_SCHEMA})
        if not response.is_success:
            raise ContextAgentUnavailableError(f"The agent refused the question: HTTP {response.status_code}")
        body = response.json()
        session_id = body.get("sessionId") if isinstance(body, dict) else None
        if not isinstance(session_id, str) or not SAFE_SESSION_ID.fullmatch(session_id):
            raise ContextAgentUnavailableError("The agent did not return a session id")
        return session_id

    async def _read_stream(self, client: httpx.AsyncClient, session_id: str, reader: EveTurnReader) -> None:
        """Read one connection until the turn is finished or the connection ends."""
        for attempt in range(1, MAX_STREAM_OPEN_ATTEMPTS + 1):
            async with client.stream(
                "GET", f"{SESSION_PATH}/{session_id}/stream", params={"startIndex": reader.next_line}
            ) as response:
                if response.is_success:
                    await self._read_response(response, reader)
                    return
                is_not_ready = response.status_code in STREAM_NOT_READY_STATUSES
                if not is_not_ready or attempt == MAX_STREAM_OPEN_ATTEMPTS:
                    raise ContextAgentUnavailableError(
                        f"The agent's stream answered HTTP {response.status_code}"
                    )
            await asyncio.sleep(RECONNECT_PAUSE_SECONDS * attempt)

    async def _read_response(self, response: httpx.Response, reader: EveTurnReader) -> None:
        if response.headers.get(STREAM_VERSION_HEADER) != EVE_STREAM_VERSION:
            raise ContextAgentUnavailableError("The agent uses an unknown stream version")
        async for line in split_lines(response.aiter_bytes()):
            reader.read_line(line)
            if reader.is_finished:
                return

    # ------------------------------------------------------------------
    # Cancel: best effort, and never on the caller's time
    # ------------------------------------------------------------------

    def _cancel_in_background(self, session_id: str, headers: dict) -> None:
        task = asyncio.create_task(self._cancel_session(session_id, headers))
        _running_cancels.add(task)
        task.add_done_callback(_running_cancels.discard)

    async def _cancel_session(self, session_id: str, headers: dict) -> None:
        """Stop the turn so it costs nothing more. If this fails, its tokens expire anyway."""
        try:
            async with self._create_client(headers, CANCEL_TIMEOUT_SECONDS) as client:
                await client.post(f"{SESSION_PATH}/{session_id}/cancel")
        except httpx.HTTPError as error:
            logger.info("Could not cancel the agent's turn", extra={"error_type": type(error).__name__})
