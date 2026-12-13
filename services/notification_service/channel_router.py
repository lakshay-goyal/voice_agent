"""
NotificationChannelRouter - picks the right sender for a channel.

    "email" -> the e-mail sender from senders/factory.py (console or SMTP)
    "sms"   -> the SMS sender from sms/factory.py        (console or fake)

The consumer only says "send this on channel X"; it does not know which
provider is behind it (Dependency Inversion).
"""

from services.notification_service.senders.base import NotificationSender
from services.notification_service.sms.base import SmsSender

CHANNEL_EMAIL = "email"
CHANNEL_SMS = "sms"
SUPPORTED_CHANNELS = (CHANNEL_EMAIL, CHANNEL_SMS)


class UnsupportedChannelError(ValueError):
    """The event asked for a channel we cannot send on (e.g. 'fax')."""


class NotificationChannelRouter:
    """Select the sender that can deliver a requested notification channel."""

    def __init__(self, email_sender: NotificationSender, sms_sender: SmsSender):
        self.email_sender = email_sender
        self.sms_sender = sms_sender

    async def send(self, channel: str, recipient: str, subject: str, body: str) -> None:
        if channel == CHANNEL_EMAIL:
            await self.email_sender.send(recipient, subject, body)
            return
        if channel == CHANNEL_SMS:
            # An SMS has no subject line, only the text.
            await self.sms_sender.send(recipient, body)
            return
        raise UnsupportedChannelError(f"unsupported notification channel: {channel!r}")
