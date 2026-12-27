"""Prove the notification attempt budget and which errors are tried again; no Docker needed."""

import asyncio
import os
import smtplib
import socket

import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.notification_service import delivery


def test_tp01_delivery_budget_is_under_reclaim_idle():
    assert delivery.SEND_TIMEOUT_SECONDS == 15.0
    assert (
        delivery.MAX_SEND_ATTEMPTS * delivery.SEND_TIMEOUT_SECONDS
        + delivery.FIRST_BACKOFF_SECONDS * (2 ** (delivery.MAX_SEND_ATTEMPTS - 1) - 1)
    ) == 46.5


class FailingOnceRouter:
    """Raise the given error on the first send and accept the second one."""

    def __init__(self, error):
        self.error = error

    async def send(self, channel, recipient, subject, body):
        if self.error is not None:
            error, self.error = self.error, None
            raise error


def deliver(error):
    return asyncio.run(
        delivery.deliver_with_retries(
            FailingOnceRouter(error), "email", "bob@example.com", "Hi", "Text", first_backoff_seconds=0
        )
    )


@pytest.mark.parametrize(
    "error",
    [
        socket.gaierror(socket.EAI_AGAIN, "temporary failure in name resolution"),
        smtplib.SMTPRecipientsRefused({"bob@example.com": (451, b"greylisted, try later")}),
        smtplib.SMTPRecipientsRefused({"a@example.com": (450, b"busy"), "b@example.com": (451, b"later")}),
        smtplib.SMTPServerDisconnected("closed"),
    ],
)
def test_temporary_error_is_sent_on_the_second_attempt(error):
    result = deliver(error)
    assert result.succeeded and result.attempts == 2


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPRecipientsRefused({"bob@example.com": (550, b"no such user")}),
        smtplib.SMTPRecipientsRefused({"a@example.com": (451, b"later"), "b@example.com": (550, b"no")}),
        smtplib.SMTPRecipientsRefused({}),
        smtplib.SMTPNotSupportedError("no SMTPUTF8"),
        ValueError("unknown channel"),
    ],
)
def test_permanent_error_is_not_repeated(error):
    result = deliver(error)
    assert not result.succeeded and result.attempts == 1 and result.error is error
