"""Tests for the SMS sender factory, the fake SMS sender and the notification channel router."""

import asyncio

import pytest

from shared.config import Settings
from services.notification_service.channel_router import NotificationChannelRouter, UnsupportedChannelError
from services.notification_service.senders.base import NotificationSender
from services.notification_service.sms.console_sender import ConsoleSmsSender
from services.notification_service.sms.factory import create_sms_sender
from services.notification_service.sms.fake_sender import FakeSmsSender, SentSms


class RecordingEmailSender(NotificationSender):
    def __init__(self):
        self.sent = []

    async def send(self, recipient: str, subject: str, body: str) -> None:
        self.sent.append((recipient, subject, body))


def test_console_provider_gives_console_sender():
    assert isinstance(create_sms_sender(Settings(sms_provider="console")), ConsoleSmsSender)


def test_fake_provider_gives_fake_sender():
    assert isinstance(create_sms_sender(Settings(sms_provider="FAKE")), FakeSmsSender)


def test_unknown_provider_raises():
    with pytest.raises(ValueError):
        create_sms_sender(Settings(sms_provider="pager"))


def test_fake_sender_keeps_messages():
    sender = FakeSmsSender()
    asyncio.run(sender.send("+15551234567", "hello"))
    assert sender.sent_messages == [SentSms(to_number="+15551234567", body="hello")]


def test_fake_sender_can_fail():
    with pytest.raises(RuntimeError):
        asyncio.run(FakeSmsSender(should_fail=True).send("+15551234567", "hello"))


def test_router_sends_sms_to_sms_sender_and_email_to_email_sender():
    email_sender = RecordingEmailSender()
    sms_sender = FakeSmsSender()
    router = NotificationChannelRouter(email_sender, sms_sender)

    asyncio.run(router.send("sms", "+15551234567", "ignored subject", "text body"))
    asyncio.run(router.send("email", "bob@example.com", "Subject", "Body"))

    assert sms_sender.sent_messages == [SentSms(to_number="+15551234567", body="text body")]
    assert email_sender.sent == [("bob@example.com", "Subject", "Body")]


def test_router_rejects_unknown_channel():
    router = NotificationChannelRouter(RecordingEmailSender(), FakeSmsSender())
    with pytest.raises(UnsupportedChannelError):
        asyncio.run(router.send("fax", "x", "s", "b"))
