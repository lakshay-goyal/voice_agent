# Notes — Spec 07 LLM provider (T07)

Facts from `feat/workflow-alignment` @ e71dc9b, plus the Anthropic Messages API facts from the `claude-api` skill
(bundled skill 2.1.332: `curl/examples.md`, `shared/error-codes.md`, `shared/tool-use-concepts.md` § Structured Outputs,
`shared/model-migration.md` § Migrating to Claude Haiku 5.5).

## What exists today
- No LLM client anywhere in the repo (context.md "post_call_processor"; `grep -ri anthropic shared services` finds nothing).
- `services/post_call_processor/analysis/base.py:53-60` `CallAnalysis(intent, resolution_status, summary, needs_callback)`; summary "never empty" (:59). T14 builds `LlmCallAnalyzer` on top of T07.
- `services/post_call_processor/analysis/base.py:21-25` resolution values resolved/unresolved/transferred/callback_scheduled/failed (T14 will use them as a schema `enum`).
- `shared/config.py:145-147` `call_analyzer_provider: str = "keyword"`; no `llm_*` field exists.
- `requirements.txt`: `httpx==0.28.1`, no `anthropic`, no `jsonschema` package.
- `.env.example:48-51` post-call block (`CALL_ANALYZER_PROVIDER=keyword`); `docker-compose.yml:18`, `:157` services use `env_file: .env`, so a default of `fake` in Settings + `.env.example` keeps compose account-free.

## HTTP adapter reference (same shape, OpenAI embeddings)
- `shared/embeddings/openai_provider.py:40-42` `RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}`, `AUTHENTICATION_STATUS_CODES = {401, 403}`, `MAX_RETRY_AFTER_SECONDS = 30.0`.
- `openai_provider.py:56-82` constructor: `timeout_seconds`, `max_attempts=4`, `retry_base_seconds=0.5`, `transport` (tests pass `httpx.MockTransport`); empty key → error at construction (:68-71).
- `openai_provider.py:100` one `httpx.AsyncClient(timeout=..., transport=...)` per call.
- `openai_provider.py:114-157` attempt loop: `httpx.TransportError` → retry; 200 → parse; 401/403 → raise at once ("Check OPENAI_API_KEY"); other non-retryable → raise; retry with back-off; last attempt → raise.
- `openai_provider.py:147-154` retry log `extra={attempt, reason, retry_in_seconds}` (no payload).
- `openai_provider.py:159-171` back-off `base * 2**(attempt-1)`; `Retry-After` seconds capped, HTTP-date → fallback.
- `shared/embeddings/metrics.py:5-16` `Counter(..., ["outcome"])` + `Histogram` latency.
- `shared/embeddings/factory.py:20-36` factory + `ValueError` for unknown value.
- `tests/test_openai_embedding_provider.py:1-60` style: `make_provider(handler, retry_base_seconds=0.0, transport=httpx.MockTransport(handler))`, `seen_requests` list, `asyncio.run`.

## Anthropic Messages API (claude-api skill)
- Endpoint `POST https://api.anthropic.com/v1/messages`; headers `x-api-key`, `anthropic-version: 2026-10-21`, `content-type: application/json` (curl/examples.md "Required Headers").
- Body: `model`, `max_tokens`, optional `system` (string), `messages: [{"role": "user", "content": str}]`.
- JSON output: `output_config: {"format": {"type": "json_schema", "schema": {...}}}`; deprecated `output_format` must not be used; "guarantees the first text block is valid JSON" (python/claude-api/tool-use.md "Raw Schema"). Haiku 5.5 supports structured outputs (tool-use-concepts.md § Structured Outputs "Supported models").
- Schema limits: object/array/string/integer/number/boolean/null, `enum`, `const`, `anyOf`...; `additionalProperties: false` required for all objects; NOT supported: `minimum/maximum`, `minLength/maxLength`, recursive schemas.
- With structured outputs: `stop_reason: "refusal"` → output may not match schema; `stop_reason: "max_tokens"` → output may be incomplete.
- Forced `tool_choice` not needed (structured outputs replaces "forced tool for JSON"); prefill → 400 on Haiku 5.5.
- Model id `claude-haiku-5-5` exact, no date suffix (model-migration.md § Haiku 5.5). Haiku 5.5: thinking ON by default (adaptive) → response may begin with `thinking` blocks: read content blocks by `type`, not `content[0]`; thinking counts toward `max_tokens` (a tiny cap can end with `stop_reason: "max_tokens"` before any text); `effort` default `medium`, `low` recommended for classification; `temperature/top_p/top_k` → 400 on API version 2026-10-21; no server-side refusal fallback (`fallbacks` → 400).
- Errors (shared/error-codes.md): 400 invalid_request, 401 authentication, 402 billing, 403 permission, 404 not_found (bad model), 413 request_too_large → not retryable; 429 rate_limit retryable EXCEPT spend cap (no `retry-after`, `error.details.error_code == "enforced_spend_limit_reached"`); 500 api_error, 529 overloaded_error → retry with exponential back-off; `retry-after` header seconds. SDK default retries 408/409/429/5xx + connection errors unless `x-should-retry` says otherwise (SKILL.md "Client config").
- Response: `content: [{"type": "thinking", ...}, {"type": "text", "text": "..."}]`, `stop_reason` (`end_turn` | `max_tokens` | `refusal` | ...), `request-id` response header / body `request_id` on errors.
- Skill default is the official SDK; raw HTTP only when explicitly asked — the task brief explicitly asks for "anthropic adapter over plain httpx".

## Contracts (feature contracts.md "Shared provider interfaces")
- `LlmUnavailableError`, `LlmResponseError` ("reply not valid against the requested schema"), `LlmClient.complete_json(system, user, schema: dict, max_tokens: int) -> dict`, `create_llm_client(settings)`; values `fake | anthropic` (default fake).
- Settings `llm_provider="fake"`, `llm_model="claude-haiku-5-5"`, `llm_api_key=""`, `llm_base_url`, `llm_timeout_seconds=15.0` (no default given for `llm_base_url` → spec sets `https://api.anthropic.com`).
- `docs/CONTRACTS.md:140-155` "Shared interfaces" table (last row CRM updater :154), signatures :156-168.
- decisions.md: "LLM provider: Anthropic Messages API adapter + deterministic fake (default); model `claude-haiku-5-5`".

## Rules that bite
- `.claude/rules/python-services.md`: network calls always pass a timeout; new external dependency only through `create_<thing>(settings)`; no `os.environ`; no `except Exception:` in feature code; logs via `get_logger(__name__)` + `extra`.
- `.claude/scripts/repo-checks.sh:34-40` greps added lines for `print(`, `os.environ`, `except Exception:`.
- `scripts/check_repository_structure.py:51-55` shared code must not import a service.
- `shared/telemetry/logging_setup.py:73-74` `get_logger` = `logging.getLogger` → `caplog` works.
- T02 secret guard (contracts.md) checks `change-me` defaults; `llm_api_key=""` is not one, so the anthropic branch must fail fast itself on a blank key.

## Callers (NOT changed here)
- T14 `LlmCallAnalyzer(llm_client, fallback=KeywordCallAnalyzer())` in `services/post_call_processor/analysis/` (wave 3), called from `prepare()` (T04/T11), i.e. outside any DB transaction.
