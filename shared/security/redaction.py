"""
Helpers that hide secrets and personal data (PII) before we store or log things.

    redact_secrets({"apiKey": "abc", "name": "Bob"})  ->  {"apiKey": "***", "name": "Bob"}
    mask_pii_text("call me at +15551234567")          ->  "call me at +1555***4567"
    mask_pii({"customer_name": "Bob Smith"})          ->  {"customer_name": "B***"}

Two different jobs:
    - redact_secrets: only hides secret VALUES (passwords, tokens, keys). Used for
      the webhook inbox, where we still need the rest of the raw body.
    - mask_pii: redact_secrets + mask phone numbers, e-mails, card numbers and
      customer names everywhere. Used for the audit log.
"""

import re
from typing import Any

SECRET_KEY_WORDS = ("password", "secret", "token", "api_key", "apikey", "authorization", "credential")

# Keys whose whole value is personal data (not just a pattern inside text).
PII_KEY_WORDS = ("customer_name", "full_name", "first_name", "last_name", "address")

EMAIL_PATTERN = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
CARD_PATTERN = re.compile(r"\b(?:\d[ -]?){12,15}(\d{4})\b")
# E.164-style numbers: +15551234567 -> +1555***4567. The look-arounds stop us from
# masking digits inside UUIDs or other ids (e.g. "...-123456789012").
PHONE_PATTERN = re.compile(r"(?<![\w-])(\+?\d{4})\d{3,}(\d{4})(?![\w-])")
# Formatted numbers that start with "+" or "(": "+1 (555) 123-4567", "(555) 123-4567".
# We require the "+" / "(" so ISO dates like "2026-11-26" are never touched.
FORMATTED_PHONE_PATTERN = re.compile(r"(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-](\d{4})\b")


def _normalised_key(key: str) -> str:
    return key.lower().replace("-", "_")


def _is_secret_key(key: str) -> bool:
    lowered = _normalised_key(key)
    return any(word in lowered for word in SECRET_KEY_WORDS)


def _is_pii_key(key: str) -> bool:
    lowered = _normalised_key(key)
    return any(word in lowered for word in PII_KEY_WORDS)


def redact_secrets(data: Any) -> Any:
    """Replace the VALUE of secret-looking keys with '***' (works on nested dicts/lists)."""
    if isinstance(data, dict):
        return {
            key: "***" if _is_secret_key(str(key)) else redact_secrets(value)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [redact_secrets(item) for item in data]
    return data


def _mask_formatted_phone(match: re.Match) -> str:
    """Keep only the last 4 digits of a formatted phone number, but only if it looks like one."""
    matched_text = match.group(0)
    if not (matched_text.startswith("+") or matched_text.startswith("(")):
        return matched_text   # e.g. "123-456-7890" inside an id; leave it alone
    return "***-" + match.group(1)


def mask_pii_text(text: str) -> str:
    """Mask card numbers, e-mails and phone numbers inside free text."""
    text = CARD_PATTERN.sub(r"****-****-****-\1", text)
    text = EMAIL_PATTERN.sub(r"\1***\2", text)
    text = PHONE_PATTERN.sub(r"\1***\2", text)
    text = FORMATTED_PHONE_PATTERN.sub(_mask_formatted_phone, text)
    return text


def mask_name(value: Any) -> Any:
    """'Bob Smith' -> 'B***'. Non-text values (None, numbers) are returned unchanged."""
    if isinstance(value, str) and value:
        return value[0] + "***"
    return value


def mask_pii(data: Any) -> Any:
    """Redact secrets AND mask PII in every string of a nested structure."""
    data = redact_secrets(data)
    if isinstance(data, dict):
        masked: dict = {}
        for key, value in data.items():
            if _is_pii_key(str(key)) and isinstance(value, str):
                masked[key] = mask_name(value)
            else:
                masked[key] = mask_pii(value)
        return masked
    if isinstance(data, list):
        return [mask_pii(item) for item in data]
    if isinstance(data, str):
        return mask_pii_text(data)
    return data
