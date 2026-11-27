"""Prometheus metrics for the commerce mock (the fake store)."""

from prometheus_client import Counter

# Every API lookup, split by kind (order/product/search/customer) and outcome (found/not_found).
COMMERCE_MOCK_LOOKUPS = Counter(
    "commerce_mock_lookups_total",
    "Lookups answered by the fake commerce store",
    ["lookup", "outcome"],
)

# Every webhook we sent to the API, split by type and outcome (accepted/rejected/unreachable).
COMMERCE_MOCK_WEBHOOKS_SENT = Counter(
    "commerce_mock_webhooks_sent_total",
    "Signed commerce webhooks sent to the API",
    ["webhook_type", "outcome"],
)
