"""Prometheus metrics for the Alertmanager webhook (shown on the API's /metrics page)."""

from prometheus_client import Counter

ALERTMANAGER_ALERTS_RECEIVED = Counter(
    "api_alertmanager_alerts_received_total",
    "Alerts received from Alertmanager",
    ["outcome"],  # outcome: raised | duplicate | resolved_ignored
)
