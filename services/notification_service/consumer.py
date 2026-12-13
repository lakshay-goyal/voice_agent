"""Claim → send → record notifications without holding a transaction during I/O.

Preparation commits a sending claim before contacting the provider, then records
its result and follow-up event in a second short transaction. Any non-pending
row prevents another delivery from resending. A crash after claim leaves sending
for the sweep to mark unknown; neither consumer hook writes notification state.
Recipients and provider errors are masked in logs.
"""

from collections.abc import Awaitable, Callable

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType, save_event_to_outbox
from shared.events.base_consumer import known_tenant_uuid
from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.notification_service import repository
from services.notification_service.alerts.templates import normalize_severity
from services.notification_service.channel_router import CHANNEL_EMAIL, NotificationChannelRouter
from services.notification_service.delivery import DeliveryResult, PreparedDelivery, deliver_with_retries
from services.notification_service.metrics import (
    NOTIFICATION_ALERTS,
    NOTIFICATION_DELIVERY_SKIPS,
    NOTIFICATION_SEND_RETRIES,
    NOTIFICATIONS_SENT,
)
from services.notification_service.notification_request import (
    NotificationRequest,
    request_from_alert_payload,
    request_from_notification_payload,
)
from services.notification_service.senders.factory import create_notification_sender
from services.notification_service.sms.factory import create_sms_sender

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class NotificationConsumer(BaseEventConsumer):
    """Deliver each source through a durable claim independent of processed_events."""

    consumer_name = "notification-service"
    interested_event_types = {EventType.NOTIFICATION_REQUESTED, EventType.ALERT_RAISED}

    def __init__(
        self,
        database: Database,
        event_bus: EventBus,
        settings: Settings,
        channel_router: NotificationChannelRouter | None = None,
    ):
        super().__init__(database, event_bus, settings)
        self.channel_router = channel_router or NotificationChannelRouter(
            email_sender=create_notification_sender(CHANNEL_EMAIL, settings),
            sms_sender=create_sms_sender(settings),
        )
        self.request_builders: dict[str, Callable[[DomainEvent], Awaitable[NotificationRequest | None]]] = {
            EventType.NOTIFICATION_REQUESTED: self._build_requested_request,
            EventType.ALERT_RAISED: self._build_alert_request,
        }

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """Required legacy hook; preparation already owns all notification writes."""

    async def handle_prepared(
        self, event: DomainEvent, connection: asyncpg.Connection, prepared: PreparedDelivery | None
    ) -> None:
        """Let the base class commit only its processed marker, even after a lost race."""

    async def _build_requested_request(self, event: DomainEvent) -> NotificationRequest | None:
        return request_from_notification_payload(event.payload)

    async def _build_alert_request(self, event: DomainEvent) -> NotificationRequest | None:
        tenant_alert_email = await repository.get_tenant_alert_email(self.database, event.tenant_id)
        request = request_from_alert_payload(
            event.payload, tenant_alert_email or self.settings.support_team_email
        )
        if request is None:
            NOTIFICATION_ALERTS.labels(normalize_severity(event.payload.get("severity")), "skipped").inc()
        return request

    async def prepare(self, event: DomainEvent) -> PreparedDelivery | None:
        """Commit claim, send without a transaction, then commit result and its event."""
        if known_tenant_uuid(event) is None:
            NOTIFICATION_DELIVERY_SKIPS.labels("invalid_tenant").inc()
            return None
        request = await self.request_builders[event.event_type](event)
        if request is None:
            logger.warning("notification without recipient, ignoring", extra={"event_id": event.event_id})
            return None

        async with self.database.transaction() as connection:
            notification_id = await repository.claim_notification_for_sending(
                connection,
                event.tenant_id,
                event.event_id,
                event.event_type,
                event.call_id,
                request.channel,
                request.recipient,
                request.subject,
                request.body,
                request.template,
            )
            if notification_id is None:
                status = await repository.get_notification_status(connection, event.tenant_id, event.event_id)
        if notification_id is None:
            reason = status or "missing"
            NOTIFICATION_DELIVERY_SKIPS.labels(reason).inc()
            if status is None:
                logger.warning(
                    "notification claim missing for tenant",
                    extra={
                        "event_id": event.event_id,
                        "tenant_id": event.tenant_id,
                        "recipient": mask_pii_text(request.recipient),
                    },
                )
            return None

        with tracer.start_as_current_span("notification.deliver") as span:
            span.set_attribute("notification.channel", request.channel)
            span.set_attribute("notification.template", request.template or "")
            result = await deliver_with_retries(
                self.channel_router, request.channel, request.recipient, request.subject, request.body
            )
            span.set_attribute("notification.attempts", result.attempts)
            if result.error is not None:
                # Provider exceptions may contain a raw recipient; store only masked text on the span.
                span.set_attribute(
                    "notification.error", mask_pii_text(f"{type(result.error).__name__}: {result.error}")
                )

        recorded = await self._record_result(event, notification_id, request, result)
        return PreparedDelivery(notification_id, request, result, recorded)

    async def _record_result(
        self, event: DomainEvent, notification_id: str, request: NotificationRequest, result: DeliveryResult
    ) -> bool:
        status = "sent" if result.succeeded else "failed"
        payload = {
            "notification_id": notification_id,
            "channel": request.channel,
            "recipient": request.recipient,
        }
        error_message = None
        if not result.succeeded:
            error_message = mask_pii_text(f"{type(result.error).__name__}: {result.error}")
            payload["error"] = error_message
        async with self.database.transaction() as connection:
            if result.succeeded:
                recorded = await repository.mark_notification_sent(
                    connection, event.tenant_id, notification_id, result.attempts
                )
            else:
                recorded = await repository.mark_notification_failed(
                    connection, event.tenant_id, notification_id, result.attempts, error_message
                )
            if recorded:
                await save_event_to_outbox(
                    connection,
                    event.create_follow_up(
                        EventType.NOTIFICATION_SENT if result.succeeded else EventType.NOTIFICATION_FAILED,
                        payload,
                        self.settings.service_name,
                    ),
                )
        if not recorded:
            NOTIFICATION_DELIVERY_SKIPS.labels("late_result").inc()
            logger.warning(
                "notification result arrived after claim expired",
                extra={"tenant_id": event.tenant_id, "notification_id": notification_id},
            )
            return False

        NOTIFICATIONS_SENT.labels(request.channel, status).inc()
        if result.attempts > 1:
            NOTIFICATION_SEND_RETRIES.labels(request.channel).inc(result.attempts - 1)
        if event.event_type == EventType.ALERT_RAISED:
            NOTIFICATION_ALERTS.labels(normalize_severity(event.payload.get("severity")), status).inc()
        logger.info(
            "notification delivery recorded",
            extra={
                "tenant_id": event.tenant_id,
                "notification_id": notification_id,
                "channel": request.channel,
                "recipient": mask_pii_text(request.recipient),
                "status": status,
                "attempts": result.attempts,
                "error": error_message,
            },
        )
        return True
