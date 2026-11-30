"""
NotificationSender - the "interface" every sender follows.

The consumer only knows this abstract class, never the concrete one.
So we can swap console -> SMTP -> Twilio without changing the consumer
(Open/Closed + Dependency Inversion from SOLID).
"""

from abc import ABC, abstractmethod


class NotificationSender(ABC):
    """Define the delivery boundary implemented by notification providers."""

    @abstractmethod
    async def send(self, recipient: str, subject: str, body: str) -> None:
        """Deliver one message. Raise an exception if it could not be sent."""
