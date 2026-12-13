"""
TwilioSmsSender - sends SMS through Twilio's REST API ("Messages" resource).

Locally it talks to our `sms-gateway-mock` (a Twilio-compatible twin on port
8150); in production the same class talks to https://api.twilio.com - only
TWILIO_API_BASE and the credentials change.

    POST {twilio_api_base}/2010-04-01/Accounts/{account_sid}/Messages.json
         form fields: To, From, Body
         HTTP Basic auth: (account_sid, auth_token)

Twilio answers 201 with the new message (sid "SM...", status "queued").
A rejection (4xx) raises SmsDeliveryError and the notification is recorded
as failed; network errors, 429 and 5xx raise SmsProviderUnavailableError,
which the delivery loop retries.
The error text only holds the HTTP status and Twilio's numeric error code:
Twilio's own error messages can repeat the phone number, which is PII.
"""

import httpx

from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.notification_service.sms.base import SmsDeliveryError, SmsProviderUnavailableError, SmsSender

logger = get_logger(__name__)
tracer = get_tracer(__name__)

TWILIO_TIMEOUT_SECONDS = 10.0


class TwilioSmsSender(SmsSender):
    """SmsSender that speaks the Twilio Messages API."""

    def __init__(
        self,
        api_base: str,
        account_sid: str,
        auth_token: str,
        from_number: str,
        timeout_seconds: float = TWILIO_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not account_sid or not auth_token:
            raise ValueError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required when SMS_PROVIDER=twilio")
        if not from_number:
            raise ValueError("TWILIO_FROM_NUMBER is required when SMS_PROVIDER=twilio")
        self.api_base = api_base.rstrip("/")
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_number = from_number
        self.timeout_seconds = timeout_seconds
        self.transport = transport  # tests pass an httpx.MockTransport here

    def messages_url(self) -> str:
        return f"{self.api_base}/2010-04-01/Accounts/{self.account_sid}/Messages.json"

    async def send(self, to_number: str, body: str) -> None:
        form_fields = {"To": to_number, "From": self.from_number, "Body": body}

        with tracer.start_as_current_span("twilio.send_sms") as span:
            span.set_attribute("sms.length", len(body))
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self.transport
                ) as client:
                    response = await client.post(
                        self.messages_url(),
                        data=form_fields,
                        auth=(self.account_sid, self.auth_token),
                    )
            except httpx.HTTPError as error:
                raise SmsProviderUnavailableError(
                    f"SMS provider unreachable: {type(error).__name__}"
                ) from error

            span.set_attribute("http.status_code", response.status_code)
            if response.status_code == 429 or response.status_code >= 500:
                raise SmsProviderUnavailableError(describe_twilio_error(response))
            if response.status_code < 200 or response.status_code >= 300:
                raise SmsDeliveryError(describe_twilio_error(response))

        message_sid = read_message_sid(response)
        logger.info(
            "sms sent via twilio",
            extra={"message_sid": message_sid, "to_number": mask_pii_text(to_number), "length": len(body)},
        )


def describe_twilio_error(response: httpx.Response) -> str:
    """'SMS provider rejected the message: HTTP 400, twilio code 21211' (no PII)."""
    twilio_code = None
    try:
        error_body = response.json()
    except ValueError:
        error_body = None
    if isinstance(error_body, dict):
        twilio_code = error_body.get("code")

    text = f"SMS provider rejected the message: HTTP {response.status_code}"
    if isinstance(twilio_code, int):
        text = text + f", twilio code {twilio_code}"
    return text


def read_message_sid(response: httpx.Response) -> str | None:
    try:
        message = response.json()
    except ValueError:
        return None
    if isinstance(message, dict):
        return message.get("sid")
    return None
