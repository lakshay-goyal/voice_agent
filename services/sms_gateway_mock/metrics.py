"""Prometheus metrics of the SMS gateway mock (the local Twilio twin)."""

from prometheus_client import Counter, Gauge

# Every POST .../Messages.json, by outcome: queued | unauthorized | invalid
SMS_GATEWAY_MOCK_MESSAGES = Counter(
    "sms_gateway_mock_messages_total",
    "SMS send requests received by the Twilio-compatible mock",
    ["outcome"],
)

# How many messages the in-memory inbox holds right now (max 200).
SMS_GATEWAY_MOCK_STORED = Gauge(
    "sms_gateway_mock_stored_messages",
    "Messages currently kept in the mock's in-memory inbox",
)
