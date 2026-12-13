"""Count provider attempts and time successful structured completions without content labels."""

from prometheus_client import Counter, Histogram

LLM_REQUESTS_TOTAL = Counter("llm_requests_total", "HTTP attempts to the LLM API", ["provider", "outcome"])
LLM_REQUEST_LATENCY_SECONDS = Histogram(
    "llm_request_latency_seconds",
    "Successful LLM API call time",
    ["provider"],
    buckets=(0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 30.0),
)
