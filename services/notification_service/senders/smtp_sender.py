"""
SmtpNotificationSender - sends real e-mails with Python's built-in smtplib.

Works with both:
    - Mailpit locally (port 1025): plain SMTP, no TLS, no login
    - a real mail provider (port 587): STARTTLS + login

So TLS and login are decided by what the server and settings offer:
    - STARTTLS is used whenever the server advertises it
    - login happens only when SMTP_USERNAME is set, and only over TLS
      (we never send a password in clear text)

smtplib is blocking (it waits on the network). Running it inside
asyncio.to_thread keeps the event loop free while the e-mail is sent, and
asyncio.wait_for puts an upper limit on the whole conversation.
"""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from shared.config import Settings

from services.notification_service.senders.base import NotificationSender

# Timeout of each network step (connect, every command) inside smtplib.
SMTP_TIMEOUT_SECONDS = 15
# Upper limit for the whole send (connect + TLS + login + data).
SMTP_TOTAL_TIMEOUT_SECONDS = 30


class SmtpNotificationSender(NotificationSender):
    """E-mail sender that talks SMTP to SMTP_HOST:SMTP_PORT."""

    def __init__(self, settings: Settings):
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.username = settings.smtp_username
        self.password = settings.smtp_password
        self.from_email = settings.smtp_from_email

    async def send(self, recipient: str, subject: str, body: str) -> None:
        await asyncio.wait_for(
            asyncio.to_thread(self._send_blocking, recipient, subject, body),
            timeout=SMTP_TOTAL_TIMEOUT_SECONDS,
        )

    def _send_blocking(self, recipient: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self.from_email
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)

        with smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.ehlo()
            connection_is_encrypted = False
            if smtp.has_extn("starttls"):
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()  # SMTP requires a fresh greeting after STARTTLS
                connection_is_encrypted = True

            if self.username:
                if not connection_is_encrypted:
                    raise RuntimeError(
                        "SMTP server offers no STARTTLS; refusing to send the password in clear text"
                    )
                smtp.login(self.username, self.password)

            smtp.send_message(message)
