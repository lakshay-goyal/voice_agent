"""Unit tests for shared/security/redaction.py (secrets + PII masking)."""

from shared.security.redaction import mask_pii, mask_pii_text, redact_secrets


def test_redact_secrets_keeps_non_secret_values_for_the_inbox():
    data = {
        "authorization": "Bearer x",
        "X-Api-Key": "k",
        "message": {"call": {"customer": {"number": "+15551234567"}}},
    }
    redacted = redact_secrets(data)
    assert redacted["authorization"] == "***"
    assert redacted["X-Api-Key"] == "***"
    # redact_secrets does NOT mask PII: the inbox needs the raw number for replay
    assert redacted["message"]["call"]["customer"]["number"] == "+15551234567"


def test_mask_pii_masks_phones_and_emails_in_nested_payloads():
    payload = {
        "customer_phone": "+15551234567",
        "messages": [{"role": "user", "content": "mail me at bob@example.com or +15559876543"}],
        "details": {"recipient": "alice@example.org", "list": ["+15550001111"]},
    }
    masked = mask_pii(payload)
    text = str(masked)
    for raw_value in ("+15551234567", "bob@example.com", "+15559876543", "alice@example.org", "+15550001111"):
        assert raw_value not in text
    assert masked["customer_phone"] == "+1555***4567"
    assert masked["details"]["recipient"] == "a***@example.org"


def test_mask_pii_masks_formatted_phone_numbers():
    masked = mask_pii_text("call +1 (555) 123-4567 or (555) 987-6543")
    assert "123-4567" not in masked
    assert "987-6543" not in masked
    assert "4567" in masked


def test_mask_pii_masks_customer_names_by_key():
    masked = mask_pii({"customer_name": "Bob Smith", "tool_name": "lookup_order"})
    assert masked["customer_name"] == "B***"
    assert masked["tool_name"] == "lookup_order"


def test_mask_pii_leaves_ids_dates_and_numbers_alone():
    payload = {
        "call_id": "6f1c2a3b-1d2e-4f5a-8b9c-123456789012",
        "occurred_at": "2026-11-26T10:00:00+00:00",
        "day": "2026-11-26",
        "duration_seconds": 42,
        "amount": 12.5,
    }
    assert mask_pii(payload) == payload


def test_mask_pii_redacts_secrets_inside_lists():
    masked = mask_pii({"items": [{"password": "p", "note": "ok"}]})
    assert masked == {"items": [{"password": "***", "note": "ok"}]}
