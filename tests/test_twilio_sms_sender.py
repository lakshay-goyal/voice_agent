"""Tests for TwilioSmsSender (services/notification_service/sms/twilio_sender.py) using httpx.MockTransport."""

import asyncio
import base64
from urllib.parse import parse_qs

import httpx
import pytest

from services.notification_service.sms.base import SmsDeliveryError, SmsProviderUnavailableError
from services.notification_service.sms.factory import create_sms_sender
from services.notification_service.sms.twilio_sender import TwilioSmsSender
from shared.config import Settings


class RecordingTwilio:
    """A fake Twilio endpoint that remembers requests and gives a fixed answer."""

    def __init__(
        self, status_code: int = 201, body: dict | None = None, raise_error: Exception | None = None
    ):
        self.status_code = status_code
        self.body = body if body is not None else {"sid": "SM123", "status": "queued"}
        self.raise_error = raise_error
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_error is not None:
            raise self.raise_error
        return httpx.Response(self.status_code, json=self.body)


def make_sender(twilio: RecordingTwilio) -> TwilioSmsSender:
    return TwilioSmsSender(
        api_base="http://twilio.test/",
        account_sid="ACtest",
        auth_token="secret-token",
        from_number="+15550009999",
        transport=httpx.MockTransport(twilio.handle),
    )


def test_request_shape_and_basic_auth():
    twilio = RecordingTwilio()
    asyncio.run(make_sender(twilio).send("+15551234567", "Your order shipped"))

    request = twilio.requests[0]
    assert request.method == "POST"
    assert str(request.url) == "http://twilio.test/2010-04-01/Accounts/ACtest/Messages.json"
    expected_auth = "Basic " + base64.b64encode(b"ACtest:secret-token").decode()
    assert request.headers["Authorization"] == expected_auth

    form = parse_qs(request.content.decode())
    assert form == {"To": ["+15551234567"], "From": ["+15550009999"], "Body": ["Your order shipped"]}


def test_twilio_error_raises_without_pii():
    body = {
        "code": 21211,
        "message": "The 'To' number +15551234567 is not a valid phone number.",
        "status": 400,
    }
    with pytest.raises(SmsDeliveryError) as error_info:
        asyncio.run(make_sender(RecordingTwilio(status_code=400, body=body)).send("+15551234567", "hi"))
    assert str(error_info.value) == "SMS provider rejected the message: HTTP 400, twilio code 21211"
    assert "5551234567" not in str(error_info.value)


def test_server_error_raises_retryable_error():
    with pytest.raises(SmsProviderUnavailableError):
        asyncio.run(make_sender(RecordingTwilio(status_code=503, body={})).send("+15551234567", "hi"))


def test_network_error_raises_safe_message():
    twilio = RecordingTwilio(raise_error=httpx.ConnectError("refused"))
    with pytest.raises(SmsProviderUnavailableError) as error_info:
        asyncio.run(make_sender(twilio).send("+15551234567", "hi"))
    assert isinstance(error_info.value, ConnectionError)  # the delivery loop retries it
    assert "ConnectError" in str(error_info.value)
    assert "secret-token" not in str(error_info.value)


def test_credentials_are_required():
    with pytest.raises(ValueError):
        TwilioSmsSender(
            api_base="http://twilio.test", account_sid="", auth_token="x", from_number="+15550009999"
        )


def test_factory_builds_twilio_sender():
    settings = Settings(
        sms_provider="twilio",
        twilio_api_base="http://twilio.test",
        twilio_account_sid="ACx",
        twilio_auth_token="tok",
        twilio_from_number="+15550001111",
    )
    sender = create_sms_sender(settings)
    assert isinstance(sender, TwilioSmsSender)
    assert sender.messages_url() == "http://twilio.test/2010-04-01/Accounts/ACx/Messages.json"
