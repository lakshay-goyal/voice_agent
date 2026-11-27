"""
CallFinalizer - the last step of every call ("Finalize / emit" in the diagram).

It is used by two handlers (call.ended and call.failed), so it lives in its
own class instead of being copy-pasted (DRY + single responsibility).

Finalizing means, in the SAME transaction:
    1. set the final call status ('finalized' or 'failed')
    2. mark the call job (if any) as completed
    3. emit call.finalized
    4. emit notification.requested:
         completed / transferred -> summary to the customer (e-mail, or SMS if no e-mail)
         failed                  -> alert to the tenant's support team (template call_failed_alert)
"""

import asyncpg

from shared.config import Settings
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.call_lifecycle import notification_templates as templates
from services.call_lifecycle import repository
from services.call_lifecycle.metrics import CALL_LIFECYCLE_CALLS_FINALIZED
from services.call_lifecycle.outcome import OUTCOME_FAILED

logger = get_logger(__name__)
tracer = get_tracer(__name__)

CHANNEL_EMAIL = "email"
CHANNEL_SMS = "sms"


class CallFinalizer:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def finalize(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        call: asyncpg.Record,
        outcome: str,
        ended_reason: str | None,
        mark_job_completed: bool = True,
    ) -> None:
        """Finalize one call. `call` must be the row read with lock_call_with_customer."""
        tenant_id = event.tenant_id
        call_id = str(call["id"])

        # Guard: never finalize twice (e.g. a late call.failed after call.ended).
        if call["status"] in repository.FINISHED_CALL_STATUSES:
            logger.info("call already finalized, skipping", extra={"call_id": call_id, "status": call["status"]})
            return

        with tracer.start_as_current_span("call_lifecycle.finalize") as span:
            span.set_attribute("call.id", call_id)
            span.set_attribute("call.outcome", outcome)

            final_status = "failed" if outcome == OUTCOME_FAILED else "finalized"
            await repository.set_final_call_status(connection, tenant_id, call_id, final_status, ended_reason)

            if mark_job_completed and call["call_job_id"] is not None:
                await repository.mark_call_job_completed(connection, tenant_id, call["call_job_id"])

            tool_call_count = await repository.count_tool_invocations(connection, tenant_id, call_id)

            finalized_event = event.create_follow_up(
                EventType.CALL_FINALIZED,
                {
                    "customer_id": str(call["customer_id"]) if call["customer_id"] else None,
                    # The workflow engine needs the job to decide about a no-answer redial.
                    "call_job_id": str(call["call_job_id"]) if call["call_job_id"] else None,
                    "direction": call["direction"],
                    "outcome": outcome,
                    "duration_seconds": call["duration_seconds"] or 0,
                    "ended_reason": ended_reason or call["ended_reason"],
                    "summary": call["summary"],
                    "tool_call_count": tool_call_count,
                },
                self.settings.service_name,
            )
            await save_event_to_outbox(connection, finalized_event)

            await self._request_follow_up_notification(event, connection, call, outcome, ended_reason)

        CALL_LIFECYCLE_CALLS_FINALIZED.labels(outcome).inc()
        logger.info(
            "call finalized",
            extra={"tenant_id": tenant_id, "call_id": call_id, "outcome": outcome, "tool_calls": tool_call_count},
        )

    async def _request_follow_up_notification(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        call: asyncpg.Record,
        outcome: str,
        ended_reason: str | None,
    ) -> None:
        """Successful (or transferred) call -> summary to the customer. Failed call -> alert to support."""
        customer_phone = call["customer_phone"] or call["customer_phone_number"]

        if outcome != OUTCOME_FAILED:
            if call["customer_email"]:
                message = templates.call_summary_message(
                    call["customer_name"], call["summary"], call["duration_seconds"]
                )
                await request_notification(
                    event, connection, self.settings, CHANNEL_EMAIL, call["customer_email"],
                    message, templates.TEMPLATE_CALL_SUMMARY,
                )
                return
            if customer_phone:
                message = templates.call_summary_sms_message(call["customer_name"], call["summary"])
                await request_notification(
                    event, connection, self.settings, CHANNEL_SMS, customer_phone,
                    message, templates.TEMPLATE_CALL_SUMMARY_SMS,
                )
            return  # nobody to contact, that's fine

        message = templates.call_failed_alert_message(
            str(call["id"]),
            call["customer_name"],
            customer_phone,
            ended_reason or call["ended_reason"],
        )
        support_email = await resolve_support_email(connection, event.tenant_id, self.settings)
        await request_notification(
            event, connection, self.settings, CHANNEL_EMAIL, support_email,
            message, templates.TEMPLATE_CALL_FAILED_ALERT,
        )


async def resolve_support_email(connection: asyncpg.Connection, tenant_id: str, settings: Settings) -> str:
    """The tenant's own alert e-mail if it set one, otherwise the platform support e-mail."""
    tenant_alert_email = await repository.get_tenant_alert_email(connection, tenant_id)
    return tenant_alert_email or settings.support_team_email


async def request_notification(
    event: DomainEvent,
    connection: asyncpg.Connection,
    settings: Settings,
    channel: str,
    recipient: str,
    message: templates.NotificationMessage,
    template: str,
) -> None:
    """Save a notification.requested event in the outbox (the notification service sends it)."""
    notification_event = event.create_follow_up(
        EventType.NOTIFICATION_REQUESTED,
        {
            "channel": channel,
            "recipient": recipient,
            "subject": message.subject,
            "body": message.body,
            "template": template,
        },
        settings.service_name,
    )
    await save_event_to_outbox(connection, notification_event)
