"""Unit tests for the commerce webhook normalizer (webhook -> business envelope). No database needed."""

from uuid import UUID

import pytest

from services.api_service.commerce_webhooks.normalizer import (
    InvalidCommerceWebhookError,
    domain_event_type_for,
    normalize_commerce_webhook,
)
from services.api_service.commerce_webhooks.schemas import CommerceWebhook
from services.api_service.commerce_webhooks.service import metric_label_for
from shared.events.event_types import EventType


def make_webhook(webhook_type: str, data: dict) -> CommerceWebhook:
    return CommerceWebhook.model_validate(
        {
            "event_id": "evt_1",
            "type": webhook_type,
            "store_id": "acme-store",
            "occurred_at": "2026-11-26T10:00:00+00:00",
            "data": data,
        }
    )


@pytest.mark.parametrize(
    ("webhook_type", "expected_event_type"),
    [
        ("order.delayed", EventType.COMMERCE_ORDER_DELAYED),
        ("refund.requested", EventType.COMMERCE_REFUND_REQUESTED),
        ("order.shipped", EventType.COMMERCE_ORDER_SHIPPED),
    ],
)
def test_known_webhook_types_map_to_commerce_events(webhook_type, expected_event_type):
    assert domain_event_type_for(webhook_type) == expected_event_type


def test_order_delayed_becomes_envelope_with_details():
    webhook = make_webhook(
        "order.delayed",
        {
            "order_id": "ORD-1001",
            "customer_phone": "+15550000001",
            "customer_name": "Alice",
            "new_eta": "2026-12-10",
        },
    )

    envelope = normalize_commerce_webhook(webhook)

    assert envelope is not None
    assert envelope.event_type == "commerce.order_delayed"
    assert envelope.order_id == "ORD-1001"
    assert envelope.customer_phone == "+15550000001"
    # Everything except order id + phone ends up in details.
    assert envelope.details == {"customer_name": "Alice", "new_eta": "2026-12-10"}


def test_payload_matches_contract_with_and_without_customer():
    webhook = make_webhook("order.shipped", {"order_id": "ORD-1002", "customer_phone": "+15550000002"})
    envelope = normalize_commerce_webhook(webhook)
    customer_id = UUID("11111111-1111-1111-1111-111111111111")

    payload = envelope.to_payload(customer_id)
    assert set(payload) == {
        "provider_event_id",
        "store_id",
        "order_id",
        "customer_id",
        "customer_phone",
        "details",
    }
    assert payload["provider_event_id"] == "evt_1"
    assert payload["store_id"] == "acme-store"
    assert payload["customer_id"] == str(customer_id)

    assert envelope.to_payload(None)["customer_id"] is None


def test_unknown_webhook_type_is_ignored():
    webhook = make_webhook("customer.updated", {"customer_phone": "+15550000001"})
    assert normalize_commerce_webhook(webhook) is None
    assert metric_label_for("customer.updated") == "unknown"
    assert metric_label_for("order.shipped") == "order.shipped"


def test_known_type_without_order_id_is_rejected():
    webhook = make_webhook("refund.requested", {"customer_phone": "+15550000001"})
    with pytest.raises(InvalidCommerceWebhookError):
        normalize_commerce_webhook(webhook)


def test_body_without_event_id_fails_validation():
    with pytest.raises(ValueError):
        CommerceWebhook.model_validate({"type": "order.shipped", "store_id": "acme-store", "data": {}})
