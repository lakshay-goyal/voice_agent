"""
Inbound e-mail handling: one verified webhook -> inbox row + customer_emails row + email.received.

Steps, all in ONE database transaction:
  1. Find the tenant from the mailbox the e-mail was sent TO (`tenant_integrations`,
     trusted mapping). Unknown mailbox -> UnknownMailboxError (the route answers 403).
  2. Save the webhook in the inbox with key "email:<event_id>".
     Already there -> the mail vendor retried; we answer 202 again but do nothing.
  3. Match the sender with exactly one customer of this tenant, or with nobody.
  4. Save the e-mail and an `email.received` event for the outbox.
"""

from dataclasses import dataclass
from uuid import UUID

import asyncpg

from services.api_service.email_webhooks import repository
from services.api_service.email_webhooks.metrics import EMAIL_WEBHOOKS_RECEIVED
from services.api_service.email_webhooks.schemas import EmailWebhook
from services.api_service.webhooks.inbox import save_to_inbox
from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

EMAIL_PROVIDER = "email"
EMAIL_MESSAGE_TYPE = "email.received"

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class UnknownMailboxError(Exception):
    """The e-mail was sent to an address that no tenant has connected."""


@dataclass
class EmailWebhookOutcome:
    """What happened to one webhook (for logs and metrics)."""

    status: str  # "new" | "duplicate"
    tenant_id: UUID
    email_id: UUID | None = None
    customer_id: UUID | None = None


def build_inbox_payload(webhook: EmailWebhook) -> dict:
    """
    What the inbox keeps for 30 days: everything except the e-mail text.

    The text lives in customer_emails only. A second copy would double the personal data
    we hold and would outlive the first one when a tenant or customer is deleted.
    """
    payload = webhook.model_dump(mode="json", by_alias=True, exclude={"text"})
    payload["stored_text_characters"] = len(webhook.text)
    return payload


class EmailWebhookService:
    """Saves one verified inbound e-mail for the tenant that owns the mailbox."""

    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings

    async def handle(self, webhook: EmailWebhook) -> EmailWebhookOutcome:
        with tracer.start_as_current_span("email_webhook.handle") as span:
            async with self.database.transaction() as connection:
                tenant_id = await repository.find_tenant_for_mailbox(connection, webhook.to_address)
                if tenant_id is None:
                    raise UnknownMailboxError("No tenant is connected to this mailbox")
                span.set_attribute("tenant_id", str(tenant_id))

                is_new = await save_to_inbox(
                    connection,
                    # With the tenant: one e-mail to two companies carries the same event id twice.
                    provider_event_key=f"email:{tenant_id}:{webhook.event_id}",
                    message_type=EMAIL_MESSAGE_TYPE,
                    raw_payload=build_inbox_payload(webhook),
                    tenant_id=tenant_id,
                    provider=EMAIL_PROVIDER,
                )
                outcome = EmailWebhookOutcome(status="duplicate", tenant_id=tenant_id)
                if is_new:
                    outcome = await self._save_email(connection, tenant_id, webhook)

        # Count + log only after the commit succeeded. No addresses and no text in logs.
        EMAIL_WEBHOOKS_RECEIVED.labels(outcome.status).inc()
        logger.info(
            "E-mail webhook processed",
            extra={
                "tenant_id": str(tenant_id),
                "outcome": outcome.status,
                "email_id": str(outcome.email_id) if outcome.email_id else None,
                "customer_matched": outcome.customer_id is not None,
            },
        )
        return outcome

    async def _save_email(
        self, connection: asyncpg.Connection, tenant_id: UUID, webhook: EmailWebhook
    ) -> EmailWebhookOutcome:
        customer_id = await self._match_customer(connection, tenant_id, webhook.from_address)
        email_id = await repository.insert_received_email(
            connection,
            tenant_id,
            customer_id,
            webhook.event_id,
            webhook.from_address,
            webhook.subject,
            webhook.text,
            webhook.received_at,
        )
        if email_id is None:
            # The inbox forgets after 30 days, the e-mail itself is kept longer.
            return EmailWebhookOutcome(status="duplicate", tenant_id=tenant_id)

        event = DomainEvent(
            event_type=EventType.EMAIL_RECEIVED,
            source_service=self.settings.service_name,
            tenant_id=str(tenant_id),
            payload={
                "email_id": str(email_id),
                "customer_id": str(customer_id) if customer_id else None,
                "subject": webhook.subject,
            },
        )
        await save_event_to_outbox(connection, event)
        return EmailWebhookOutcome("new", tenant_id, email_id, customer_id)

    async def _match_customer(
        self, connection: asyncpg.Connection, tenant_id: UUID, from_address: str
    ) -> UUID | None:
        """Two customers may share an address (a family, a company): then we do not guess."""
        customer_ids = await repository.find_customer_ids_by_email(connection, tenant_id, from_address)
        return customer_ids[0] if len(customer_ids) == 1 else None
