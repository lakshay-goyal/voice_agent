"""
HTTP endpoints of the SMS gateway mock - the parts of Twilio's API we use.

    POST /2010-04-01/Accounts/{account_sid}/Messages.json   form: To, From, Body
    GET  /2010-04-01/Accounts/{account_sid}/Messages.json   {"messages": [...]} newest first
    GET  /health/live

Both Messages endpoints require HTTP Basic auth (account_sid, auth_token),
checked against TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN, exactly like Twilio.
Errors use Twilio's JSON error shape and codes, so TwilioSmsSender handles
the mock and the real Twilio the same way.

Phone numbers are masked in every log line (they are PII).
"""

import re
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from shared.config import Settings
from shared.security.redaction import mask_pii_text
from shared.telemetry.logging_setup import get_logger

from services.sms_gateway_mock.message_store import MessageStore
from services.sms_gateway_mock.metrics import SMS_GATEWAY_MOCK_MESSAGES, SMS_GATEWAY_MOCK_STORED

logger = get_logger(__name__)
router = APIRouter()
basic_auth = HTTPBasic(auto_error=False)   # we answer 401 ourselves, in Twilio's error format

# E.164: "+", a country code that does not start with 0, at most 15 digits in total.
E164_PATTERN = re.compile(r"^\+[1-9]\d{6,14}$")
MAX_BODY_LENGTH = 1600   # Twilio's limit for one message body

# Twilio error codes (https://www.twilio.com/docs/api/errors)
TWILIO_ERROR_AUTHENTICATION = 20003
TWILIO_ERROR_INVALID_TO = 21211
TWILIO_ERROR_INVALID_FROM = 21212
TWILIO_ERROR_BODY_REQUIRED = 21602
TWILIO_ERROR_BODY_TOO_LONG = 21617


def get_message_store(request: Request) -> MessageStore:
    return request.app.state.message_store


def get_gateway_settings(request: Request) -> Settings:
    return request.app.state.settings


def twilio_error(http_status: int, twilio_code: int, message: str) -> JSONResponse:
    """Twilio's error body: {code, message, more_info, status}."""
    return JSONResponse(
        status_code=http_status,
        content={
            "code": twilio_code,
            "message": message,
            "more_info": f"https://www.twilio.com/docs/errors/{twilio_code}",
            "status": http_status,
        },
    )


def credentials_are_valid(
    credentials: HTTPBasicCredentials | None, account_sid_in_path: str, settings: Settings
) -> bool:
    """The Basic auth user must be the account in the URL, and the password its token."""
    if credentials is None:
        return False
    sid_matches = secrets.compare_digest(credentials.username, settings.twilio_account_sid)
    token_matches = secrets.compare_digest(credentials.password, settings.twilio_auth_token)
    path_matches = secrets.compare_digest(account_sid_in_path, settings.twilio_account_sid)
    return sid_matches and token_matches and path_matches


def is_e164(phone_number: str) -> bool:
    return E164_PATTERN.match(phone_number) is not None


@router.get("/health/live")
async def health_live() -> dict:
    return {"status": "ok"}


@router.post("/2010-04-01/Accounts/{account_sid}/Messages.json")
async def create_message(
    account_sid: str,
    to_number: str = Form(default="", alias="To"),
    from_number: str = Form(default="", alias="From"),
    body: str = Form(default="", alias="Body"),
    credentials: HTTPBasicCredentials | None = Depends(basic_auth),
    settings: Settings = Depends(get_gateway_settings),
    message_store: MessageStore = Depends(get_message_store),
) -> JSONResponse:
    if not credentials_are_valid(credentials, account_sid, settings):
        SMS_GATEWAY_MOCK_MESSAGES.labels("unauthorized").inc()
        logger.warning("sms rejected: bad credentials")
        return twilio_error(401, TWILIO_ERROR_AUTHENTICATION, "Authenticate")

    validation_error = validate_message(to_number, from_number, body)
    if validation_error is not None:
        SMS_GATEWAY_MOCK_MESSAGES.labels("invalid").inc()
        logger.warning(
            "sms rejected: invalid request",
            # An invalid number may be too short for mask_pii_text to recognise: log only its length.
            extra={"twilio_code": validation_error[0], "to_number_length": len(to_number)},
        )
        return twilio_error(400, validation_error[0], validation_error[1])

    message = message_store.add(account_sid, to_number, from_number, body)
    SMS_GATEWAY_MOCK_MESSAGES.labels("queued").inc()
    SMS_GATEWAY_MOCK_STORED.set(message_store.count())
    logger.info(
        "sms queued",
        extra={"message_sid": message.sid, "to_number": mask_pii_text(to_number), "length": len(body)},
    )
    return JSONResponse(status_code=201, content=message.to_twilio_json())


def validate_message(to_number: str, from_number: str, body: str) -> tuple[int, str] | None:
    """Return (twilio error code, message) for the first problem, or None if the request is fine."""
    if not is_e164(to_number):
        return TWILIO_ERROR_INVALID_TO, "The 'To' number is not a valid phone number."
    if not is_e164(from_number):
        return TWILIO_ERROR_INVALID_FROM, "The 'From' number is not a valid phone number."
    if not body:
        return TWILIO_ERROR_BODY_REQUIRED, "Message body is required."
    if len(body) > MAX_BODY_LENGTH:
        return TWILIO_ERROR_BODY_TOO_LONG, "The concatenated message body exceeds the 1600 character limit."
    return None


@router.get("/2010-04-01/Accounts/{account_sid}/Messages.json")
async def list_messages(
    account_sid: str,
    credentials: HTTPBasicCredentials | None = Depends(basic_auth),
    settings: Settings = Depends(get_gateway_settings),
    message_store: MessageStore = Depends(get_message_store),
) -> JSONResponse:
    if not credentials_are_valid(credentials, account_sid, settings):
        return twilio_error(401, TWILIO_ERROR_AUTHENTICATION, "Authenticate")

    messages_as_json = []
    for message in message_store.list_for_account(account_sid):
        messages_as_json.append(message.to_twilio_json())
    return JSONResponse(
        content={
            "messages": messages_as_json,
            "page": 0,
            "page_size": len(messages_as_json),
            "uri": f"/2010-04-01/Accounts/{account_sid}/Messages.json",
        }
    )
