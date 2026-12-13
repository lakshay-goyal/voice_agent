"""
Commerce webhook handling (diagram: "Other provider events" -> Application API -> "Business envelope").

Steps for one webhook, all in ONE database transaction:
  1. Find the tenant from the store id via `tenant_integrations` (trusted mapping).
     Unknown store -> UnknownStoreError (the route answers 403).
  2. Save the raw webhook in the inbox with key "commerce:<event_id>".
     Already there -> the store retried; we answer 202 again but do nothing.
  3. Unknown webhook type -> kept in the inbox only (no event).
  4. Match our customer by (tenant, phone) - may be None.
  5. Save a `commerce.*` event to the outbox. The outbox relay publishes it later,
     and the workflow engine turns it into a call job.
Because inbox + event are in one transaction, we can never store the webhook
but lose the event (or the other way round).
"""

from dataclasses import dataclass
from uuid import UUID

import asyncpg

from services.api_service.commerce_webhooks import repository
from services.api_service.commerce_webhooks.metrics import COMMERCE_WEBHOOKS_RECEIVED
from services.api_service.commerce_webhooks.normalizer import (
    BusinessEnvelope,
    domain_event_type_for,
    normalize_commerce_webhook,
)
from services.api_service.commerce_webhooks.schemas import CommerceWebhook
from services.api_service.webhooks.inbox import save_to_inbox
from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

COMMERCE_PROVIDER = "commerce"

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class UnknownStoreError(Exception):
    """The webhook names a store that no tenant has connected."""


@dataclass
class CommerceWebhookOutcome:
    """What happened to one webhook (for the response, logs and metrics)."""

    status: str  # "new" | "duplicate" | "ignored"
    tenant_id: UUID
    event_id: str | None = None  # our DomainEvent id, when one was created


def metric_label_for(webhook_type: str) -> str:
    """Only known types become metric labels, so a bad sender cannot create endless label values."""
    if domain_event_type_for(webhook_type) is None:
        return "unknown"
    return webhook_type


class CommerceWebhookService:
    """Turns one verified commerce webhook into inbox row + business event."""

    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings

    async def handle(self, webhook: CommerceWebhook, raw_payload: dict) -> CommerceWebhookOutcome:
        # Pure translation first: a malformed known webhook is rejected before we store anything.
        envelope = normalize_commerce_webhook(webhook)
        metric_label = metric_label_for(webhook.type)

        with tracer.start_as_current_span("commerce_webhook.handle") as span:
            span.set_attribute("commerce.webhook_type", metric_label)
            span.set_attribute("commerce.provider_event_id", webhook.event_id)

            async with self.database.transaction() as connection:
                tenant_id = await repository.find_tenant_for_store(connection, webhook.store_id)
                if tenant_id is None:
                    COMMERCE_WEBHOOKS_RECEIVED.labels(metric_label, "unknown_store").inc()
                    raise UnknownStoreError("No tenant is connected to this store")
                span.set_attribute("tenant_id", str(tenant_id))

                is_new = await save_to_inbox(
                    connection,
                    provider_event_key=f"commerce:{webhook.event_id}",
                    message_type=webhook.type,
                    raw_payload=raw_payload,
                    tenant_id=tenant_id,
                    provider=COMMERCE_PROVIDER,
                )
                if not is_new:
                    outcome = CommerceWebhookOutcome(status="duplicate", tenant_id=tenant_id)
                elif envelope is None:
                    outcome = CommerceWebhookOutcome(status="ignored", tenant_id=tenant_id)
                else:
                    event = await self._save_business_event(connection, tenant_id, envelope)
                    outcome = CommerceWebhookOutcome(
                        status="new", tenant_id=tenant_id, event_id=event.event_id
                    )

        # Count + log only after the commit succeeded.
        COMMERCE_WEBHOOKS_RECEIVED.labels(metric_label, outcome.status).inc()
        logger.info(
            "Commerce webhook processed",
            extra={
                "tenant_id": str(tenant_id),
                "provider_event_id": webhook.event_id,
                "webhook_type": metric_label,
                "outcome": outcome.status,
                "event_id": outcome.event_id,
            },
        )
        return outcome

    async def _save_business_event(
        self, connection: asyncpg.Connection, tenant_id: UUID, envelope: BusinessEnvelope
    ) -> DomainEvent:
        customer_id = await repository.find_customer_id_by_phone(
            connection, tenant_id, envelope.customer_phone
        )
        # A new correlation id (the DomainEvent default): this webhook starts a new "story"
        # (e.g. delayed order -> call job -> call), and every follow-up event will carry it.
        event = DomainEvent(
            event_type=envelope.event_type,
            source_service=self.settings.service_name,
            tenant_id=str(tenant_id),
            payload=envelope.to_payload(customer_id),
        )
        await save_event_to_outbox(connection, event)
        return event
