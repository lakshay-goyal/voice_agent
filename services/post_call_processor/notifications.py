"""
Which notifications to ask for after a call (after-call step A11).

The plan is a pure function (unit tested in tests/test_post_call_notifications.py);
sending is the notification service's job: we only save `notification.requested`
events in the outbox, in the consumer's transaction.

    failed call       -> alert to the tenant's support team (call_failed_alert),
                         except an unanswered call that will be redialed automatically
    transferred call  -> note to the support team with what the AI already discussed
                         (transferred_call_note) + the summary to the customer
    (during the call) -> live heads-up to support when the AI asks for a human
                         (human_handoff, sent from handoff.py on call.transfer_requested)
    any other call    -> the summary to the customer (e-mail, or SMS if we have no e-mail)
A customer we cannot reach simply gets nothing.
"""

from dataclasses import dataclass

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox

from services.post_call_processor import notification_templates as templates
from services.post_call_processor.analysis.base import RESOLUTION_FAILED, RESOLUTION_TRANSFERRED
from services.post_call_processor.call_context import FinishedCall

CHANNEL_EMAIL = "email"
CHANNEL_SMS = "sms"


@dataclass(frozen=True)
class PlannedNotification:
    """Pair a rendered follow-up message with its recipient, channel, and template."""

    channel: str
    recipient: str
    message: templates.NotificationMessage
    template: str


def plan_notifications(
    finished_call: FinishedCall,
    resolution_status: str,
    summary: str,
    support_email: str,
    redial_expected: bool = False,
) -> list[PlannedNotification]:
    """
    The notifications this call should trigger (may be empty).

    `redial_expected` = nobody answered and the workflow engine will dial again by
    itself (callbacks.no_answer_redial_expected): no support alert for this attempt.
    """
    if resolution_status == RESOLUTION_FAILED:
        if redial_expected:
            return []
        return [plan_failed_call_alert(finished_call, support_email)]

    planned = []
    if resolution_status == RESOLUTION_TRANSFERRED:
        planned.append(plan_transferred_call_note(finished_call, summary, support_email))
    customer_summary = plan_customer_summary(finished_call, summary)
    if customer_summary is not None:
        planned.append(customer_summary)
    return planned


def plan_customer_summary(finished_call: FinishedCall, summary: str) -> PlannedNotification | None:
    """E-mail when we have an address, else SMS when we have a phone, else nothing."""
    if finished_call.customer_email:
        message = templates.call_summary_message(
            finished_call.customer_name, summary, finished_call.duration_seconds
        )
        return PlannedNotification(
            CHANNEL_EMAIL, finished_call.customer_email, message, templates.TEMPLATE_CALL_SUMMARY
        )
    if finished_call.customer_phone:
        message = templates.call_summary_sms_message(finished_call.customer_name, summary)
        return PlannedNotification(
            CHANNEL_SMS, finished_call.customer_phone, message, templates.TEMPLATE_CALL_SUMMARY_SMS
        )
    return None


def plan_failed_call_alert(finished_call: FinishedCall, support_email: str) -> PlannedNotification:
    message = templates.call_failed_alert_message(
        finished_call.call_id,
        finished_call.customer_name,
        finished_call.customer_phone,
        finished_call.ended_reason,
    )
    return PlannedNotification(CHANNEL_EMAIL, support_email, message, templates.TEMPLATE_CALL_FAILED_ALERT)


def plan_human_handoff_alert(
    call_id: str,
    customer_name: str | None,
    customer_phone: str | None,
    reason: str | None,
    support_email: str,
) -> PlannedNotification:
    """LIVE heads-up to support while the AI hands the caller over (call.transfer_requested, see handoff.py)."""
    message = templates.human_handoff_message(call_id, customer_name, customer_phone, reason)
    return PlannedNotification(CHANNEL_EMAIL, support_email, message, templates.TEMPLATE_HUMAN_HANDOFF)


def plan_transferred_call_note(
    finished_call: FinishedCall, summary: str, support_email: str
) -> PlannedNotification:
    message = templates.transferred_call_note_message(
        finished_call.call_id, finished_call.customer_name, finished_call.customer_phone, summary
    )
    return PlannedNotification(
        CHANNEL_EMAIL, support_email, message, templates.TEMPLATE_TRANSFERRED_CALL_NOTE
    )


async def request_notifications(
    event: DomainEvent,
    connection: asyncpg.Connection,
    planned: list[PlannedNotification],
    source_service: str,
) -> None:
    """Save one notification.requested event per planned notification (the notification service sends them)."""
    for notification in planned:
        notification_event = event.create_follow_up(
            EventType.NOTIFICATION_REQUESTED,
            {
                "channel": notification.channel,
                "recipient": notification.recipient,
                "subject": notification.message.subject,
                "body": notification.message.body,
                "template": notification.template,
            },
            source_service,
        )
        await save_event_to_outbox(connection, notification_event)
