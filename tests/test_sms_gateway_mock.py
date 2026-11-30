"""Tests for the Twilio-compatible SMS gateway mock (services/sms_gateway_mock/)."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from services.notification_service.sms.base import SmsDeliveryError
from services.notification_service.sms.twilio_sender import TwilioSmsSender
from services.sms_gateway_mock.main import app
from services.sms_gateway_mock.message_store import MessageStore
from shared.config import Settings

ACCOUNT_SID = "ACmocktest"
AUTH_TOKEN = "mock-token"
MESSAGES_PATH = f"/2010-04-01/Accounts/{ACCOUNT_SID}/Messages.json"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        # Fixed credentials + a fresh inbox for every test.
        app.state.settings = Settings(twilio_account_sid=ACCOUNT_SID, twilio_auth_token=AUTH_TOKEN)
        app.state.message_store = MessageStore(max_messages=3)
        yield test_client


def send(
    client: TestClient, to_number: str = "+15551234567", body: str = "hello", auth=(ACCOUNT_SID, AUTH_TOKEN)
):
    return client.post(MESSAGES_PATH, data={"To": to_number, "From": "+15550009999", "Body": body}, auth=auth)


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_send_returns_twilio_shaped_message(client):
    response = send(client)
    assert response.status_code == 201
    message = response.json()
    assert message["sid"].startswith("SM") and len(message["sid"]) == 34
    assert message["status"] == "queued"
    assert message["to"] == "+15551234567"
    assert message["from"] == "+15550009999"
    assert message["account_sid"] == ACCOUNT_SID


def test_wrong_credentials_are_rejected(client):
    response = send(client, auth=(ACCOUNT_SID, "wrong"))
    assert response.status_code == 401
    assert response.json()["code"] == 20003
    assert (
        client.post(
            MESSAGES_PATH, data={"To": "+15551234567", "From": "+15550009999", "Body": "x"}
        ).status_code
        == 401
    )


def test_invalid_phone_number_is_rejected(client):
    response = send(client, to_number="555-1234")
    assert response.status_code == 400
    assert response.json()["code"] == 21211


def test_empty_body_is_rejected(client):
    assert send(client, body="").json()["code"] == 21602


def test_list_is_newest_first_and_limited(client):
    for number in range(5):
        send(client, body=f"message {number}")
    response = client.get(MESSAGES_PATH, auth=(ACCOUNT_SID, AUTH_TOKEN))
    bodies = [message["body"] for message in response.json()["messages"]]
    assert bodies == ["message 4", "message 3", "message 2"]


def test_list_requires_auth(client):
    assert client.get(MESSAGES_PATH).status_code == 401


def test_twilio_sender_talks_to_the_mock(client):
    """The real adapter and the mock agree on the wire format."""
    sender = TwilioSmsSender(
        api_base="http://testserver",
        account_sid=ACCOUNT_SID,
        auth_token=AUTH_TOKEN,
        from_number="+15550009999",
        transport=httpx.ASGITransport(app=app),
    )
    asyncio.run(sender.send("+15557654321", "Your order shipped"))
    messages = client.get(MESSAGES_PATH, auth=(ACCOUNT_SID, AUTH_TOKEN)).json()["messages"]
    assert messages[0]["to"] == "+15557654321"

    with pytest.raises(SmsDeliveryError):
        asyncio.run(sender.send("not-a-number", "hi"))
