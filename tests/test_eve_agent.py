"""The Eve HTTP client: success from a real recorded stream, reconnects, deadline and failures. No Docker needed."""

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import jwt
import pytest

from shared.config import Settings
from shared.context_agent import ContextAgentUnavailableError, ContextQuestion
from shared.context_agent.eve_agent import ANSWER_SCHEMA, EveContextAgent
from shared.security.context_tokens import CallScope, read_mcp_token

FIXTURES = Path(__file__).resolve().parents[1] / "context_agent/test/fixtures"
CREATED = json.loads((FIXTURES / "create-session-response.json").read_text())
SESSION_ID = CREATED["sessionId"]
RECORDED_STREAM = (FIXTURES / "session-stream.ndjson").read_bytes()
STREAM_HEADERS = {"x-eve-stream-version": "27"}
QUESTION = ContextQuestion(uuid4(), uuid4(), "Can I get my SECRET-QUESTION refunded?")


def make_settings(**changes) -> Settings:
    values = {
        "context_agent_url": "http://eve.test/",
        "context_agent_secret": "agent-secret-with-at-least-32-characters",
        "mcp_token_secret": "mcp-secret-with-at-least-32-characters!!",
    }
    return Settings(_env_file=None, **{**values, **changes})


class FakeEve:
    """Answers like the Eve routes. Each entry of `streams` serves one GET; "hang" never ends."""

    def __init__(self, streams=(RECORDED_STREAM,), create=None, headers=STREAM_HEADERS):
        self.streams = list(streams)
        self.create = create or httpx.Response(202, json=CREATED)
        self.headers = headers
        self.requests: list[httpx.Request] = []
        self.cancel_hangs = False

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/eve/v1/session":
            if isinstance(self.create, Exception):
                raise self.create
            return self.create
        if request.url.path == f"/eve/v1/session/{SESSION_ID}/cancel":
            if self.cancel_hangs:
                await asyncio.sleep(60)
            return httpx.Response(202, json={"ok": True})
        assert request.url.path == f"/eve/v1/session/{SESSION_ID}/stream"
        stream = self.streams.pop(0)
        if isinstance(stream, (Exception, httpx.Response)):
            if isinstance(stream, Exception):
                raise stream
            return stream
        return httpx.Response(200, headers=self.headers, content=self._body(stream))

    @staticmethod
    async def _body(stream):
        if stream == "hang":
            while True:
                yield b'{"$eve":"heartbeat"}\n'
                await asyncio.sleep(0.02)
        yield stream

    def paths(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]


def ask(eve, deadline_seconds=2.0, wait_after=0.0, **settings):
    """Ask one question; wait_after gives the background cancel request time to arrive."""

    async def run():
        agent = EveContextAgent(make_settings(**settings), transport=httpx.MockTransport(eve))
        try:
            return await agent.ask(QUESTION, deadline_seconds)
        finally:
            await asyncio.sleep(wait_after)

    return asyncio.run(run())


def test_question_is_answered_from_a_real_recorded_turn():
    eve = FakeEve()
    answer = ask(eve)
    assert answer.answered is True
    assert answer.sources == ("Refund policy", "order A-1001")
    assert json.loads(eve.requests[0].content) == {
        "message": QUESTION.question,
        "outputSchema": ANSWER_SCHEMA,
    }
    assert eve.paths() == ["session", "stream"]  # a finished turn is not cancelled


def test_request_carries_a_short_lived_token_for_exactly_this_call():
    eve = FakeEve()
    ask(eve, deadline_seconds=5)
    settings = make_settings()
    token = eve.requests[0].headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, settings.context_agent_secret, algorithms=["HS256"], audience="context-agent")
    assert (claims["sub"], claims["tenant_id"]) == (str(QUESTION.call_id), str(QUESTION.tenant_id))
    assert claims["exp"] <= time.time() + 6
    assert read_mcp_token(settings, claims["mcp_token"]) == CallScope(QUESTION.tenant_id, QUESTION.call_id)


def test_ended_lease_continues_from_the_next_stored_line():
    lines = RECORDED_STREAM.splitlines(keepends=True)
    first_part = b"".join(lines[:5]) + b'{"$eve":"stream.lease-ended"}\n'
    eve = FakeEve(streams=[first_part, b"".join(lines[5:])])
    assert ask(eve).answered is True
    starts = [request.url.params["startIndex"] for request in eve.requests[1:]]
    assert starts == ["0", "4"]  # one of the five lines was a heartbeat


def test_stream_that_is_not_ready_yet_is_opened_again():
    eve = FakeEve(streams=[httpx.Response(404), RECORDED_STREAM])
    assert ask(eve).answered is True


@pytest.mark.parametrize("cancel_hangs", [False, True])
def test_deadline_covers_the_stream_and_cancels_the_turn_without_delay(cancel_hangs):
    eve = FakeEve(streams=["hang"])
    eve.cancel_hangs = cancel_hangs

    async def run():
        agent = EveContextAgent(make_settings(), transport=httpx.MockTransport(eve))
        started = time.perf_counter()
        with pytest.raises(ContextAgentUnavailableError):
            await agent.ask(QUESTION, 0.3)
        duration = time.perf_counter() - started
        await asyncio.sleep(0.05)
        return duration

    assert asyncio.run(run()) < 0.5
    assert eve.paths()[-1] == "cancel"
    # The same token: it is still valid, because we stop waiting before it expires.
    assert eve.requests[-1].headers["authorization"] == eve.requests[0].headers["authorization"]


def test_turn_is_cancelled_when_our_own_caller_gives_up():
    eve = FakeEve(streams=["hang"])

    async def run():
        agent = EveContextAgent(make_settings(), transport=httpx.MockTransport(eve))
        task = asyncio.create_task(agent.ask(QUESTION, 5))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert eve.paths()[-1] == "cancel"


@pytest.mark.parametrize(
    "eve",
    [
        FakeEve(create=httpx.Response(401, json={"ok": False})),
        FakeEve(create=httpx.Response(307, headers={"location": "http://elsewhere.test"})),
        FakeEve(create=httpx.Response(500)),
        FakeEve(create=httpx.Response(202, text="<html>")),
        FakeEve(create=httpx.Response(202, json=["no session"])),
        FakeEve(create=httpx.Response(202, json={"sessionId": "../../admin"})),
        FakeEve(create=httpx.ConnectError("SECRET-HOST refused")),
        FakeEve(streams=[httpx.Response(409)]),
        FakeEve(streams=[httpx.Response(503)] * 4),
        FakeEve(streams=[httpx.ReadError("connection reset")]),
        FakeEve(streams=[b"not json\n"]),
        FakeEve(streams=[b'{"$eve":"stream.ended"}\n']),
        FakeEve(headers={"x-eve-stream-version": "28"}),
        FakeEve(headers={}),
    ],
    ids=[
        "create-401",
        "create-redirect",
        "create-500",
        "create-html",
        "create-list",
        "create-unsafe-id",
        "no-connection",
        "stream-409",
        "stream-never-ready",
        "stream-reset",
        "stream-garbage",
        "stream-without-turn",
        "newer-stream-version",
        "no-stream-version",
    ],
)
def test_every_failure_is_the_same_error_without_private_text(eve, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(ContextAgentUnavailableError) as failure:
        ask(eve)
    token = eve.requests[0].headers["authorization"].removeprefix("Bearer ")
    logged = str(failure.value) + " ".join(str(vars(record)) for record in caplog.records)
    for private_text in ("SECRET-QUESTION", "SECRET-HOST", token):
        assert private_text not in logged


@pytest.mark.parametrize(
    "settings",
    [
        {"context_agent_url": " "},
        {"context_agent_url": "eve.test"},
        {"context_agent_url": "http://[bad"},
        {"context_agent_secret": ""},
        {"mcp_token_secret": ""},
    ],
)
def test_misconfiguration_is_unavailable_and_sends_nothing(settings):
    eve = FakeEve()

    async def run():
        # No fake transport for the URL cases: httpx itself has to reject them.
        transport = None if "context_agent_url" in settings else httpx.MockTransport(eve)
        with pytest.raises(ContextAgentUnavailableError):
            await EveContextAgent(make_settings(**settings), transport=transport).ask(QUESTION, 1)

    asyncio.run(run())
    assert eve.requests == []
