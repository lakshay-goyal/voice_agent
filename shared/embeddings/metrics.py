"""Prometheus metrics for calls to an embedding API (shown on the /metrics page of the calling service)."""

from prometheus_client import Counter, Histogram

# Every HTTP attempt to the embeddings API: outcome = ok | retry | auth_error | client_error | failed.
EMBEDDING_API_REQUESTS_TOTAL = Counter(
    "embedding_api_requests_total",
    "HTTP attempts to the OpenAI-compatible embeddings API",
    ["outcome"],
)

EMBEDDING_API_LATENCY_SECONDS = Histogram(
    "embedding_api_latency_seconds",
    "Time for one successful embeddings API call (one batch)",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
