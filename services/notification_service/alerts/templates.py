"""
Text of the alert e-mail sent for every `alert.raised` event.

Pure functions (no database, no network) so they are easy to unit test.

Subject format (easy to filter in a mailbox):  [ALERT][critical] DeadLetterBacklog
"""

from dataclasses import dataclass
from typing import Any

TEMPLATE_ALERT_RAISED = "alert_raised"
KNOWN_SEVERITIES = ("warning", "critical")
DEFAULT_SEVERITY = "warning"


@dataclass(frozen=True)
class AlertEmail:
    """Carry the subject and body rendered for an operational alert email."""

    subject: str
    body: str


def normalize_severity(severity: Any) -> str:
    """Unknown or missing severities become 'warning' so the subject stays predictable."""
    text = str(severity or "").strip().lower()
    if text in KNOWN_SEVERITIES:
        return text
    return DEFAULT_SEVERITY


def format_alert_email(
    alert_name: str | None, severity: Any, message: str | None, details: Any
) -> AlertEmail:
    """Build the subject and body of one alert e-mail."""
    clean_name = (alert_name or "UnnamedAlert").strip() or "UnnamedAlert"
    clean_severity = normalize_severity(severity)

    lines = [
        f"Alert: {clean_name}",
        f"Severity: {clean_severity}",
        "",
        message or "(no message)",
    ]

    if isinstance(details, dict) and details:
        lines.append("")
        lines.append("Details:")
        for key in sorted(details):
            lines.append(f"  {key}: {details[key]}")
    elif details:
        lines.append("")
        lines.append(f"Details: {details}")

    return AlertEmail(subject=f"[ALERT][{clean_severity}] {clean_name}", body="\n".join(lines) + "\n")
