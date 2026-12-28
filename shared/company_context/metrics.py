"""Prometheus metrics for the company context in the prompt (no tenant label: one series per tenant explodes)."""

from prometheus_client import Counter

COMPANY_CONTEXT_LOOKUPS_TOTAL = Counter(
    "company_context_lookups_total",
    "Lookups of policies and caller memory at call start",
    ["outcome"],  # outcome: loaded | failed (the call went on without the block)
)
