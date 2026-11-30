"""Tests for alert e-mails, notification requests and the bounded delivery retry."""

import asyncio
import smtplib

from services.notification_service.alerts.templates import format_alert_email, normalize_severity
from services.notification_service.channel_router import NotificationChannelRouter
from services.notification_service.delivery import deliver_with_retries, is_temporary_error
from services.notification_service.notification_request import (
    request_from_alert_payload,
    request_from_notification_payload,
)
from services.notification_service.senders.base import NotificationSender
from services.notification_service.sms.fake_sender import FakeSmsSender


def test_alert_subject_format():
    email = format_alert_email("DeadLetterBacklog", "critical", "3 events in DLQ", {"count": 3})
    assert email.subject == "[ALERT][critical] DeadLetterBacklog"
    assert "3 events in DLQ" in email.body
    assert "count: 3" in email.body


def test_unknown_severity_becomes_warning():
    assert normalize_severity("PANIC") == "warning"
    assert normalize_severity(None) == "warning"
    assert normalize_severity("Critical") == "critical"


def test_alert_handles_missing_values():
    email = format_alert_email(None, None, None, None)
    assert email.subject == "[ALERT][warning] UnnamedAlert"
    assert "(no message)" in email.body


def test_alert_request_goes_to_support_email():
    request = request_from_alert_payload(
        {"alert_name": "HighErrorRate", "severity": "warning", "message": "5xx > 5%", "details": {}},
        "ops@acme.example",
    )
    assert request.channel == "email"
    assert request.recipient == "ops@acme.example"
    assert request.subject == "[ALERT][warning] HighErrorRate"
    assert request.template == "alert_raised"


def test_alert_request_without_support_email_is_none():
    assert request_from_alert_payload({"alert_name": "X"}, "") is None


def test_notification_payload_request():
    request = request_from_notification_payload(
        {
            "channel": "SMS",
            "recipient": " +15551234567 ",
            "subject": "s",
            "body": "b",
            "template": "call_summary_sms",
        }
    )
    assert request.channel == "sms"
    assert request.recipient == "+15551234567"
    assert request.template == "call_summary_sms"


def test_notification_payload_without_recipient_is_none():
    assert request_from_notification_payload({"channel": "email", "recipient": ""}) is None


class FlakyEmailSender(NotificationSender):
    """Fails with the given errors first, then succeeds."""

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    async def send(self, recipient: str, subject: str, body: str) -> None:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def test_temporary_error_is_retried_then_succeeds():
    sender = FlakyEmailSender([smtplib.SMTPResponseException(451, b"try later")])
    router = NotificationChannelRouter(sender, FakeSmsSender())
    result = asyncio.run(
        deliver_with_retries(router, "email", "a@b.example", "s", "b", first_backoff_seconds=0)
    )
    assert result.succeeded
    assert result.attempts == 2


def test_permanent_error_is_not_retried():
    sender = FlakyEmailSender([smtplib.SMTPResponseException(550, b"no such user")])
    router = NotificationChannelRouter(sender, FakeSmsSender())
    result = asyncio.run(
        deliver_with_retries(router, "email", "a@b.example", "s", "b", first_backoff_seconds=0)
    )
    assert not result.succeeded
    assert result.attempts == 1
    assert sender.calls == 1


def test_retries_are_bounded():
    sender = FlakyEmailSender([ConnectionError("down")] * 5)
    router = NotificationChannelRouter(sender, FakeSmsSender())
    result = asyncio.run(
        deliver_with_retries(
            router, "email", "a@b.example", "s", "b", max_attempts=3, first_backoff_seconds=0
        )
    )
    assert not result.succeeded
    assert result.attempts == 3


def test_is_temporary_error_rules():
    assert is_temporary_error(TimeoutError())
    assert is_temporary_error(smtplib.SMTPServerDisconnected())
    assert not is_temporary_error(smtplib.SMTPRecipientsRefused({}))
    assert not is_temporary_error(ValueError("bad channel"))
