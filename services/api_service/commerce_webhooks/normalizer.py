"""
Commerce webhook -> business envelope (diagram: "Webhook/Event Normalizer" -> "Business envelope").

Every store names its events differently ("order.delayed", "orders/updated", ...).
This module turns OUR store's webhook into one of our own event types, so the
rest of the system (workflow engine, audit, ...) only knows `commerce.*` events.

Pure logic, no database: easy to unit test (tests/test_commerce_normalizer.py).
"""

from dataclasses import dataclass, field
from uuid import UUID

from services.api_service.commerce_webhooks.schemas import CommerceWebhook
from shared.events.event_types import EventType

# Webhook "type" from the store -> our domain event type.
COMMERCE_EVENT_TYPE_BY_WEBHOOK_TYPE: dict[str, str] = {
    "order.delayed": EventType.COMMERCE_ORDER_DELAYED,
    "refund.requested": EventType.COMMERCE_REFUND_REQUESTED,
    "order.shipped": EventType.COMMERCE_ORDER_SHIPPED,
}

# These data fields have their own place in the payload; everything else goes into "details".
TOP_LEVEL_DATA_FIELDS = {"order_id", "customer_phone"}


class InvalidCommerceWebhookError(ValueError):
    """A known webhook type is missing a field we need (order id or phone)."""


@dataclass
class BusinessEnvelope:
    """A commerce webhook translated into our own words, ready to become a DomainEvent."""

    event_type: str
    provider_event_id: str
    store_id: str
    order_id: str
    customer_phone: str
    details: dict = field(default_factory=dict)

    def to_payload(self, customer_id: UUID | None) -> dict:
        """The event payload from docs/CONTRACTS.md (customer_id is matched later, in the database)."""
        return {
            "provider_event_id": self.provider_event_id,
            "store_id": self.store_id,
            "order_id": self.order_id,
            "customer_id": str(customer_id) if customer_id else None,
            "customer_phone": self.customer_phone,
            "details": self.details,
        }


def domain_event_type_for(webhook_type: str) -> str | None:
    """Our event type for a webhook type, or None if we do not act on that type."""
    return COMMERCE_EVENT_TYPE_BY_WEBHOOK_TYPE.get(webhook_type)


def normalize_commerce_webhook(webhook: CommerceWebhook) -> BusinessEnvelope | None:
    """
    Returns None for webhook types we do not handle (they are kept in the inbox only).
    Raises InvalidCommerceWebhookError when a handled type lacks the order id or phone.
    """
    event_type = domain_event_type_for(webhook.type)
    if event_type is None:
        return None

    order_id = webhook.data.order_id
    customer_phone = webhook.data.customer_phone
    if not order_id or not customer_phone:
        raise InvalidCommerceWebhookError(
            f"Webhook '{webhook.type}' needs data.order_id and data.customer_phone"
        )

    all_data = webhook.data.model_dump(exclude_none=True)
    details = {}
    for key, value in all_data.items():
        if key not in TOP_LEVEL_DATA_FIELDS:
            details[key] = value

    return BusinessEnvelope(
        event_type=event_type,
        provider_event_id=webhook.event_id,
        store_id=webhook.store_id,
        order_id=order_id,
        customer_phone=customer_phone,
        details=details,
    )
