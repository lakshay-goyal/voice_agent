"""Prove corrupt HTTP content keeps typed LLM errors, retry policy and metrics; no Docker needed."""

import asyncio
import logging
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from prometheus_client import REGISTRY

from shared.llm import LlmResponseError, LlmUnavailableError
from shared.llm.anthropic_client import AnthropicLlmClient

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}
PRIVATE_BODY = b"REPLY-MARKER invalid compressed bytes"


class CorruptBody(httpx.AsyncByteStream):
    """Defer corrupt gzip decoding until the adapter consumes the response."""

    async def __aiter__(self):
        yield PRIVATE_BODY


class FakeEncodedResponseServer:
    """Expose the requests and statuses the provider receives across attempts."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def handle(self, request):
        self.requests.append(request)
        return self.responses.pop(0)

    def client(self):
        return AnthropicLlmClient(
            base_url="http://llm.test",
            api_key="secret-key",
            model="claude-test",
            timeout_seconds=1,
            retry_base_seconds=0,
            transport=httpx.MockTransport(self.handle),
        )


def corrupted_response(status, **headers):
    return httpx.Response(status, headers={"content-encoding": "gzip", **headers}, stream=CorruptBody())


def metric(outcome):
    return REGISTRY.get_sample_value("llm_requests_total", {"provider": "anthropic", "outcome": outcome}) or 0


def complete(client):
    return asyncio.run(client.complete_json("SYSTEM-MARKER", "USER-MARKER", SCHEMA, 10))


def test_corrupt_success_is_a_safe_invalid_reply_and_counts_one_attempt(caplog):
    server = FakeEncodedResponseServer([corrupted_response(200)])
    before = metric("invalid_reply")
    caplog.set_level(logging.DEBUG)
    with pytest.raises(LlmResponseError) as error:
        complete(server.client())
    assert len(server.requests) == 1
    assert metric("invalid_reply") == before + 1
    for marker in ["REPLY-MARKER", "SYSTEM-MARKER", "USER-MARKER", "secret-key"]:
        assert marker not in str(error.value)
        assert all(marker not in str(record.__dict__) for record in caplog.records)


def test_corrupt_auth_error_still_fails_fast_and_counts_authentication():
    server = FakeEncodedResponseServer([corrupted_response(401, **{"x-should-retry": "true"})])
    before = metric("auth_error")
    with pytest.raises(LlmUnavailableError, match="LLM_API_KEY"):
        complete(server.client())
    assert len(server.requests) == 1
    assert metric("auth_error") == before + 1


def test_corrupt_transient_error_retries_using_status_and_recovers():
    server = FakeEncodedResponseServer(
        [
            corrupted_response(503),
            httpx.Response(
                200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": "{}"}]}
            ),
        ]
    )
    before_retry, before_ok = metric("retry"), metric("ok")
    assert complete(server.client()) == {}
    assert len(server.requests) == 2
    assert metric("retry") == before_retry + 1
    assert metric("ok") == before_ok + 1


class TimeoutBody(httpx.AsyncByteStream):
    """Expose an unreadable body after authentication headers have arrived."""

    async def __aiter__(self):
        raise httpx.ReadTimeout("PRIVATE unreadable auth body")
        yield b""


def test_authentication_headers_fail_fast_without_reading_timeout_body():
    server = FakeEncodedResponseServer(
        [
            httpx.Response(401, headers={"x-should-retry": "true"}, stream=TimeoutBody()),
        ]
    )
    before = metric("auth_error")
    with pytest.raises(LlmUnavailableError, match="LLM_API_KEY"):
        complete(server.client())
    assert len(server.requests) == 1
    assert metric("auth_error") == before + 1


@pytest.mark.parametrize("status,headers", [(404, {}), (503, {"x-should-retry": "false"})])
def test_permanent_error_headers_override_timeout_body(status, headers):
    server = FakeEncodedResponseServer([httpx.Response(status, headers=headers, stream=TimeoutBody())])
    before = metric("client_error")
    with pytest.raises(LlmUnavailableError):
        complete(server.client())
    assert len(server.requests) == 1
    assert metric("client_error") == before + 1


def test_success_headers_with_timeout_body_remain_retryable():
    server = FakeEncodedResponseServer(
        [
            httpx.Response(200, stream=TimeoutBody()),
            httpx.Response(
                200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": "{}"}]}
            ),
        ]
    )
    before = metric("retry")
    assert complete(server.client()) == {}
    assert len(server.requests) == 2
    assert metric("retry") == before + 1
