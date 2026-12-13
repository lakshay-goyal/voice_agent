"""
Text of the notifications that the post-call processor asks to send.

Keeping the wording here (and not inside the consumer) means changing an
e-mail text never touches business logic. Every function returns a
NotificationMessage with a subject and a body.
"""

from dataclasses import dataclass

TEMPLATE_CALL_SUMMARY = "call_summary"
TEMPLATE_CALL_SUMMARY_SMS = "call_summary_sms"
TEMPLATE_CALL_FAILED_ALERT = "call_failed_alert"
TEMPLATE_HUMAN_HANDOFF = "human_handoff"
TEMPLATE_TRANSFERRED_CALL_NOTE = "transferred_call_note"


@dataclass(frozen=True)
class NotificationMessage:
    """Carry rendered notification text before a delivery channel is chosen."""

    subject: str
    body: str


def call_summary_message(
    customer_name: str | None, summary: str | None, duration_seconds: int | None
) -> NotificationMessage:
    """E-mail to the customer after a successful call."""
    greeting_name = customer_name or "there"
    summary_text = summary or "Thank you for speaking with us."
    duration_text = f"{duration_seconds} seconds" if duration_seconds else "a short time"

    body = (
        f"Hi {greeting_name},\n\n"
        f"Thanks for your call today (it lasted {duration_text}).\n\n"
        f"Here is a summary of what we discussed:\n{summary_text}\n\n"
        "If you need anything else, just reply to this e-mail.\n"
    )
    return NotificationMessage(subject="Summary of your call with us", body=body)


# SMS should stay short (one or two text messages).
SMS_SUMMARY_MAX_CHARACTERS = 300


def call_summary_sms_message(customer_name: str | None, summary: str | None) -> NotificationMessage:
    """Short text message to the customer after a call (used when we have no e-mail address)."""
    greeting_name = customer_name or "there"
    summary_text = summary or "Thank you for speaking with us."
    body = f"Hi {greeting_name}, thanks for your call. Summary: {summary_text}"
    if len(body) > SMS_SUMMARY_MAX_CHARACTERS:
        body = body[: SMS_SUMMARY_MAX_CHARACTERS - 3] + "..."
    return NotificationMessage(subject="Call summary", body=body)


def call_failed_alert_message(
    call_id: str | None, customer_name: str | None, customer_phone: str | None, ended_reason: str | None
) -> NotificationMessage:
    """Alert for the support team when a call could not be completed."""
    body = (
        "A call did not complete successfully.\n\n"
        f"Call id: {call_id or 'unknown'}\n"
        f"Customer: {customer_name or 'unknown'} ({customer_phone or 'no phone'})\n"
        f"Reason: {ended_reason or 'unknown'}\n\n"
        "Please follow up with the customer.\n"
    )
    return NotificationMessage(subject=f"Call failed: {ended_reason or 'unknown reason'}", body=body)


def human_handoff_message(
    call_id: str | None, customer_name: str | None, customer_phone: str | None, reason: str | None
) -> NotificationMessage:
    """Alert for the support team when the AI agent asks a human to take over."""
    body = (
        "The voice agent requested a transfer to a human.\n\n"
        f"Call id: {call_id or 'unknown'}\n"
        f"Customer: {customer_name or 'unknown'}\n"
        f"Phone: {customer_phone or 'unknown'}\n"
        f"Reason: {reason or 'not given'}\n\n"
        "Please call the customer back as soon as possible.\n"
    )
    return NotificationMessage(
        subject=f"Human handoff requested for {customer_name or 'a customer'}", body=body
    )


def transferred_call_note_message(
    call_id: str | None, customer_name: str | None, customer_phone: str | None, summary: str | None
) -> NotificationMessage:
    """Note for the support team after the AI handed a call to a human: what was already discussed."""
    body = (
        "A call was transferred from the voice agent to your team.\n\n"
        f"Call id: {call_id or 'unknown'}\n"
        f"Customer: {customer_name or 'unknown'}\n"
        f"Phone: {customer_phone or 'unknown'}\n\n"
        f"What the voice agent already discussed:\n{summary or 'No summary available.'}\n"
    )
    return NotificationMessage(subject=f"Transferred call: {customer_name or 'a customer'}", body=body)
