"""
The fake "Vapi phone numbers" the simulator knows about.

Real Vapi gives each phone line an id (phoneNumberId). The api maps a line to
its tenant with the tenant_phone_numbers table (migration 002), so the
simulator must send the same ids / numbers that are seeded there.
"""

# E.164 number -> Vapi-style phone number id (same values as migration 002).
KNOWN_LINES: dict[str, str] = {
    "+15550000001": "sim-phone-acme",
    "+15550000002": "sim-phone-globex",
}

DEFAULT_INBOUND_LINE = "+15550000001"


def phone_number_id_for(number: str) -> str:
    """Known line -> its seeded id. Unknown line -> a made-up id (the api will reject it, as it should)."""
    known_id = KNOWN_LINES.get(number)
    if known_id is not None:
        return known_id
    digits = "".join(character for character in number if character.isdigit())
    return f"sim-phone-{digits}"


def number_for_phone_number_id(phone_number_id: str | None) -> str | None:
    """Reverse lookup for outbound calls, where the dispatcher only sends the id."""
    for number, known_id in KNOWN_LINES.items():
        if known_id == phone_number_id:
            return number
    return None
