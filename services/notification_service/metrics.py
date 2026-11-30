"""Prometheus metrics for the notification service (shown on the worker's /metrics port)."""

from prometheus_client import Counter

NOTIFICATIONS_SENT = Counter(
    "notifications_sent_total",
    "Notifications we tried to send, by channel and result (sent / failed / unknown)",
    ["channel", "status"],
)

NOTIFICATION_ALERTS = Counter(
    "notification_alerts_total",
    "alert.raised events turned into support e-mails, by severity and result (sent / failed / skipped)",
    ["severity", "status"],
)

NOTIFICATION_SEND_RETRIES = Counter(
    "notification_send_retries_total",
    "Extra send attempts after a temporary provider error, by channel",
    ["channel"],
)


NOTIFICATION_DELIVERY_SKIPS = Counter(
    "notification_delivery_skips_total",
    "Deliveries skipped by status, missing/invalid tenant, or late result",
    ["reason"],
)
