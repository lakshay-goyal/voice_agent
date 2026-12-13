"""
ConsoleSmsSender - "sends" an SMS by writing it to the logs.

The default for local development (no SMS account needed). The phone
number and text are masked, because logs must never hold raw PII.
"""

from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger

from services.notification_service.sms.base import SmsSender

logger = get_logger(__name__)


class ConsoleSmsSender(SmsSender):
    """Log text messages for local runs without sending real SMS."""

    async def send(self, to_number: str, body: str) -> None:
        logger.info(
            "sms (console)",
            extra={"to_number": mask_pii_text(to_number), "body": mask_pii_text(body), "length": len(body)},
        )
