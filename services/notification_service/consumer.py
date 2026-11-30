"""
NotificationConsumer - the "Notification Module - Summaries / alerts" box.

It consumes two event types:
    notification.requested -> send the e-mail / SMS another service asked for
    alert.raised           -> e-mail the tenant's support team
                              (tenants.alert_email, else SUPPORT_TEAM_EMAIL)

Flow for one event:
    1. build a NotificationRequest (channel, recipient, subject, body)
    2. insert a 'pending' row in `notifications` (skip if this event was handled:
       source_event_id is UNIQUE -> idempotent)
    3. send it through the channel router (email sender / SMS sender),
       with a small retry for temporary errors
    4. mark 'sent' + emit notification.sent,  or  mark 'failed' + emit notification.failed

About delivery guarantees (at-least-once):
    Sending cannot be part of a database transaction. If the message goes out
    and THEN the commit fails (crash, DB down), the event is processed again
    and the message can be sent a second time. We accept that small risk: a
    rare duplicate is better than a lost alert. A send FAILURE, on the other
    hand, is stored as 'failed' and NOT raised, so the base class does not
    retry and spam the recipient.

Recipients are masked in every log line (they are e-mails / phone numbers).
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType, save_event_to_outbox
from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.notification_service import repository
from services.notification_service.alerts.templates import normalize_severity
from services.notification_service.channel_router import CHANNEL_EMAIL, NotificationChannelRouter
from services.notification_service.delivery import deliver_with_retries
from services.notification_service.metrics import (
    NOTIFICATION_ALERTS,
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
    """Deliver requested messages and alerts, then record their delivery outcomes."""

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
        # Tests may pass their own router (e.g. with FakeSmsSender); normally the factories decide.
        self.channel_router = channel_router or NotificationChannelRouter(
            email_sender=create_notification_sender(CHANNEL_EMAIL, settings),
            sms_sender=create_sms_sender(settings),
        )

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        if event.tenant_id is None:
            logger.warning("notification event without tenant, ignoring", extra={"event_id": event.event_id})
            return

        if event.event_type == EventType.ALERT_RAISED:
            request = await self._build_alert_request(event, connection)
        else:
            request = request_from_notification_payload(event.payload)

        if request is None:
            logger.warning(
                "notification without recipient, ignoring",
                extra={"event_id": event.event_id, "event_type": event.event_type},
            )
            return

        await self._send_and_record(event, connection, request)

    async def _build_alert_request(
        self, event: DomainEvent, connection: asyncpg.Connection
    ) -> NotificationRequest | None:
        tenant_alert_email = await repository.get_tenant_alert_email(connection, event.tenant_id)
        support_email = tenant_alert_email or self.settings.support_team_email
        request = request_from_alert_payload(event.payload, support_email)
        if request is None:
            NOTIFICATION_ALERTS.labels(normalize_severity(event.payload.get("severity")), "skipped").inc()
        return request

    async def _send_and_record(
        self, event: DomainEvent, connection: asyncpg.Connection, request: NotificationRequest
    ) -> None:
        notification_id = await repository.create_pending_notification(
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
            logger.info("notification already handled", extra={"event_id": event.event_id})
            return

        with tracer.start_as_current_span("notification.deliver") as span:
            span.set_attribute("notification.channel", request.channel)
            span.set_attribute("notification.template", request.template or "")
            result = await deliver_with_retries(
                self.channel_router, request.channel, request.recipient, request.subject, request.body
            )
            span.set_attribute("notification.attempts", result.attempts)
            if result.error is not None:
                span.record_exception(result.error)

        if result.attempts > 1:
            NOTIFICATION_SEND_RETRIES.labels(request.channel).inc(result.attempts - 1)

        if result.succeeded:
            await self._record_success(event, connection, notification_id, request, result.attempts)
        else:
            await self._record_failure(
                event, connection, notification_id, request, result.attempts, result.error
            )

        if event.event_type == EventType.ALERT_RAISED:
            status = "sent" if result.succeeded else "failed"
            NOTIFICATION_ALERTS.labels(normalize_severity(event.payload.get("severity")), status).inc()

    async def _record_success(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        notification_id: str,
        request: NotificationRequest,
        attempts: int,
    ) -> None:
        await repository.mark_notification_sent(connection, event.tenant_id, notification_id, attempts)
        sent_event = event.create_follow_up(
            EventType.NOTIFICATION_SENT,
            {"notification_id": notification_id, "channel": request.channel, "recipient": request.recipient},
            self.settings.service_name,
        )
        await save_event_to_outbox(connection, sent_event)
        NOTIFICATIONS_SENT.labels(request.channel, "sent").inc()
        logger.info(
            "notification sent",
            extra={
                "tenant_id": event.tenant_id,
                "notification_id": notification_id,
                "channel": request.channel,
                "recipient": mask_pii_text(request.recipient),
                "template": request.template,
                "attempts": attempts,
            },
        )

    async def _record_failure(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        notification_id: str,
        request: NotificationRequest,
        attempts: int,
        error: Exception,
    ) -> None:
        # The error text can echo the address back (e.g. "recipient refused: bob@x"), so mask it.
        error_message = mask_pii_text(f"{type(error).__name__}: {error}")
        await repository.mark_notification_failed(
            connection, event.tenant_id, notification_id, attempts, error_message
        )
        failed_event = event.create_follow_up(
            EventType.NOTIFICATION_FAILED,
            {
                "notification_id": notification_id,
                "channel": request.channel,
                "recipient": request.recipient,
                "error": error_message,
            },
            self.settings.service_name,
        )
        await save_event_to_outbox(connection, failed_event)
        NOTIFICATIONS_SENT.labels(request.channel, "failed").inc()
        logger.error(
            "notification failed",
            extra={
                "tenant_id": event.tenant_id,
                "notification_id": notification_id,
                "channel": request.channel,
                "recipient": mask_pii_text(request.recipient),
                "attempts": attempts,
                "error": error_message,
            },
        )
