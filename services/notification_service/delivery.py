"""
Delivery with a small, bounded retry.

WHY: a mail server sometimes answers "try again later" (SMTP 4xx) or the
network blips. Retrying a couple of times with a short back-off fixes most
of those. A PERMANENT error (bad address, unknown channel) is not retried.

Each attempt has a timeout. The caller sends with no database transaction open.
"""

import asyncio
import smtplib
import socket
from dataclasses import dataclass

from services.notification_service.channel_router import NotificationChannelRouter
from services.notification_service.notification_request import NotificationRequest

MAX_SEND_ATTEMPTS = 3
FIRST_BACKOFF_SECONDS = 0.5
SEND_TIMEOUT_SECONDS = 15.0


@dataclass
class DeliveryResult:
    """How the send went: how many attempts, and the last error (None = sent)."""

    attempts: int
    error: Exception | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class PreparedDelivery:
    """Carry the completed claim/send/record result without writing it a second time."""

    notification_id: str
    request: NotificationRequest
    result: DeliveryResult
    recorded: bool


def is_temporary_error(error: Exception) -> bool:
    """
    True when trying again later could work.

    Note: smtplib errors are subclasses of OSError, so they are checked first.
    """
    if isinstance(error, smtplib.SMTPResponseException):
        return 400 <= error.smtp_code < 500  # 4xx = "try again later"
    if isinstance(error, smtplib.SMTPServerDisconnected):
        return True
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        # {address: (code, text)}. Greylisting servers refuse a new sender with 4xx at first.
        # One permanent 5xx refusal is enough to give up.
        codes = [code for code, _text in error.recipients.values()]
        return bool(codes) and all(400 <= code < 500 for code in codes)
    if isinstance(error, smtplib.SMTPException):
        return False  # e.g. the server does not support what we need
    # gaierror = the server's name could not be resolved (DNS is often only briefly away)
    return isinstance(error, (TimeoutError, ConnectionError, socket.gaierror))


async def deliver_with_retries(
    router: NotificationChannelRouter,
    channel: str,
    recipient: str,
    subject: str,
    body: str,
    max_attempts: int = MAX_SEND_ATTEMPTS,
    first_backoff_seconds: float = FIRST_BACKOFF_SECONDS,
    timeout_seconds: float = SEND_TIMEOUT_SECONDS,
) -> DeliveryResult:
    """Try to send; retry only temporary errors; never raise (the result says what happened)."""
    last_error: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            await asyncio.wait_for(router.send(channel, recipient, subject, body), timeout=timeout_seconds)
            return DeliveryResult(attempts=attempt)
        except Exception as error:  # noqa: BLE001 - every provider error is turned into a result
            last_error = error
            if not is_temporary_error(error) or attempt == max_attempts:
                return DeliveryResult(attempts=attempt, error=error)
            await asyncio.sleep(first_backoff_seconds * 2 ** (attempt - 1))  # 0.5s, 1s, ...

    return DeliveryResult(attempts=max_attempts, error=last_error)
