"""Tests for SmtpNotificationSender: STARTTLS only when offered, login only when configured and encrypted."""

import asyncio

import pytest

from services.notification_service.senders import smtp_sender
from services.notification_service.senders.smtp_sender import SmtpNotificationSender
from shared.config import Settings


class FakeSmtp:
    """Stands in for smtplib.SMTP and records which commands were used."""

    offers_starttls = False
    last_instance = None

    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.commands: list[str] = []
        self.sent_messages = []
        FakeSmtp.last_instance = self

    def __enter__(self):
        return self

    def __exit__(self, *exception_info):
        return False

    def ehlo(self):
        self.commands.append("ehlo")

    def has_extn(self, name):
        return name == "starttls" and FakeSmtp.offers_starttls

    def starttls(self, context=None):
        self.commands.append("starttls")

    def login(self, username, password):
        self.commands.append("login")

    def send_message(self, message):
        self.sent_messages.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", FakeSmtp)
    FakeSmtp.offers_starttls = False
    return FakeSmtp


def make_sender(username: str = "") -> SmtpNotificationSender:
    return SmtpNotificationSender(
        Settings(
            smtp_host="mailpit",
            smtp_port=1025,
            smtp_username=username,
            smtp_password="pw",
            smtp_from_email="agent@example.com",
        )
    )


def test_plain_server_without_login_like_mailpit():
    asyncio.run(make_sender().send("bob@example.com", "Hello", "Body"))
    smtp = FakeSmtp.last_instance
    assert smtp.commands == ["ehlo"]
    assert smtp.sent_messages[0]["To"] == "bob@example.com"
    assert smtp.sent_messages[0]["Subject"] == "Hello"


def test_starttls_and_login_when_offered_and_configured():
    FakeSmtp.offers_starttls = True
    asyncio.run(make_sender(username="mailer").send("bob@example.com", "Hello", "Body"))
    assert FakeSmtp.last_instance.commands == ["ehlo", "starttls", "ehlo", "login"]


def test_refuses_password_without_tls():
    with pytest.raises(RuntimeError):
        asyncio.run(make_sender(username="mailer").send("bob@example.com", "Hello", "Body"))
    assert FakeSmtp.last_instance.sent_messages == []
