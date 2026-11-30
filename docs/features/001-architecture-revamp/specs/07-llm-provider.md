# Spec 07 — LLM provider

Feature: 001-architecture-revamp · Task: T07 · Tier: deep · P: P8 · Depends: —

## Problem
The platform has no LLM client: post-call intent, resolution and summary come only from keyword rules
(`services/post_call_processor/analysis/base.py:1-9`, `shared/config.py:145-147` `call_analyzer_provider="keyword"`), gap G8.
When this task is done, `shared/llm/` holds one `LlmClient.complete_json(system, user, schema, max_tokens) -> dict`, a
deterministic `FakeLlmClient` (the default, so tests and `docker compose` need no account) and an `AnthropicLlmClient` over
plain httpx (timeout, bounded retries, fail-fast auth, schema-checked reply, no prompt text in logs), chosen by
`create_llm_client(settings)`. No caller changes here: T14 builds `LlmCallAnalyzer` on it.

## Requirements
- **R1** (P8) The `shared.llm` package shall export `LlmClient`, `LlmUnavailableError`, `LlmResponseError` and `create_llm_client`; `LlmClient` shall be abstract with the one method `complete_json(system, user, schema, max_tokens) -> dict`.
- **R2** (P8) The `Settings` shall provide `llm_provider="fake"`, `llm_model="claude-haiku-5-5"`, `llm_api_key=""`, `llm_base_url="https://api.anthropic.com"` and `llm_timeout_seconds=15.0`, each overridable by its upper-case environment variable.
- **R3** (P8) When `create_llm_client(settings)` is called, the factory shall return `FakeLlmClient` for `llm_provider` `fake` and `AnthropicLlmClient` (model, key, base URL, timeout from settings) for `anthropic`, ignoring case and surrounding spaces; with default settings it shall return `FakeLlmClient`.
- **R4** (P8) If `llm_provider` is any other value, or is `anthropic` while `llm_api_key` is blank, then the factory shall raise `ValueError` naming the problem (allowed values, or `LLM_API_KEY`) and never the key value.
- **R5** (P8) If `complete_json` is called with a schema whose top level is not `type: "object"`, or that at any depth (properties, items) uses a keyword outside the supported set, a `type` that is not one of `SUPPORTED_TYPES` (a type list included), an object schema without `additionalProperties: false` (absent or `true`), or a `required` name that is not a declared property, or with `max_tokens < 1`, or with a blank `user`, then every `LlmClient` shall raise `ValueError` before sending any request.
- **R6** (P8) When `FakeLlmClient.complete_json` is called without scripted replies, the fake shall return the deterministic default reply for the schema defined in Contracts (same schema → equal dict, independent of `system` / `user`), which validates against that schema.
- **R7** (P8) While `FakeLlmClient` holds scripted replies, the fake shall use them up in order (a reply is consumed whether or not it is valid), returning a deep copy of a valid one and raising `LlmResponseError` for one that does not validate against the schema; while `fail_with` is set it shall raise that exception instead.
- **R8** (P8) When `AnthropicLlmClient.complete_json` is called, the client shall send one `POST {llm_base_url}/v1/messages` with the headers and JSON body in Contracts (structured output via `output_config.format`, `effort: "low"`, no sampling parameters, `system` omitted when blank).
- **R9** (P8) When the API answers 200 with `stop_reason` `end_turn` (or `stop_sequence`) and the first `text` content block (any `thinking` blocks before it skipped) holds a JSON object valid against the schema, the client shall return that object.
- **R10** (P8) If a 200 answer has a `stop_reason` other than `end_turn` / `stop_sequence` (`refusal`, `max_tokens`, `pause_turn`, `tool_use`, missing, any future value), has no `text` block, has text that is not a JSON object, has an object that fails the schema, or has a body that is not a JSON object, then the client shall raise `LlmResponseError` and send no further request.
- **R11** (P8) If a request fails with a network error or timeout (httpx timeout or the per-attempt deadline of R14), or answers 408, 409, 429 or any status ≥ 500 (including 529 overloaded), or answers any non-200 status with header `x-should-retry: true`, and neither R12 nor R13 applies, then the client shall retry up to `max_attempts` requests in total (default 3), waiting `retry_base_seconds * 2**(attempt-1)` or the answer's numeric `Retry-After` capped at 10 s, return the first valid reply, and raise `LlmUnavailableError` when the attempts are used up.
- **R12** (P8) If an answer is 401 or 403 (whatever its `x-should-retry` header), then the client shall raise `LlmUnavailableError` at once with a message that says to check `LLM_API_KEY`.
- **R13** (P8) If an answer is a 429 whose body has `error.details.error_code == "enforced_spend_limit_reached"` (whatever its headers), carries the header `x-should-retry: false`, or is any other non-200 status not retried by R11 (400, 402, 404, 413, 422, 1xx, 201, 204, 3xx, ...), then the client shall raise `LlmUnavailableError` at once. Checks run in this order: 200 → R12 → spend cap → `x-should-retry: false` → `x-should-retry: true` → R11 status set → everything else.
- **R14** (P8) The `AnthropicLlmClient` shall send every request with `llm_timeout_seconds` as its httpx timeout (connect, read, write and pool) and shall bound each attempt to `llm_timeout_seconds` in total (`asyncio.timeout`), treating an expired deadline as a retryable timeout.
- **R15** (P8) The LLM clients shall never put the system text, user text, reply text, API error `message` / response body text or the API key into a log record (message or `extra`) or into the message of a raised exception; exception messages hold only the status code, the API `error.type`, the `request_id`, the attempt count and (schema errors) JSON paths; log records carry `llm_provider`, `model`, `attempt`, `status_code` / `error_type`, `retry_in_seconds` and `request_id` (from the `request-id` response header) only.
- **R16** (P8) When an Anthropic request attempt ends, the client shall add one to `llm_requests_total{provider="anthropic", outcome}` with outcome `ok`, `retry`, `auth_error`, `client_error`, `failed` or `invalid_reply`, and on `ok` observe the attempt's duration in `llm_request_latency_seconds{provider="anthropic"}`.
- **R17** (P8) If `AnthropicLlmClient` is constructed with a blank `api_key`, `max_attempts < 1` or `timeout_seconds <= 0`, then the constructor shall raise `ValueError` (message never holds the key).

## Decisions
- Raw HTTP with `httpx`, not the official `anthropic` SDK — the claude-api skill defaults to the SDK but allows raw HTTP when explicitly asked, and the task brief asks for "plain httpx"; `httpx==0.28.1` is already pinned, the repo has a twin adapter (`shared/embeddings/openai_provider.py:53-171`), so no new dependency enters `requirements.txt` — source: task brief, claude-api SKILL.md "Output Requirement".
- JSON via structured outputs `output_config: {"format": {"type": "json_schema", "schema": ...}}`, not a forced tool call — the skill recommends it for "forced call only existed to extract JSON", Haiku 5.5 supports it, and the API guarantees the first text block is valid JSON — source: claude-api `shared/tool-use-concepts.md` § Structured Outputs, `python/claude-api/tool-use.md` "Raw Schema".
- The reply is still validated client-side — refusals and `max_tokens` cut-offs can break the schema guarantee (§ Structured Outputs "Important Notes"), and the fake must apply the same check so T14 tests see real failure modes.
- Own schema checker in `shared/llm/schema_check.py` for a small subset (`type`, `properties`, `required`, `additionalProperties: false`, `enum`, `items`, `description`), no `jsonschema` package — T14's reply (intent, resolution enum, summary, needs_callback) fits the subset; the API itself rejects `minLength`/`maximum`/... and requires `additionalProperties: false` on every object, so the checker refuses the same schemas up front (ValueError, R5) instead of a 400 per call — source: notes "Schema limits".
- `effort: "low"`, `thinking` omitted (adaptive is the default and cannot be forced off at every effort), no `temperature` (400 on API version 2026-10-21) — short classification/extraction; Haiku 5.5 defaults to `medium` — source: claude-api SKILL.md "Choosing an effort level", model-migration.md § Haiku 5.5 breaking change 2. Effort is a constructor default, not a Setting (contracts.md fixes the settings list).
- Content is read by block `type` (first `text` block), never `content[0]` — Haiku 5.5 may start the answer with `thinking` blocks — source: model-migration.md § Haiku 5.5 "Thinking is on by default".
- `anthropic-version: 2026-10-21` — the version in the skill's Required Headers table — source: claude-api `curl/examples.md`.
- Retry set {408, 409, 429, ≥ 500} + transport errors, honouring `x-should-retry`, `max_attempts=3`, back-off base 0.5 s, `Retry-After` cap 10 s — follows the official SDK's retry set (408/409/429/5xx + connection errors, `x-should-retry`); only the loop shape is borrowed from the embeddings adapter (which retries a smaller set 4 times, cap 30 s). With the per-attempt deadline (R14) the worst case is 3 × 15 s + 2 × 10 s = 65 s, spent in T14's `prepare()` step outside any transaction — source: SKILL.md "Client config", `shared/embeddings/openai_provider.py:114-171`. Without the `asyncio.timeout` deadline httpx's per-phase timeouts would let a slow-drip answer run far beyond 15 s. The spend-cap 429 is not retried (error-codes.md 429 "retries fail until access resumes").
- Two error classes only, as fixed by contracts.md: every transport/HTTP failure (retryable or not, including 401/403/400) → `LlmUnavailableError`; every unusable 200 → `LlmResponseError`. Callers (T14) fall back to keyword rules on either; the difference between "fast fail" and "retried" is internal and visible in logs/metrics. No `LlmResponseError` retry: the same prompt tends to give the same refusal or overflow.
- Fail fast at start-up for `anthropic` with a blank key: the factory raises `ValueError` naming `LLM_API_KEY`, and the constructor rejects a blank key, `max_attempts < 1` and `timeout_seconds <= 0` (R17), like the constructor checks in `shared/embeddings/openai_provider.py:68-73`; T02's guard only checks `change-me` values, not blanks.
- Exception messages never copy the API's `error.message` or body (unlike `shared/embeddings/openai_provider.py:134-137,206-214`): an error message can echo prompt fragments; status, `error.type` and `request_id` are enough to look the call up in the Anthropic console.
- `llm_base_url="https://api.anthropic.com"`, path `/v1/messages` appended — contracts.md names the field without a default (contracts.md line 3 leaves exact shapes to the spec); this is the public endpoint, and the override lets a proxy stand in.
- Deterministic fake output is derived from the schema only (not from prompt text) — tests and compose get stable answers; tests that need specific content script replies (R7) — source: task brief "define its exact deterministic behaviour".
- No prompt caching, streaming, batching or token accounting — one short request per finished call; can be added behind the same interface later.

## Contracts
`shared/llm/base.py` — used by T14 (`LlmCallAnalyzer`):
```python
class LlmUnavailableError(Exception):
    """No usable answer could be obtained (network, timeout, 4xx/5xx after retries, auth). Callers fall back."""

class LlmResponseError(Exception):
    """The model answered, but the reply is not a JSON object valid against the requested schema
    (refusal, max_tokens cut-off, no text block, bad JSON, schema mismatch)."""

class LlmClient(ABC):
    @abstractmethod
    async def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict: ...
```

`shared/llm/schema_check.py`:
```python
SUPPORTED_SCHEMA_KEYWORDS = frozenset({"type", "properties", "required", "additionalProperties",
                                       "enum", "items", "description"})
SUPPORTED_TYPES = ("object", "array", "string", "integer", "number", "boolean", "null")
def check_request(user: str, schema: dict, max_tokens: int) -> None   # ValueError per R5
def find_schema_errors(value: object, schema: dict) -> list[str]
    # [] = valid. Each error is a JSON path + rule, e.g. "$.resolution_status: not in enum" — never the value.
    # integer rejects bool and float; number accepts int/float, rejects bool; object rejects keys not in
    # properties (additionalProperties is always false); required keys must be present; enum compares with ==.
    # check_request walks the whole schema (properties, items) for the R5 rules.
```

`shared/llm/fake_client.py`:
```python
class FakeLlmClient(LlmClient):
    def __init__(self, scripted_replies: list[dict] | None = None, fail_with: Exception | None = None)
```
Default reply `build_default_reply(schema)` (pure function, same module):

| Schema node | Value |
|---|---|
| has `enum` | first enum value |
| `object` | `{name: build(subschema, name) for name in properties (declared order)}` — all properties, not only required |
| `string` | `f"fake {name}"` (`name` = property name; `"fake value"` for array items / top level) |
| `integer` / `number` / `boolean` / `null` | `0` / `0.0` / `False` / `None` |
| `array` | `[]` |

Example: `{"type":"object","properties":{"intent":{"type":"string"},"resolution_status":{"type":"string","enum":["resolved","unresolved"]},"needs_callback":{"type":"boolean"}},"required":[...],"additionalProperties":false}` → `{"intent": "fake intent", "resolution_status": "resolved", "needs_callback": False}`.
Order of checks in `FakeLlmClient.complete_json`: `check_request` (ValueError) → `fail_with` (raise it) → pop the next scripted reply (validate → `LlmResponseError` on errors, else return a deep copy) → default reply.

`shared/llm/anthropic_client.py`:
```python
ANTHROPIC_VERSION = "2026-10-21"
RETRYABLE_STATUS_CODES = frozenset({408, 409, 429})      # plus every status >= 500
AUTHENTICATION_STATUS_CODES = frozenset({401, 403})
MAX_RETRY_AFTER_SECONDS = 10.0
SPEND_LIMIT_ERROR_CODE = "enforced_spend_limit_reached"
class AnthropicLlmClient(LlmClient):
    def __init__(self, base_url: str, api_key: str, model: str, timeout_seconds: float,
                 max_attempts: int = 3, retry_base_seconds: float = 0.5, effort: str = "low",
                 transport: httpx.AsyncBaseTransport | None = None)    # transport: tests only
        # ValueError: blank api_key, max_attempts < 1, timeout_seconds <= 0 (R17)
    messages_url: str        # read-only: base_url.rstrip("/") + "/v1/messages"
    model: str
    timeout_seconds: float
    def retry_delay_seconds(self, attempt: int, retry_after: str | None) -> float
        # numeric retry_after → min(max(float, 0), MAX_RETRY_AFTER_SECONDS); None / HTTP-date → base * 2**(attempt-1)
```
Wire format (Anthropic Messages API, from the claude-api skill):
```
POST {base_url.rstrip("/")}/v1/messages
x-api-key: <llm_api_key>
anthropic-version: 2026-10-21
content-type: application/json
{
  "model": "<llm_model>",
  "max_tokens": <max_tokens>,
  "system": "<system>",                      # key omitted when system is blank
  "messages": [{"role": "user", "content": "<user>"}],
  "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": <schema>}}
}
200 → {"id", "type": "message", "model", "content": [{"type": "thinking", ...}?, {"type": "text", "text": "<json>"}],
       "stop_reason": "end_turn" | "stop_sequence" | "max_tokens" | "refusal" | ..., "usage": {...}}
error → {"type": "error", "error": {"type": "...", "message": "...", "details": {"error_code": "..."}?}, "request_id": "req_..."}
```
Outcome table (one row per attempt; `outcome` = metric label):

| Answer | Action | Exception (final) | outcome |
|---|---|---|---|
| 200, valid reply | return dict | — | `ok` |
| 200, unusable (R10) | stop | `LlmResponseError` | `invalid_reply` |
| 401 / 403 (any `x-should-retry`) | stop | `LlmUnavailableError("... check LLM_API_KEY")` | `auth_error` |
| spend-cap 429; then `x-should-retry: false`; then any status not retried below (other 4xx, 1xx, 201, 204, 3xx) | stop | `LlmUnavailableError` | `client_error` |
| transport error / timeout / per-attempt deadline, `x-should-retry: true` (any other status), 408, 409, 429, ≥ 500 — attempts left | wait, retry | — | `retry` |
| same, last attempt | stop | `LlmUnavailableError` | `failed` |

`shared/llm/metrics.py`:
```python
LLM_REQUESTS_TOTAL = Counter("llm_requests_total", "HTTP attempts to the LLM API", ["provider", "outcome"])
LLM_REQUEST_LATENCY_SECONDS = Histogram("llm_request_latency_seconds", "Successful LLM API call time", ["provider"],
                                        buckets=(0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 30.0))
```
Exception messages: e.g. `LlmUnavailableError("LLM API answered 503 (overloaded_error) after 3 attempts, request_id=req_...")`, `LlmResponseError("LLM reply invalid: $.resolution_status: not in enum")`. Span `llm.complete_json` attributes `llm.provider`, `llm.model`, `llm.attempts` (no content). Log `extra`: `llm_provider`, `model`, `attempt`, `status_code` | `error_type`, `retry_in_seconds`, `request_id` (from the `request-id` response header when present).

`shared/llm/factory.py`:
```python
SUPPORTED_LLM_PROVIDERS = ("fake", "anthropic")
def create_llm_client(settings: Settings) -> LlmClient
```

`shared/config.py` — appended block (T07):
```python
    # --- LLM for post-call analysis (T07): "fake" = deterministic local stand-in, no account needed ---
    llm_provider: str = "fake"
    llm_model: str = "claude-haiku-5-5"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.anthropic.com"
    llm_timeout_seconds: float = 15.0
```
`.env.example` — appended block:
```
# LLM (post-call analysis): "fake" = deterministic local stand-in (no account); "anthropic" needs LLM_API_KEY
LLM_PROVIDER=fake
LLM_MODEL=claude-haiku-5-5
LLM_API_KEY=
LLM_BASE_URL=https://api.anthropic.com
LLM_TIMEOUT_SECONDS=15
```

## Changes
1. `docs/CONTRACTS.md` — append to "Shared interfaces" a row `LLM client | shared/llm/base.py::LlmClient | create_llm_client | FakeLlmClient (deterministic, default), AnthropicLlmClient (Messages API, structured outputs)` and to the signatures list `LlmClient.complete_json(system, user, schema, max_tokens) -> dict` (raises `LlmUnavailableError` / `LlmResponseError` / `ValueError`); existing rows untouched (append-only).
2. `shared/config.py` — append the T07 settings block from Contracts (own commented block at the end of `Settings`).
3. `.env.example` — append the T07 block from Contracts.
4. `shared/llm/base.py` (new) — interface + two errors, docstring says why (one seam so the analyzer never knows the vendor), modelled on `shared/commerce/base.py`.
5. `shared/llm/schema_check.py` (new) — `check_request`, `find_schema_errors`, pure functions.
6. `shared/llm/fake_client.py` (new) — `FakeLlmClient` + `build_default_reply`.
7. `shared/llm/metrics.py` (new) — counter + histogram, modelled on `shared/embeddings/metrics.py`.
8. `shared/llm/anthropic_client.py` (new) — request, attempt loop, reply parsing per Contracts, modelled on `shared/embeddings/openai_provider.py:53-214`.
9. `shared/llm/factory.py` (new) — modelled on `shared/embeddings/factory.py`.
10. `shared/llm/__init__.py` (new) — package docstring listing the files and where a second vendor plugs in, `__all__`.
11. `tests/test_llm_client.py` (new) — the Test plan rows; `FakeAnthropicServer` over `httpx.MockTransport`, `retry_base_seconds=0.0`, no network, modelled on `tests/test_openai_embedding_provider.py`; the module docstring says it covers the whole `shared/llm` package (one interface, six small modules) and needs no Docker.

## Edge cases
- **E1** Blank `system` → `system` key left out of the body; blank `user` → `ValueError`, no request (R5, R8).
- **E2** Schema with `minLength`, `maximum`, `$ref`, `anyOf`, or an object without `additionalProperties: false` → `ValueError` before any request, in both clients (R5).
- **E3** Reply begins with one or more `thinking` blocks → skipped, the first `text` block is parsed (R9).
- **E4** Thinking used up `max_tokens` (`stop_reason: "max_tokens"`, no text) → `LlmResponseError` (R10).
- **E5** Refusal (`stop_reason: "refusal"`) → `LlmResponseError`, no retry (R10).
- **E6** Reply valid JSON but `resolution_status` outside the enum, an extra key, a missing required key, or `true` for an integer → `LlmResponseError` (R10).
- **E7** 529 overloaded twice then 200 → reply returned after three requests (R11).
- **E8** `Retry-After: 120` → wait capped at 10 s; `Retry-After` as an HTTP date → back-off formula (R11).
- **E9** Monthly spend cap 429 → no retry, `LlmUnavailableError` (R13).
- **E10** Wrong or revoked key (401) → one request, message names `LLM_API_KEY`, never the key (R12, R15).
- **E11** Unknown model id (404) or prompt too large (413) → one request, `LlmUnavailableError` (R13).
- **E12** API slow (read timeout every attempt) → `LlmUnavailableError` after `max_attempts` requests (R11, R14).
- **E13** Concurrent calls on one client → independent (a fresh `httpx.AsyncClient` per call, no shared mutable state except Prometheus counters) (R8).
- **E15** A proxy answers 302 → `LlmUnavailableError` at once (httpx does not follow redirects) (R13).
- **E16** 503 then a refusal → `LlmResponseError` after two requests (R10, R11).
- **E17** Answer trickles in slower than the deadline → attempt cancelled at `timeout_seconds`, retried (R14).
- **E14** `docker compose up` with the stock `.env` → `LLM_PROVIDER=fake`, no network, no account (R3).

## Test plan
TDD order: contracts and pure logic (schema checker, default reply) first, then the fake, then the Anthropic client, then the factory. All in `tests/test_llm_client.py`, no Docker, no real network (`httpx.MockTransport`), async via `asyncio.run`, `retry_base_seconds=0.0` so no test sleeps. "Requests received" means the requests a small `class FakeAnthropicServer` (the `httpx.MockTransport` handler, scripted answers, records what it receives) saw on the server side. `REPLY_SCHEMA` = the Contracts example schema (intent string, resolution_status enum, needs_callback boolean, all required, `additionalProperties: false`).
- **TP01** (R1) package exports the four names; instantiating `LlmClient` raises `TypeError` · `tests/test_llm_client.py`
- **TP02** (R2) after `monkeypatch.delenv` of all five `LLM_*` variables, `Settings(_env_file=None)` has the five defaults; with all five set through `monkeypatch.setenv` (`anthropic`, `claude-x`, `k`, `http://proxy`, `3`), `Settings(_env_file=None)` reads all five · `tests/test_llm_client.py`
- **TP03** (R3, E14) default `Settings(_env_file=None)` (all `LLM_*` deleted) → `FakeLlmClient`, and its `complete_json` returns the default reply; `llm_provider=" Anthropic "`, `llm_api_key="secret-key"`, `llm_base_url="http://llm.test/"`, `llm_model="claude-x"`, `llm_timeout_seconds=4.0` → `AnthropicLlmClient` with `messages_url == "http://llm.test/v1/messages"`, `model == "claude-x"`, `timeout_seconds == 4.0` · `tests/test_llm_client.py`
- **TP04** (R4) `llm_provider="openai"` with `llm_api_key="secret-key"` → `ValueError` mentioning `fake` and `anthropic` and not `secret-key`; `anthropic` with `llm_api_key="  "` → `ValueError` mentioning `LLM_API_KEY` · `tests/test_llm_client.py`
- **TP05** (R5, E2) schemas: `minLength` at top level, `minLength` inside a property, top-level `{"type":"array"}`, top-level object without `additionalProperties`, a nested object property without it, `items` holding an object without it, `additionalProperties: true`, `anyOf`, `$ref`, `type: "date"`, `type: ["string","null"]`, `required: ["missing"]` not in properties; plus `max_tokens=0` and `user="  "` → `ValueError` from `FakeLlmClient` and from `AnthropicLlmClient`, whose `FakeAnthropicServer` received zero requests (parametrized) · `tests/test_llm_client.py`
- **TP06** (R6) `build_default_reply(REPLY_SCHEMA)` == `{"intent": "fake intent", "resolution_status": "resolved", "needs_callback": False}`; a schema with integer, number, null, array and nested object properties maps to `0`, `0.0`, `None`, `[]` and a nested default dict; two calls with different `system`/`user` return equal dicts, and `find_schema_errors(reply, schema) == []` · `tests/test_llm_client.py`
- **TP07** (R7) fake with `scripted_replies=[reply_a, reply_b]` returns `reply_a`, then `reply_b`, then the default reply; mutating the first returned dict does not change the caller's `reply_a` · `tests/test_llm_client.py`
- **TP08** (R7, E6) fake with `scripted_replies=[bad, reply_b]` where `bad` has `resolution_status="maybe"` → first call `LlmResponseError`, second call `reply_b`; fake with `fail_with=LlmUnavailableError("down")` → raises that exception · `tests/test_llm_client.py`
- **TP09** (R10, E6) `find_schema_errors` reports a path for: enum miss, extra key, missing required key, `True` for an integer, `1.5` for an integer, string for a boolean; the error strings do not contain the offending value · `tests/test_llm_client.py`
- **TP10** (R8, E1) captured request: method POST, URL `http://llm.test/v1/messages` (base `http://llm.test/`), headers `x-api-key: secret-key`, `anthropic-version: 2026-10-21`, JSON body equal to the Contracts body (model, max_tokens, system, one user message, `output_config` with `effort: "low"` and the schema) and no `temperature`/`top_p`/`top_k`/`thinking` keys; a second call with `system=""` has no `system` key · `tests/test_llm_client.py`
- **TP11** (R9, E3) 200 with content `[thinking block, text block '{"intent":"refund","resolution_status":"unresolved","needs_callback":true}']`, `stop_reason: "end_turn"` → that dict · `tests/test_llm_client.py`
- **TP12** (R10, E4, E5, E6) 200 with `stop_reason: "refusal"` / `"max_tokens"` / `"pause_turn"` / missing `stop_reason` / content without a text block / text `"not json"` / text `"[1]"` / text with `resolution_status:"maybe"` / raw body `<html>` → `LlmResponseError` and exactly one request received (parametrized) · `tests/test_llm_client.py`
- **TP13** (R11, E7) answers 529, 503, then a valid 200 → the reply, three requests received; answers 503 then a refusal → `LlmResponseError` after two requests (E16) · `tests/test_llm_client.py`
- **TP14** (R11) answers 429 (with `retry-after: 0`) then 200 → the reply after two requests; `httpx.ConnectError` then 200 → the reply after two requests; 408 and 409 each then 200 → the reply; 400 with header `x-should-retry: true` then 200 → the reply after two requests (parametrized) · `tests/test_llm_client.py`
- **TP15** (R11, R14, E12, E17) every attempt raises `httpx.ReadTimeout` → `LlmUnavailableError` after exactly 3 requests; with `max_attempts=5` → 5 requests; an async handler that sleeps 1 s with `timeout_seconds=0.05` → `LlmUnavailableError` after 3 requests in well under 1 s of wall time · `tests/test_llm_client.py`
- **TP16** (R11, E8) back-off arithmetic on `AnthropicLlmClient.retry_delay_seconds`: attempt 1/2/3 with base 0.5 → 0.5/1.0/2.0; `retry-after: 120` → 10.0; `retry-after: 2` → 2.0; HTTP-date value → the back-off value · `tests/test_llm_client.py`
- **TP17** (R12, E10) 401 and 403, each also with `x-should-retry: true` → `LlmUnavailableError` whose message contains `LLM_API_KEY` and not `secret-key`, after one request (parametrized) · `tests/test_llm_client.py`
- **TP18** (R13, E9, E11, E15) 400, 402, 404, 413, 422, 204, 302; 429 with body `{"type":"error","error":{"type":"rate_limit_error","message":"...","details":{"error_code":"enforced_spend_limit_reached"}}}` with and without `x-should-retry: true`; 503 with header `x-should-retry: false` → `LlmUnavailableError` after one request (parametrized) · `tests/test_llm_client.py`
- **TP19** (R14) the received `request.extensions["timeout"]` has `connect`, `read`, `write` and `pool` all `15.0` for `timeout_seconds=15.0` and all `2.0` for `timeout_seconds=2.0` · `tests/test_llm_client.py`
- **TP20** (R15) with `caplog` at DEBUG over: a retried call (503 with `request-id: req_1`, then 200), 401 and 400 answers whose error body `message` holds the markers, a 200 whose text is `"REPLY-MARKER not json"`, and a 200 with a schema-invalid object holding `REPLY-MARKER`: no log record message or `__dict__` value, and no raised exception's `str()`, contains `SYSTEM-MARKER-+15550000001` (in `system`), `USER-MARKER-alice@example.com` (in `user`), `REPLY-MARKER` or `secret-key`; the retry record carries `attempt`, `status_code` and `request_id == "req_1"` · `tests/test_llm_client.py`
- **TP21** (R16) using `prometheus_client.REGISTRY.get_sample_value` deltas: 503 then 200 adds `llm_requests_total{provider="anthropic",outcome="retry"}` +1, `ok` +1 and `llm_request_latency_seconds_count{provider="anthropic"}` +1; 401 adds `auth_error` +1; 400 adds `client_error` +1; refusal adds `invalid_reply` +1; three 503s add `retry` +2 and `failed` +1 · `tests/test_llm_client.py`
- **TP22** (R17) `AnthropicLlmClient(api_key="  ")`, `max_attempts=0`, `timeout_seconds=0` → `ValueError` (message without the key) (parametrized) · `tests/test_llm_client.py`
- **TP23** (R8, E13) one client, `asyncio.gather` of two `complete_json` calls with different schemas whose `FakeAnthropicServer` answers depend on the received schema → each call returns the reply for its own schema · `tests/test_llm_client.py`

- **TP24** (R9) stop_sequence with two text blocks returns only the first object's value · `tests/test_llm_client.py`
- **TP25** (R10) malformed successful body/content/text shapes and unknown stop reasons raise LlmResponseError without retries · `tests/test_llm_client.py`
- **TP26** (R10, R15) unexpected property names containing sensitive reply markers and invalid nested array values produce safe paths without reply content · `tests/test_llm_client.py`
- **TP27** (R7) nested scripted replies are deep copied; request validation precedes fail_with and fail_with does not consume replies · `tests/test_llm_client.py`
- **TP28** (R5) unsupported keywords in array items and deeply nested properties fail before requests in both clients · `tests/test_llm_client.py`

## Out of scope
- `LlmCallAnalyzer`, its prompt and schema, `call_analyzer_provider=llm`, fallback to keyword rules — T14.
- Calling the LLM from `prepare()` outside the transaction — T11/T14 (T04 seam).
- A live test against the real Anthropic API (`tests/integration/`, needs an account) — not added; the adapter is proven with `httpx.MockTransport` only, and README §7 (T17) lists it as a known limitation.
- README §2 "Swappable systems", `shared/README.md` row — T17 (files not owned by T07).
- Per-tenant model choice — the agent config's `llm_provider` (T08) is the voice assistant's live LLM inside Vapi, not this post-call client.
- Prompt caching, streaming, Batches API, token/cost metering of LLM usage.
- Gap G8 stays open after T07 (no caller uses the client yet); T14 closes it and T17 updates `docs/ARCHITECTURE_REVIEW.md`. T07 does not edit that file.

## Open questions
- **Q1** Should a `LlmResponseError` (refusal, `max_tokens`) be retried once? — default: no; T14 falls back to keyword rules at once — blocks: nothing.
- **Q2** Should 401/403 get their own error class (e.g. `LlmAuthenticationError(LlmUnavailableError)`) so start-up probes can tell "bad key" from "down"? — default: no new class (contracts.md fixes two); the message and the `auth_error` metric say it — blocks: nothing.
- **Q3** Should the effort level be a Setting? — default: constructor argument `effort="low"`, no Setting (contracts.md fixes the settings list) — blocks: nothing.

## Verification
Run from the worktree root with the main checkout's venv (`.claude/CLAUDE.md` § Verify, § Worktree setup). No service runtime changes (no caller is wired; defaults keep `fake`), so `docker compose` and `scripts/demo_call.py` are not run for this spec.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-07
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_llm_client.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-07 56d758ce77bea62e790d3e5320c2c8c30b61651e
```
