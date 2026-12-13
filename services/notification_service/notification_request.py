"""
NotificationRequest - one message to send, whatever event asked for it.

Two kinds of events become a NotificationRequest:
    notification.requested -> the payload already has channel/recipient/subject/body
    alert.raised           -> we build an alert e-mail for the tenant's support team

Pure functions, so they are unit tested without a database.
"""

from dataclasses import dataclass
from typing import Any

from services.notification_service.alerts.templates import TEMPLATE_ALERT_RAISED, format_alert_email
from services.notification_service.channel_router import CHANNEL_EMAIL


@dataclass(frozen=True)
class NotificationRequest:
    """Carry a channel, recipient, and message independently of the source event."""

    channel: str
    recipient: str
    subject: str
    body: str
    template: str | None


def request_from_notification_payload(payload: dict[str, Any]) -> NotificationRequest | None:
    """notification.requested payload -> request. None when there is nobody to send to."""
    recipient = (payload.get("recipient") or "").strip()
    if not recipient:
        return None
    return NotificationRequest(
        channel=(payload.get("channel") or CHANNEL_EMAIL).strip().lower(),
        recipient=recipient,
        subject=payload.get("subject") or "",
        body=payload.get("body") or "",
        template=payload.get("template"),
    )


def request_from_alert_payload(payload: dict[str, Any], support_email: str) -> NotificationRequest | None:
    """alert.raised payload -> e-mail to the support team. None when no support e-mail is configured."""
    if not support_email:
        return None
    alert_email = format_alert_email(
        payload.get("alert_name"), payload.get("severity"), payload.get("message"), payload.get("details")
    )
    return NotificationRequest(
        channel=CHANNEL_EMAIL,
        recipient=support_email,
        subject=alert_email.subject,
        body=alert_email.body,
        template=TEMPLATE_ALERT_RAISED,
    )
