"""
Live human-handoff heads-up: call.transfer_requested -> e-mail to the tenant's support team.

The support team must know WHILE the transfer is happening (who is coming through
and why), not only after the call ends (that later note is `transferred_call_note`).

WHY here and not in the call-lifecycle worker (where it lived before):
    - every notification text lives in ONE place, notification_templates.py of this
      service; the lifecycle worker would have to copy the template or import
      another service's module (services never import each other here)
    - this service already knows how to find the support address (tenant alert
      e-mail, else the platform one) and how to save notification.requested
    - the call-lifecycle worker stays focused on the call's own status
The event is small and handled in the same consumer group as call.finalized, so it
is delivered within seconds - fast enough for an e-mail heads-up.

Runs inside the base consumer's transaction: the processed_events row and the
notification.requested outbox row commit together, so a redelivered
call.transfer_requested never sends a second e-mail.
"""

from uuid import UUID

import asyncpg

from shared.config import Settings
from shared.events import DomainEvent
from shared.telemetry.logging_setup import get_logger

from services.post_call_processor import repository
from services.post_call_processor.metrics import POST_CALL_NOTIFICATIONS
from services.post_call_processor.notifications import plan_human_handoff_alert, request_notifications

logger = get_logger(__name__)


async def send_handoff_heads_up(
    event: DomainEvent, connection: asyncpg.Connection, settings: Settings
) -> None:
    """Ask the notification service to tell support that a caller is being handed over now."""
    tenant_id = event.tenant_id
    contact = await repository.get_handoff_contact(
        connection, tenant_id, event.call_id, parse_uuid_or_none(event.payload.get("customer_id"))
    )
    customer_name = contact["customer_name"] if contact else None
    customer_phone = (contact["customer_phone"] or contact["customer_phone_number"]) if contact else None

    support_email = (
        await repository.get_tenant_alert_email(connection, tenant_id) or settings.support_team_email
    )
    alert = plan_human_handoff_alert(
        str(event.call_id), customer_name, customer_phone, event.payload.get("reason"), support_email
    )
    await request_notifications(event, connection, [alert], settings.service_name)

    POST_CALL_NOTIFICATIONS.labels(alert.template).inc()
    logger.info(
        "human handoff heads-up requested",
        extra={
            "tenant_id": tenant_id,
            "call_id": event.call_id,
            "transfer_id": event.payload.get("transfer_id"),
        },
    )


def parse_uuid_or_none(value) -> UUID | None:
    """
    The payload's customer_id as a UUID, or None. A malformed id must not make the
    SQL fail: that would retry and dead-letter the event and support would never hear.
    """
    if not value:
        return None
    try:
        return UUID(str(value))
    except ValueError:
        return None
