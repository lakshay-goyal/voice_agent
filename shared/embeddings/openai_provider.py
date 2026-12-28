"""
OpenAIEmbeddingProvider - embeddings from any OpenAI-compatible HTTP API.

Locally it talks to our own `embedding-service` (services/embedding_service,
model sentence-transformers/all-MiniLM-L6-v2, 384 dimensions). The SAME class
works unchanged against the real OpenAI API - only configuration changes:

    EMBEDDING_PROVIDER=openai
    OPENAI_BASE_URL=https://api.openai.com/v1
    OPENAI_API_KEY=sk-...
    EMBEDDING_MODEL=text-embedding-3-small
    EMBEDDING_DIMENSIONS=384      # text-embedding-3-* can shorten vectors to any size;
                                  # must match knowledge_chunks.embedding vector(384)

Wire format (POST {base_url}/embeddings):
    request : {"input": [texts], "model": "...", "dimensions": 384, "encoding_format": "float"}
    response: {"data": [{"index": 0, "embedding": [...]}, ...], "model": "...", "usage": {...}}

Reliability:
  - texts are sent in batches of at most `max_batch_size`;
  - every HTTP call has a timeout;
  - 429 (rate limit), 5xx and network errors are retried with exponential
    back-off (honouring a `Retry-After` header);
  - 401/403 fail at once with a clear "check OPENAI_API_KEY" message - retrying
    a wrong key never helps.
"""

import asyncio
import time

import httpx

from shared.embeddings.base import EmbeddingProvider, EmbeddingProviderError
from shared.embeddings.metrics import EMBEDDING_API_LATENCY_SECONDS, EMBEDDING_API_REQUESTS_TOTAL
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
AUTHENTICATION_STATUS_CODES = {401, 403}
MAX_RETRY_AFTER_SECONDS = 30.0
DEFAULT_MAX_ATTEMPTS = 4


class EmbeddingAuthenticationError(EmbeddingProviderError):
    """The API rejected our key (401/403). Retrying will not help."""


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """Calls POST {base_url}/embeddings (OpenAI format) with httpx."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        dimensions: int,
        timeout_seconds: float = 10.0,
        max_batch_size: int = 64,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_base_seconds: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key:
            raise EmbeddingAuthenticationError(
                "EMBEDDING_PROVIDER=openai needs OPENAI_API_KEY. Use EMBEDDING_PROVIDER=hashing for offline runs."
            )
        if dimensions <= 0 or max_batch_size <= 0 or max_attempts <= 0:
            raise ValueError("dimensions, max_batch_size and max_attempts must be positive")
        self.embeddings_url = base_url.rstrip("/") + "/embeddings"
        self._api_key = api_key
        self._model = model
        self._dimensions = dimensions
        self.timeout_seconds = timeout_seconds
        self.max_batch_size = max_batch_size
        self.max_attempts = max_attempts
        self.retry_base_seconds = retry_base_seconds
        self._transport = transport  # tests pass httpx.MockTransport here

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def model_name(self) -> str:
        return self._model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        with tracer.start_as_current_span("embeddings openai embed") as span:
            span.set_attribute("embedding.model", self._model)
            span.set_attribute("embedding.text_count", len(texts))
            vectors: list[list[float]] = []
            # One client (= one connection pool) for all batches of this call.
            async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self._transport) as client:
                for batch in split_into_batches(texts, self.max_batch_size):
                    vectors.extend(await self._embed_batch(client, batch))
            return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        request_body = {
            "input": batch,
            "model": self._model,
            "dimensions": self._dimensions,
            "encoding_format": "float",
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}

        for attempt in range(1, self.max_attempts + 1):
            started_at = time.perf_counter()
            try:
                response = await client.post(self.embeddings_url, json=request_body, headers=headers)
            except httpx.TransportError as error:  # timeouts, refused connections, ...
                failure_reason = f"network error: {type(error).__name__}"
                retry_delay = self._backoff_seconds(attempt)
            else:
                if response.status_code == 200:
                    EMBEDDING_API_REQUESTS_TOTAL.labels(outcome="ok").inc()
                    EMBEDDING_API_LATENCY_SECONDS.observe(time.perf_counter() - started_at)
                    return parse_embedding_response(read_json_body(response), len(batch), self._dimensions)
                if response.status_code in AUTHENTICATION_STATUS_CODES:
                    EMBEDDING_API_REQUESTS_TOTAL.labels(outcome="auth_error").inc()
                    raise EmbeddingAuthenticationError(
                        f"The embeddings API at {self.embeddings_url} rejected the API key "
                        f"(HTTP {response.status_code}). Check OPENAI_API_KEY."
                    )
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    EMBEDDING_API_REQUESTS_TOTAL.labels(outcome="client_error").inc()
                    raise EmbeddingProviderError(
                        f"The embeddings API refused the request (HTTP {response.status_code}): "
                        f"{read_error_message(response)}"
                    )
                failure_reason = f"HTTP {response.status_code}"
                retry_delay = self._retry_delay_from_response(response, attempt)

            if attempt == self.max_attempts:
                EMBEDDING_API_REQUESTS_TOTAL.labels(outcome="failed").inc()
                raise EmbeddingProviderError(
                    f"The embeddings API failed {self.max_attempts} times (last: {failure_reason})"
                )
            EMBEDDING_API_REQUESTS_TOTAL.labels(outcome="retry").inc()
            logger.warning(
                "Embeddings API call failed, retrying",
                extra={
                    "attempt": attempt,
                    "reason": failure_reason,
                    "retry_in_seconds": round(retry_delay, 2),
                },
            )
            await asyncio.sleep(retry_delay)

        raise EmbeddingProviderError("unreachable")  # the loop always returns or raises

    def _backoff_seconds(self, attempt: int) -> float:
        """0.5s, 1s, 2s, ... (doubles each attempt)."""
        return self.retry_base_seconds * (2 ** (attempt - 1))

    def _retry_delay_from_response(self, response: httpx.Response, attempt: int) -> float:
        """Use the server's Retry-After (seconds) when it sends one, else our back-off."""
        retry_after = response.headers.get("retry-after")
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), MAX_RETRY_AFTER_SECONDS)
            except ValueError:
                pass  # an HTTP date instead of seconds: fall back to our own back-off
        return self._backoff_seconds(attempt)


def split_into_batches(texts: list[str], max_batch_size: int) -> list[list[str]]:
    """[a, b, c, d, e] with size 2 -> [[a, b], [c, d], [e]]."""
    batches = []
    for start in range(0, len(texts), max_batch_size):
        batches.append(texts[start : start + max_batch_size])
    return batches


def read_json_body(response: httpx.Response) -> dict:
    """A 200 that is not JSON (e.g. a proxy's HTML page) is a provider failure like any other."""
    try:
        body = response.json()
    except ValueError as error:
        raise EmbeddingProviderError("the embeddings API answered with something that is not JSON") from error
    if not isinstance(body, dict):
        raise EmbeddingProviderError("the embeddings API answered with an unexpected JSON shape")
    return body


def parse_embedding_response(body: dict, expected_count: int, expected_dimensions: int) -> list[list[float]]:
    """
    Pull the vectors out of an OpenAI response, in INPUT order.

    The API returns an `index` per item; we sort by it instead of trusting the
    list order, and check count + length so a wrong model/config fails loudly
    instead of writing broken vectors into pgvector.
    """
    items = body.get("data")
    if not isinstance(items, list) or len(items) != expected_count:
        raise EmbeddingProviderError(f"expected {expected_count} embeddings in the response")
    ordered_items = sorted(items, key=lambda item: item["index"])
    vectors = []
    for item in ordered_items:
        vector = item.get("embedding")
        if not isinstance(vector, list) or len(vector) != expected_dimensions:
            raise EmbeddingProviderError(
                f"the embeddings API returned a vector that is not {expected_dimensions} numbers long "
                "(check EMBEDDING_MODEL / EMBEDDING_DIMENSIONS)"
            )
        vectors.append([float(value) for value in vector])
    return vectors


def read_error_message(response: httpx.Response) -> str:
    """The `error.message` of an OpenAI error body, or a short piece of the raw text."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return str(body["error"].get("message", ""))[:200]
    return str(body)[:200]
