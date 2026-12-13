"""
Prometheus metrics for the tool gateway (shown on the API's /metrics page).

Labels are tool name + outcome only. The tenant id is NOT a label (one time
series per tenant would explode as tenants grow); it is on the trace spans.
"""

from prometheus_client import Counter, Histogram

TOOL_CALLS_TOTAL = Counter(
    "tool_calls_total",
    "Tool calls handled by the tool gateway",
    ["tool_name", "outcome"],  # outcome: succeeded | failed | timed_out | denied | duplicate
)

TOOL_CALL_SECONDS = Histogram(
    "tool_call_duration_seconds",
    "How long a tool needed to answer (the caller is waiting on the phone!)",
    ["tool_name", "outcome"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8),
)

TOOL_AUTHORIZATION_DENIED_TOTAL = Counter(
    "tool_authorization_denied_total",
    "Tool calls refused by the gateway before execution",
    [
        "tool_name",
        "reason",
    ],  # reason: no_tenant_permission | tenant_denied | not_enabled_for_agent | authorization_error
)
