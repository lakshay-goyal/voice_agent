"""Exercise the shared/llm package (interface and six modules); no Docker or network needed."""

import asyncio
import copy
import json
import logging
import os
import time

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from prometheus_client import REGISTRY

from shared.config import Settings

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string"},
        "resolution_status": {"type": "string", "enum": ["resolved", "unresolved"]},
        "needs_callback": {"type": "boolean"},
    },
    "required": ["intent", "resolution_status", "needs_callback"],
    "additionalProperties": False,
}
REPLY = {"intent": "refund", "resolution_status": "unresolved", "needs_callback": True}
DEFAULT = {"intent": "fake intent", "resolution_status": "resolved", "needs_callback": False}


def object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def answer(value=REPLY, stop="end_turn"):
    return httpx.Response(
        200, json={"stop_reason": stop, "content": [{"type": "text", "text": json.dumps(value)}]}
    )


class FakeAnthropicServer:
    def __init__(self, replies=None, handler=None):
        self.replies = list(replies or [answer()])
        self.requests = []
        self.handler = handler

    async def handle(self, request):
        self.requests.append(request)
        if self.handler:
            return await self.handler(request)
        response = self.replies.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def client(self, **options):
        from shared.llm.anthropic_client import AnthropicLlmClient

        return AnthropicLlmClient(
            **{
                "base_url": "http://llm.test/",
                "api_key": "secret-key",
                "model": "claude-x",
                "timeout_seconds": 15.0,
                "retry_base_seconds": 0.0,
                "transport": httpx.MockTransport(self.handle),
                **options,
            }
        )


def complete(client, schema=SCHEMA, system="system", user="user", max_tokens=100):
    return asyncio.run(client.complete_json(system, user, schema, max_tokens))


def test_tp01_package_contract_is_abstract():
    import shared.llm as package

    for name in ["LlmClient", "LlmUnavailableError", "LlmResponseError", "create_llm_client"]:
        assert getattr(package, name)
    with pytest.raises(TypeError):
        package.LlmClient()


def clear_settings(monkeypatch):
    for name in ["PROVIDER", "MODEL", "API_KEY", "BASE_URL", "TIMEOUT_SECONDS"]:
        monkeypatch.delenv("LLM_" + name, raising=False)


def test_tp02_settings_defaults_and_environment(monkeypatch):
    clear_settings(monkeypatch)
    names = ["llm_provider", "llm_model", "llm_api_key", "llm_base_url", "llm_timeout_seconds"]
    settings = Settings(_env_file=None)
    assert [getattr(settings, name) for name in names] == [
        "fake",
        "claude-haiku-5-5",
        "",
        "https://api.anthropic.com",
        15.0,
    ]
    values = ["anthropic", "claude-x", "k", "http://proxy", "3"]
    for name, value in zip(names, values):
        monkeypatch.setenv(name.upper(), value)
    assert [getattr(Settings(_env_file=None), name) for name in names] == values[:-1] + [3.0]


def test_tp03_factory_selects_offline_default_and_normalizes_vendor(monkeypatch):
    from shared.llm import create_llm_client
    from shared.llm.fake_client import FakeLlmClient
    from shared.llm.anthropic_client import AnthropicLlmClient

    clear_settings(monkeypatch)
    client = create_llm_client(Settings(_env_file=None))
    assert isinstance(client, FakeLlmClient)
    assert complete(client) == DEFAULT
    assert isinstance(create_llm_client(Settings(_env_file=None, llm_provider=" FaKe ")), FakeLlmClient)
    client = create_llm_client(
        Settings(
            _env_file=None,
            llm_provider=" Anthropic ",
            llm_api_key="secret-key",
            llm_base_url="http://llm.test/",
            llm_model="claude-x",
            llm_timeout_seconds=4,
        )
    )
    assert isinstance(client, AnthropicLlmClient)
    assert (client.messages_url, client.model, client.timeout_seconds) == (
        "http://llm.test/v1/messages",
        "claude-x",
        4.0,
    )


def test_tp04_factory_rejects_invalid_selection_safely():
    from shared.llm import create_llm_client

    for provider, key, expected in [("openai", "secret-key", "fake"), ("anthropic", "  ", "LLM_API_KEY")]:
        with pytest.raises(ValueError) as error:
            create_llm_client(Settings(_env_file=None, llm_provider=provider, llm_api_key=key))
        assert expected in str(error.value)
        assert "secret-key" not in str(error.value)
        if provider == "openai":
            assert "anthropic" in str(error.value)


BAD_SCHEMAS = [
    {**SCHEMA, "minLength": 1},
    object_schema({"x": {"type": "string", "minLength": 1}}),
    {"type": "array"},
    {"type": "object"},
    object_schema({"x": {"type": "object"}}),
    object_schema({"x": {"type": "array", "items": {"type": "object"}}}),
    {**SCHEMA, "additionalProperties": True},
    {**SCHEMA, "anyOf": []},
    {**SCHEMA, "$ref": "#"},
    object_schema({"x": {"type": "date"}}),
    object_schema({"x": {"type": ["string", "null"]}}),
    {**SCHEMA, "required": ["missing"]},
]


@pytest.mark.parametrize(
    "schema,user,tokens", [(s, "user", 100) for s in BAD_SCHEMAS] + [(SCHEMA, "user", 0), (SCHEMA, "  ", 100)]
)
def test_tp05_invalid_request_never_reaches_network(schema, user, tokens):
    from shared.llm.fake_client import FakeLlmClient

    server = FakeAnthropicServer()
    for client in [FakeLlmClient(), server.client()]:
        with pytest.raises(ValueError):
            complete(client, schema, user=user, max_tokens=tokens)
    assert server.requests == []


def test_tp06_default_reply_covers_all_types_deterministically():
    from shared.llm.fake_client import FakeLlmClient, build_default_reply
    from shared.llm.schema_check import find_schema_errors

    assert build_default_reply(SCHEMA) == DEFAULT
    schema = object_schema(
        {
            "i": {"type": "integer"},
            "n": {"type": "number"},
            "z": {"type": "null"},
            "a": {"type": "array", "items": {"type": "string"}},
            "o": object_schema({"s": {"type": "string"}}),
        }
    )
    assert build_default_reply(schema) == {"i": 0, "n": 0.0, "z": None, "a": [], "o": {"s": "fake s"}}
    client = FakeLlmClient()
    assert complete(client, schema) == complete(client, schema, system="other", user="different")
    assert find_schema_errors(complete(client, schema), schema) == []


def test_tp07_scripted_replies_are_ordered_then_default():
    from shared.llm.fake_client import FakeLlmClient

    original = copy.deepcopy(REPLY)
    client = FakeLlmClient(scripted_replies=[original, DEFAULT])
    first = complete(client)
    assert first == REPLY
    first["intent"] = "mutated"
    assert original == REPLY
    assert complete(client) == DEFAULT
    assert complete(client) == DEFAULT


def test_tp08_invalid_script_is_consumed_and_fail_with_is_raised():
    from shared.llm import LlmResponseError, LlmUnavailableError
    from shared.llm.fake_client import FakeLlmClient

    client = FakeLlmClient(scripted_replies=[{**REPLY, "resolution_status": "maybe"}, REPLY])
    with pytest.raises(LlmResponseError):
        complete(client)
    assert complete(client) == REPLY
    with pytest.raises(LlmUnavailableError, match="down"):
        complete(FakeLlmClient(fail_with=LlmUnavailableError("down")))


@pytest.mark.parametrize(
    "value,schema,path",
    [
        ({**REPLY, "resolution_status": "PRIVATE"}, SCHEMA, "$.resolution_status"),
        ({**REPLY, "extra": "PRIVATE"}, SCHEMA, "$"),
        ({}, SCHEMA, "$.intent"),
        ({"x": True}, object_schema({"x": {"type": "integer"}}), "$.x"),
        ({"x": 1.5}, object_schema({"x": {"type": "integer"}}), "$.x"),
        ({"x": "PRIVATE"}, object_schema({"x": {"type": "boolean"}}), "$.x"),
    ],
)
def test_tp09_schema_errors_report_paths_without_values(value, schema, path):
    from shared.llm.schema_check import find_schema_errors

    errors = find_schema_errors(value, schema)
    assert any(path in error for error in errors)
    assert "PRIVATE" not in str(errors)


def test_tp10_wire_format_and_blank_system():
    server = FakeAnthropicServer([answer(), answer()])
    client = server.client()
    assert complete(client) == REPLY
    request = server.requests[0]
    assert request.method == "POST"
    assert str(request.url) == "http://llm.test/v1/messages"
    assert request.headers["x-api-key"] == "secret-key"
    assert request.headers["anthropic-version"] == "2026-10-21"
    assert request.headers["content-type"] == "application/json"
    body = json.loads(request.content)
    assert body == {
        "model": "claude-x",
        "max_tokens": 100,
        "system": "system",
        "messages": [{"role": "user", "content": "user"}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    }
    complete(client, system="  ")
    assert "system" not in json.loads(server.requests[1].content)


def test_tp11_thinking_blocks_are_skipped():
    body = answer().json()
    body["content"].insert(0, {"type": "thinking", "thinking": "ignored"})
    assert complete(FakeAnthropicServer([httpx.Response(200, json=body)]).client()) == REPLY


INVALID_ANSWERS = [
    answer(stop="refusal"),
    answer(stop="max_tokens"),
    answer(stop="pause_turn"),
    httpx.Response(200, json={"content": []}),
    httpx.Response(200, json={"stop_reason": "end_turn", "content": [{"type": "thinking"}]}),
    *[
        httpx.Response(200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]})
        for text in ["not json", "[1]"]
    ],
    answer({**REPLY, "resolution_status": "maybe"}),
    httpx.Response(200, text="<html>"),
]


@pytest.mark.parametrize("response", INVALID_ANSWERS)
def test_tp12_unusable_success_is_not_retried(response):
    from shared.llm import LlmResponseError

    server = FakeAnthropicServer([response])
    with pytest.raises(LlmResponseError):
        complete(server.client())
    assert len(server.requests) == 1


def test_tp13_overload_retries_but_refusal_stops():
    from shared.llm import LlmResponseError

    server = FakeAnthropicServer([httpx.Response(529), httpx.Response(503), answer()])
    assert complete(server.client()) == REPLY
    assert len(server.requests) == 3
    server = FakeAnthropicServer([httpx.Response(503), answer(stop="refusal")])
    with pytest.raises(LlmResponseError):
        complete(server.client())
    assert len(server.requests) == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(429, headers={"retry-after": "0"}),
        httpx.ConnectError("private"),
        httpx.Response(408),
        httpx.Response(409),
        httpx.Response(400, headers={"x-should-retry": "true"}),
    ],
)
def test_tp14_transient_failures_recover(failure):
    server = FakeAnthropicServer([failure, answer()])
    assert complete(server.client()) == REPLY
    assert len(server.requests) == 2


@pytest.mark.parametrize("attempts", [3, 5])
def test_tp15_timeouts_have_bounded_attempts(attempts):
    from shared.llm import LlmUnavailableError

    server = FakeAnthropicServer([httpx.ReadTimeout("private")] * attempts)
    with pytest.raises(LlmUnavailableError):
        complete(server.client(max_attempts=attempts))
    assert len(server.requests) == attempts


def test_tp15_total_attempt_deadline_cancels_slow_transport():
    from shared.llm import LlmUnavailableError

    async def slow(request):
        await asyncio.sleep(1)
        return answer()

    server = FakeAnthropicServer(handler=slow)
    started = time.monotonic()
    with pytest.raises(LlmUnavailableError):
        complete(server.client(timeout_seconds=0.05))
    assert len(server.requests) == 3
    assert time.monotonic() - started < 0.9


def test_tp16_retry_delay_math():
    client = FakeAnthropicServer().client(retry_base_seconds=0.5)
    assert [client.retry_delay_seconds(i, None) for i in [1, 2, 3]] == [0.5, 1.0, 2.0]
    assert client.retry_delay_seconds(1, "120") == 10.0
    assert client.retry_delay_seconds(1, "2") == 2.0
    assert client.retry_delay_seconds(2, "Wed, 21 Oct 2015 07:28:00 GMT") == 1.0


@pytest.mark.parametrize("status", [401, 403])
def test_tp17_authentication_failure_overrides_retry_header(status):
    from shared.llm import LlmUnavailableError

    server = FakeAnthropicServer([httpx.Response(status, headers={"x-should-retry": "true"})])
    with pytest.raises(LlmUnavailableError, match="LLM_API_KEY") as error:
        complete(server.client())
    assert "secret-key" not in str(error.value)
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "response",
    [
        *[httpx.Response(status) for status in [100, 201, 204, 302, 400, 402, 404, 413, 422]],
        *[
            httpx.Response(
                429,
                headers=headers,
                json={"error": {"details": {"error_code": "enforced_spend_limit_reached"}}},
            )
            for headers in [{}, {"x-should-retry": "true"}]
        ],
        httpx.Response(503, headers={"x-should-retry": "false"}),
    ],
)
def test_tp18_permanent_failures_are_not_retried(response):
    from shared.llm import LlmUnavailableError

    server = FakeAnthropicServer([response])
    with pytest.raises(LlmUnavailableError):
        complete(server.client())
    assert len(server.requests) == 1


@pytest.mark.parametrize("timeout", [15.0, 2.0])
def test_tp19_httpx_timeouts_cover_each_phase(timeout):
    server = FakeAnthropicServer()
    complete(server.client(timeout_seconds=timeout))
    assert server.requests[0].extensions["timeout"] == dict.fromkeys(
        ["connect", "read", "write", "pool"], timeout
    )


def test_tp20_logs_and_exceptions_never_include_content(caplog):
    from shared.llm import LlmResponseError, LlmUnavailableError

    markers = ["SYSTEM-MARKER-+15550000001", "USER-MARKER-alice@example.com", "REPLY-MARKER", "secret-key"]
    caplog.set_level(logging.DEBUG)
    bad_body = {"error": {"type": "invalid_request_error", "message": " ".join(markers)}}
    for responses in [
        [httpx.Response(503, headers={"request-id": "req_1"}), answer()],
        [httpx.Response(401, json=bad_body)],
        [httpx.Response(400, json=bad_body)],
        [
            httpx.Response(
                200,
                json={
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "REPLY-MARKER not json"}],
                },
            )
        ],
        [answer({**REPLY, "resolution_status": "REPLY-MARKER"})],
    ]:
        try:
            complete(FakeAnthropicServer(responses).client(), system=markers[0], user=markers[1])
        except (LlmResponseError, LlmUnavailableError) as error:
            assert all(marker not in str(error) for marker in markers)
    assert all(marker not in str(record.__dict__) for record in caplog.records for marker in markers)
    retry = next(record for record in caplog.records if getattr(record, "request_id", None) == "req_1")
    assert retry.attempt == 1 and retry.status_code == 503


def test_tp21_metrics_count_each_attempt_and_success_latency():
    from shared.llm import LlmResponseError, LlmUnavailableError

    def sample(outcome):
        return (
            REGISTRY.get_sample_value("llm_requests_total", {"provider": "anthropic", "outcome": outcome})
            or 0
        )

    outcomes = ["retry", "ok", "auth_error", "client_error", "invalid_reply", "failed"]
    before = {outcome: sample(outcome) for outcome in outcomes}
    latency_before = (
        REGISTRY.get_sample_value("llm_request_latency_seconds_count", {"provider": "anthropic"}) or 0
    )
    for responses in [
        [httpx.Response(503), answer()],
        [httpx.Response(401)],
        [httpx.Response(400)],
        [answer(stop="refusal")],
        [httpx.Response(503)] * 3,
    ]:
        try:
            complete(FakeAnthropicServer(responses).client())
        except (LlmResponseError, LlmUnavailableError):
            pass
    assert {outcome: sample(outcome) - before[outcome] for outcome in outcomes} == dict(
        zip(outcomes, [3, 1, 1, 1, 1, 1])
    )
    assert (
        REGISTRY.get_sample_value("llm_request_latency_seconds_count", {"provider": "anthropic"})
        == latency_before + 1
    )


@pytest.mark.parametrize("options", [{"api_key": "  "}, {"max_attempts": 0}, {"timeout_seconds": 0}])
def test_tp22_constructor_rejects_unusable_configuration(options):
    with pytest.raises(ValueError) as error:
        FakeAnthropicServer().client(**options)
    assert "secret-key" not in str(error.value)


def test_tp23_concurrent_calls_keep_their_own_schema():
    async def handler(request):
        schema = json.loads(request.content)["output_config"]["format"]["schema"]
        name = next(iter(schema["properties"]))
        await asyncio.sleep(0)
        return answer({name: "reply " + name})

    async def run():
        client = FakeAnthropicServer(handler=handler).client()
        return await asyncio.gather(
            *[
                client.complete_json("", "u", object_schema({name: {"type": "string"}}), 10)
                for name in ["a", "b"]
            ]
        )

    assert asyncio.run(run()) == [{"a": "reply a"}, {"b": "reply b"}]


def test_tp24_stop_sequence_returns_first_text_block():
    body = answer(stop="stop_sequence").json()
    body["content"].append({"type": "text", "text": "invalid later block"})
    assert complete(FakeAnthropicServer([httpx.Response(200, json=body)]).client()) == REPLY


@pytest.mark.parametrize(
    "body",
    [
        [],
        None,
        {"stop_reason": "end_turn", "content": None},
        {"stop_reason": "end_turn", "content": [None, 1]},
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": 42}]},
        {"stop_reason": "tool_use", "content": []},
        {"stop_reason": "future", "content": []},
    ],
)
def test_tp25_malformed_success_shapes_raise_typed_error(body):
    from shared.llm import LlmResponseError

    server = FakeAnthropicServer([httpx.Response(200, content=json.dumps(body))])
    with pytest.raises(LlmResponseError):
        complete(server.client())
    assert len(server.requests) == 1


def test_tp26_schema_errors_do_not_expose_unexpected_names_or_nested_values():
    from shared.llm.schema_check import find_schema_errors

    errors = find_schema_errors({**REPLY, "REPLY-MARKER": "private"}, SCHEMA)
    assert errors and "REPLY-MARKER" not in str(errors)
    errors = find_schema_errors(
        {"a": ["PRIVATE"]}, object_schema({"a": {"type": "array", "items": {"type": "integer"}}})
    )
    assert "$.a[0]" in str(errors) and "PRIVATE" not in str(errors)


def test_tp27_fake_deep_copy_and_failure_precedence():
    from shared.llm import LlmUnavailableError
    from shared.llm.fake_client import FakeLlmClient

    schema = object_schema({"a": {"type": "array", "items": object_schema({"x": {"type": "integer"}})}})
    original = {"a": [{"x": 1}]}
    client = FakeLlmClient(scripted_replies=[original], fail_with=LlmUnavailableError("down"))
    with pytest.raises(ValueError):
        complete(client, schema, user="")
    with pytest.raises(LlmUnavailableError):
        complete(client, schema)
    client.fail_with = None
    result = complete(client, schema)
    result["a"][0]["x"] = 2
    assert original == {"a": [{"x": 1}]}
    assert complete(client, schema) == {"a": []}


@pytest.mark.parametrize(
    "schema",
    [
        object_schema({"a": {"type": "array", "items": {"type": "string", "minLength": 1}}}),
        object_schema({"o": object_schema({"a": object_schema({"x": {"type": "number", "maximum": 1}})})}),
    ],
)
def test_tp28_unsupported_deep_schema_keywords_fail_before_io(schema):
    from shared.llm.fake_client import FakeLlmClient

    server = FakeAnthropicServer()
    for client in [FakeLlmClient(), server.client()]:
        with pytest.raises(ValueError):
            complete(client, schema)
    assert server.requests == []
