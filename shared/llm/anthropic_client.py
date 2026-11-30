"""Anthropic Messages adapter with bounded attempts and content-free diagnostics."""

import asyncio
import json
import math
import time

import httpx

from shared.llm.base import LlmClient, LlmResponseError, LlmUnavailableError
from shared.llm.metrics import LLM_REQUEST_LATENCY_SECONDS, LLM_REQUESTS_TOTAL
from shared.llm.schema_check import check_request, find_schema_errors
from shared.telemetry import get_logger, get_tracer

ANTHROPIC_VERSION = "2026-10-21"
RETRYABLE_STATUS_CODES = frozenset({408, 409, 429})
AUTHENTICATION_STATUS_CODES = frozenset({401, 403})
MAX_RETRY_AFTER_SECONDS = 10.0
SPEND_LIMIT_ERROR_CODE = "enforced_spend_limit_reached"
logger = get_logger(__name__)
tracer = get_tracer(__name__)


class AnthropicLlmClient(LlmClient):
    """A fresh HTTP pool per completion keeps concurrent calls independent."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_attempts: int = 3,
        retry_base_seconds: float = 0.5,
        effort: str = "low",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key.strip():
            raise ValueError("Anthropic requires LLM_API_KEY")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive and finite")
        if not math.isfinite(retry_base_seconds) or retry_base_seconds < 0:
            raise ValueError("retry_base_seconds must be nonnegative and finite")
        self._messages_url = base_url.rstrip("/") + "/v1/messages"
        self._api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max_attempts
        self.retry_base_seconds = retry_base_seconds
        self.effort = effort
        self._transport = transport

    @property
    def messages_url(self) -> str:
        return self._messages_url

    def retry_delay_seconds(self, attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                seconds = float(retry_after)
            except ValueError:
                pass
            else:
                if math.isfinite(seconds):
                    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECONDS)
        return self.retry_base_seconds * 2 ** (attempt - 1)

    async def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        check_request(user, schema, max_tokens)
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        }
        if system.strip():
            body["system"] = system
        headers = {"x-api-key": self._api_key, "anthropic-version": ANTHROPIC_VERSION}
        with tracer.start_as_current_span("llm.complete_json") as span:
            span.set_attribute("llm.provider", "anthropic")
            span.set_attribute("llm.model", self.model)
            async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self._transport) as client:
                for attempt in range(1, self.max_attempts + 1):
                    span.set_attribute("llm.attempts", attempt)
                    started_at = time.perf_counter()
                    metadata = {"llm_provider": "anthropic", "model": self.model, "attempt": attempt}
                    retry_after = None
                    body_unreadable = False
                    response = None
                    try:
                        # httpx phase timeouts alone do not stop a slow-drip response.
                        async with asyncio.timeout(self.timeout_seconds):
                            # Keep status and headers even when compressed content is corrupt.
                            async with client.stream(
                                "POST",
                                self.messages_url,
                                json=body,
                                headers=headers,
                                timeout=self.timeout_seconds,
                            ) as response:
                                metadata["status_code"] = response.status_code
                                metadata["request_id"] = response.headers.get("request-id")
                                if response.status_code in AUTHENTICATION_STATUS_CODES:
                                    _record_attempt("auth_error", metadata)
                                    raise LlmUnavailableError(
                                        _failure_message(metadata) + "; check LLM_API_KEY"
                                    )
                                try:
                                    await response.aread()
                                except httpx.DecodingError:
                                    body_unreadable = True
                    except (httpx.TransportError, TimeoutError) as error:
                        metadata["error_type"] = type(error).__name__
                        if response is None or response.status_code == 200:
                            response = None
                        else:
                            # Known HTTP failures retain their retry policy even if the body times out.
                            body_unreadable = True
                    if response is not None:
                        if response.status_code == 200:
                            try:
                                if body_unreadable:
                                    raise LlmResponseError("LLM reply invalid: $: invalid content encoding")
                                reply = parse_reply(response, schema)
                            except LlmResponseError:
                                _record_attempt("invalid_reply", metadata)
                                raise
                            _record_attempt("ok", metadata)
                            LLM_REQUEST_LATENCY_SECONDS.labels(provider="anthropic").observe(
                                time.perf_counter() - started_at
                            )
                            return reply
                        error_body = {} if body_unreadable else read_error_details(response)
                        error_type = error_body.get("type")
                        if isinstance(error_type, str):
                            metadata["error_type"] = error_type
                        if not should_retry(response, error_body):
                            _record_attempt("client_error", metadata)
                            raise LlmUnavailableError(_failure_message(metadata))
                        retry_after = response.headers.get("retry-after")
                    if attempt == self.max_attempts:
                        _record_attempt("failed", metadata)
                        raise LlmUnavailableError(_failure_message(metadata)) from None
                    delay = self.retry_delay_seconds(attempt, retry_after)
                    _record_attempt("retry", {**metadata, "retry_in_seconds": delay})
                    await asyncio.sleep(delay)
        raise LlmUnavailableError("LLM attempts exhausted")


def _record_attempt(outcome: str, metadata: dict) -> None:
    LLM_REQUESTS_TOTAL.labels(provider="anthropic", outcome=outcome).inc()
    logger.log(30 if outcome == "retry" else 20, "LLM request attempt ended", extra=metadata)


def _failure_message(metadata: dict) -> str:
    return (
        f"LLM API unavailable: status={metadata.get('status_code')}, "
        f"error_type={metadata.get('error_type')}, request_id={metadata.get('request_id')}, "
        f"after {metadata['attempt']} attempts"
    )


def read_error_details(response: httpx.Response) -> dict:
    """Read structured error metadata only; the API's message may echo a prompt."""
    try:
        body = response.json()
    except ValueError:
        return {}
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return body["error"]
    return {}


def should_retry(response: httpx.Response, error: dict) -> bool:
    details = error.get("details")
    if (
        response.status_code == 429
        and isinstance(details, dict)
        and details.get("error_code") == SPEND_LIMIT_ERROR_CODE
    ):
        return False
    preference = response.headers.get("x-should-retry", "").strip().lower()
    if preference == "false":
        return False
    if preference == "true":
        return True
    return response.status_code in RETRYABLE_STATUS_CODES or response.status_code >= 500


def parse_reply(response: httpx.Response, schema: dict) -> dict:
    """Accept only a completed response's first text block, then validate its object."""
    try:
        body = response.json()
    except ValueError:
        raise LlmResponseError("LLM reply invalid: $: invalid JSON body") from None
    if not isinstance(body, dict) or body.get("stop_reason") not in ("end_turn", "stop_sequence"):
        raise LlmResponseError("LLM reply invalid: $: incomplete response")
    content = body.get("content")
    if not isinstance(content, list):
        raise LlmResponseError("LLM reply invalid: $: missing content")
    text = next(
        (block.get("text") for block in content if isinstance(block, dict) and block.get("type") == "text"),
        None,
    )
    if not isinstance(text, str):
        raise LlmResponseError("LLM reply invalid: $: missing text")
    try:
        reply = json.loads(text)
    except ValueError:
        raise LlmResponseError("LLM reply invalid: $: invalid JSON text") from None
    errors = find_schema_errors(reply, schema)
    if errors:
        raise LlmResponseError("LLM reply invalid: " + "; ".join(errors))
    return reply
