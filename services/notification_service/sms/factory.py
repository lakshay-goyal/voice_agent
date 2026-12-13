"""
FACTORY for SMS senders.

    SMS_PROVIDER=console (default) -> ConsoleSmsSender (masked log line)
    SMS_PROVIDER=fake              -> FakeSmsSender    (kept in memory, for tests)
    SMS_PROVIDER=twilio            -> TwilioSmsSender  (sms-gateway-mock locally, api.twilio.com in production)

Adding a real provider = a new SmsSender class + one branch here.
"""

from shared.config import Settings

from services.notification_service.sms.base import SmsSender
from services.notification_service.sms.console_sender import ConsoleSmsSender
from services.notification_service.sms.fake_sender import FakeSmsSender
from services.notification_service.sms.twilio_sender import TwilioSmsSender

SUPPORTED_SMS_PROVIDERS = ("console", "fake", "twilio")


def create_sms_sender(settings: Settings) -> SmsSender:
    provider_name = settings.sms_provider.lower()
    if provider_name == "console":
        return ConsoleSmsSender()
    if provider_name == "fake":
        return FakeSmsSender()
    if provider_name == "twilio":
        return TwilioSmsSender(
            api_base=settings.twilio_api_base,
            account_sid=settings.twilio_account_sid,
            auth_token=settings.twilio_auth_token,
            from_number=settings.twilio_from_number,
        )
    raise ValueError(
        f"Unknown SMS_PROVIDER '{settings.sms_provider}', expected one of {SUPPORTED_SMS_PROVIDERS}"
    )
