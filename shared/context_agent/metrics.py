"""Prometheus metrics for questions to the context agent (no tenant label: too many time series)."""

from prometheus_client import Counter, Histogram

CONTEXT_AGENT_QUESTIONS_TOTAL = Counter(
    "context_agent_questions_total",
    "Questions sent to the context agent",
    ["outcome"],  # outcome: answered | not_answered | timed_out | unavailable | cancelled
)

CONTEXT_AGENT_SECONDS = Histogram(
    "context_agent_seconds",
    "How long one question took, including failed ones (the caller is waiting on the phone!)",
    ["outcome"],
    buckets=(0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 6, 8),
)
