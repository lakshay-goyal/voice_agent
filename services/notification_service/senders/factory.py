"""
Factory that picks the right e-mail NotificationSender.

    settings.notification_provider = "console" -> ConsoleNotificationSender (logs only)
    settings.notification_provider = "smtp"    -> SmtpNotificationSender   (real e-mail)

SMS has its own interface and factory (sms/factory.py::create_sms_sender),
so this factory only builds e-mail senders. The `channel` argument is kept
so existing callers keep working; anything but "email" is refused.

Adding a new provider = a new sender class + one line here. The consumer
never changes (factory pattern).
"""

from shared.config import Settings

from services.notification_service.senders.base import NotificationSender
from services.notification_service.senders.console_sender import ConsoleNotificationSender
from services.notification_service.senders.smtp_sender import SmtpNotificationSender

EMAIL_CHANNEL = "email"
SUPPORTED_EMAIL_PROVIDERS = ("console", "smtp")


def create_notification_sender(channel: str, settings: Settings) -> NotificationSender:
    if channel == "sms":
        raise ValueError("SMS has its own factory: use sms.factory.create_sms_sender(settings)")
    if channel != EMAIL_CHANNEL:
        raise ValueError(f"unknown notification channel: {channel!r}")

    provider = settings.notification_provider.lower()
    if provider == "console":
        return ConsoleNotificationSender(channel=EMAIL_CHANNEL)
    if provider == "smtp":
        return SmtpNotificationSender(settings)
    raise ValueError(
        f"unknown NOTIFICATION_PROVIDER {provider!r}, expected one of {SUPPORTED_EMAIL_PROVIDERS}"
    )
