"""Tests for the notification sender factory."""

import pytest

from shared.config import Settings
from services.notification_service.senders.console_sender import ConsoleNotificationSender
from services.notification_service.senders.factory import create_notification_sender
from services.notification_service.senders.smtp_sender import SmtpNotificationSender


def test_console_provider_gives_console_sender():
    sender = create_notification_sender("email", Settings(notification_provider="console"))
    assert isinstance(sender, ConsoleNotificationSender)


def test_smtp_provider_gives_smtp_sender():
    sender = create_notification_sender(
        "email", Settings(notification_provider="smtp", smtp_host="mail.test")
    )
    assert isinstance(sender, SmtpNotificationSender)


def test_sms_is_refused_because_it_has_its_own_factory():
    # SMS goes through services/notification_service/sms/factory.py::create_sms_sender
    with pytest.raises(ValueError):
        create_notification_sender("sms", Settings(notification_provider="smtp"))


def test_unknown_provider_raises():
    with pytest.raises(ValueError):
        create_notification_sender("email", Settings(notification_provider="carrier-pigeon"))


def test_unknown_channel_raises():
    with pytest.raises(ValueError):
        create_notification_sender("fax", Settings())
