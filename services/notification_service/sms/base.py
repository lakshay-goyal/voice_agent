"""
SmsSender - the "interface" every SMS provider follows.

The diagram says the SMS provider is still "TBD". By coding against this
small interface, plugging in Twilio / Vonage / Google later means writing
ONE new class plus one line in factory.py - the consumer never changes.
"""

from abc import ABC, abstractmethod


class SmsDeliveryError(Exception):
    """
    The SMS provider refused or could not take the message.

    The message text is always safe to log and store: it never contains the
    phone number or the SMS body (both are PII).
    """


class SmsProviderUnavailableError(SmsDeliveryError, ConnectionError):
    """
    The provider could not be reached or answered 429/5xx: worth trying again.

    It is also a ConnectionError on purpose: the notification delivery loop
    retries ConnectionError (with backoff), but not a plain rejection.
    """


class SmsSender(ABC):
    """Define the delivery boundary implemented by SMS providers."""

    @abstractmethod
    async def send(self, to_number: str, body: str) -> None:
        """Deliver one text message. Raise an exception if it could not be sent."""
