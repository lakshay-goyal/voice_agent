"""
MessageStore - the mock's in-memory "outbox" of SMS it accepted.

Kept in memory on purpose: the mock is a local twin of Twilio, used by the
demo and by humans to SEE which SMS the platform sent. A restart empties it.
Only the newest MAX_STORED_MESSAGES are kept so memory can never grow forever.
"""

import secrets
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime

MAX_STORED_MESSAGES = 200
TWILIO_API_VERSION = "2010-04-01"


@dataclass(frozen=True)
class StoredMessage:
    """One accepted SMS, shaped like Twilio's Message resource."""

    sid: str
    account_sid: str
    to_number: str
    from_number: str
    body: str
    created_at: datetime

    def to_twilio_json(self) -> dict:
        """The JSON fields Twilio returns for a Message (the ones a client normally reads)."""
        rfc2822_date = format_datetime(self.created_at)   # Twilio uses RFC 2822 dates
        return {
            "sid": self.sid,
            "account_sid": self.account_sid,
            "to": self.to_number,
            "from": self.from_number,
            "body": self.body,
            "status": "queued",
            "direction": "outbound-api",
            "num_segments": str(count_segments(self.body)),
            "num_media": "0",
            "price": None,
            "price_unit": "USD",
            "error_code": None,
            "error_message": None,
            "api_version": TWILIO_API_VERSION,
            "date_created": rfc2822_date,
            "date_updated": rfc2822_date,
            "date_sent": None,
            "uri": f"/{TWILIO_API_VERSION}/Accounts/{self.account_sid}/Messages/{self.sid}.json",
        }


def count_segments(body: str) -> int:
    """A plain SMS segment holds 160 characters (153 each once the text is split)."""
    if len(body) <= 160:
        return 1
    return (len(body) + 152) // 153


def new_message_sid() -> str:
    """Twilio message ids are 'SM' + 32 hex characters."""
    return "SM" + secrets.token_hex(16)


class MessageStore:
    """Newest-first list of accepted messages, at most MAX_STORED_MESSAGES long."""

    def __init__(self, max_messages: int = MAX_STORED_MESSAGES):
        # appendleft + maxlen: the newest is first and the oldest falls off the end.
        self.messages: deque[StoredMessage] = deque(maxlen=max_messages)

    def add(self, account_sid: str, to_number: str, from_number: str, body: str) -> StoredMessage:
        message = StoredMessage(
            sid=new_message_sid(),
            account_sid=account_sid,
            to_number=to_number,
            from_number=from_number,
            body=body,
            created_at=datetime.now(timezone.utc),
        )
        self.messages.appendleft(message)
        return message

    def list_for_account(self, account_sid: str) -> list[StoredMessage]:
        matching_messages = []
        for message in self.messages:
            if message.account_sid == account_sid:
                matching_messages.append(message)
        return matching_messages

    def count(self) -> int:
        return len(self.messages)
