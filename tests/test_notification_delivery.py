"""Prove the bounded notification attempt budget; no Docker needed."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.notification_service import delivery


def test_tp01_delivery_budget_is_under_reclaim_idle():
    assert delivery.SEND_TIMEOUT_SECONDS == 15.0
    assert (
        delivery.MAX_SEND_ATTEMPTS * delivery.SEND_TIMEOUT_SECONDS
        + delivery.FIRST_BACKOFF_SECONDS * (2 ** (delivery.MAX_SEND_ATTEMPTS - 1) - 1)
    ) == 46.5
