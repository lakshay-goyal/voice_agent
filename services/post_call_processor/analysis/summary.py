"""
Pure helpers for the conversation summary (after-call step A8).

Rule: if the voice provider already wrote a summary we REGISTER it as it is
(it saw the whole call). Only when there is none do we GENERATE a short one
from the conversation lines. No database, no network -> easy to unit test.
"""

from services.post_call_processor.analysis.base import (
    OUTCOME_FAILED,
    ROLE_ASSISTANT,
    ROLE_CUSTOMER,
    ConversationLine,
)

# One quoted line in a generated summary is cut after this many characters.
MAX_QUOTED_LINE_CHARACTERS = 160

# Speaker labels used in plain-text transcripts ("AI: Hello", "User: Hi").
TRANSCRIPT_CUSTOMER_LABELS = {"user", "customer", "caller"}
TRANSCRIPT_ASSISTANT_LABELS = {"ai", "assistant", "agent", "bot"}


def lines_from_transcript(transcript: str | None) -> tuple[ConversationLine, ...]:
    """
    Turn a plain-text transcript into conversation lines.

    WHY: some calls have no `call_messages` rows (e.g. an old provider version),
    but the transcript text is still there. Lines without a known speaker label are skipped.
    """
    lines = []
    for raw_line in (transcript or "").splitlines():
        label, separator, text = raw_line.partition(":")
        if not separator or not text.strip():
            continue
        speaker = label.strip().lower()
        if speaker in TRANSCRIPT_CUSTOMER_LABELS:
            lines.append(ConversationLine(role=ROLE_CUSTOMER, content=text.strip()))
        elif speaker in TRANSCRIPT_ASSISTANT_LABELS:
            lines.append(ConversationLine(role=ROLE_ASSISTANT, content=text.strip()))
    return tuple(lines)


def customer_text(lines: tuple[ConversationLine, ...]) -> str:
    """Everything the customer said, lower-cased, in one string (used for keyword checks)."""
    return " ".join(line.content for line in lines if line.role == ROLE_CUSTOMER).lower()


def shorten(text: str, max_characters: int = MAX_QUOTED_LINE_CHARACTERS) -> str:
    """Cut a long line and add '...' so a summary stays readable."""
    text = " ".join(text.split())   # also removes line breaks and double spaces
    if len(text) <= max_characters:
        return text
    return text[: max_characters - 3] + "..."


def build_summary(
    provider_summary: str | None,
    lines: tuple[ConversationLine, ...],
    outcome: str,
    ended_reason: str | None,
) -> str:
    """The provider's summary if there is one, otherwise a simple generated one. Never empty."""
    if provider_summary and provider_summary.strip():
        return provider_summary.strip()

    customer_lines = [line.content for line in lines if line.role == ROLE_CUSTOMER and line.content.strip()]
    assistant_lines = [line.content for line in lines if line.role == ROLE_ASSISTANT and line.content.strip()]

    if customer_lines and assistant_lines:
        return (
            f'The customer said: "{shorten(customer_lines[0])}". '
            f'The agent last answered: "{shorten(assistant_lines[-1])}".'
        )
    if customer_lines:
        return f'The customer said: "{shorten(customer_lines[0])}".'
    if outcome == OUTCOME_FAILED:
        return f"The call did not connect ({ended_reason or 'unknown reason'})."
    return "No conversation was recorded for this call."
