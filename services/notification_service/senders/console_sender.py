"""
ConsoleNotificationSender - "sends" by writing the message to the logs.

The default for local development: no e-mail account needed, and you can
still see what would have been sent. The recipient and body are masked
(e-mails / phone numbers), because logs must never hold raw PII.
"""

from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger

from services.notification_service.senders.base import NotificationSender

logger = get_logger(__name__)


class ConsoleNotificationSender(NotificationSender):
    """Log notification messages for local runs without contacting a provider."""

    def __init__(self, channel: str = "email"):
        self.channel = channel

    async def send(self, recipient: str, subject: str, body: str) -> None:
        logger.info(
            "notification (console)",
            extra={
                "channel": self.channel,
                "recipient": mask_pii_text(recipient),
                "subject": mask_pii_text(subject),
                "body": mask_pii_text(body),
            },
        )
