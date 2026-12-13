"""
FakeSmsSender - keeps every "sent" SMS in a Python list.

Used by tests: they can check exactly what would have been sent, without
any network or logs. It can also be told to fail, to test error handling.
"""

from dataclasses import dataclass

from services.notification_service.sms.base import SmsSender


@dataclass(frozen=True)
class SentSms:
    """Keep the recipient and body of one text captured by the fake sender."""

    to_number: str
    body: str


class FakeSmsSender(SmsSender):
    """Capture text messages in memory so tests can inspect requested deliveries."""

    def __init__(self, should_fail: bool = False):
        self.sent_messages: list[SentSms] = []
        self.should_fail = should_fail

    async def send(self, to_number: str, body: str) -> None:
        if self.should_fail:
            raise RuntimeError("fake SMS provider is configured to fail")
        self.sent_messages.append(SentSms(to_number=to_number, body=body))
