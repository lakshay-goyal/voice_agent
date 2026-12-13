"""
Small helpers to read ids out of event payloads safely.

Payload values are plain JSON (strings). A malformed id must not crash the
handler: a crash would be retried 3 times and then dead-lettered, although
retrying can never fix a bad id. So we turn "not a UUID" into None and the
handler logs + skips instead.
"""

from uuid import UUID


def parse_uuid_or_none(value: object) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return UUID(str(value))
    except ValueError:
        return None


def parse_uuid_list(values: object) -> tuple[list[UUID], list[str]]:
    """
    Split a payload list into (valid UUIDs without duplicates, invalid raw values).

    Order is kept so campaign calls are created in the order the business gave.
    """
    valid_ids: list[UUID] = []
    invalid_values: list[str] = []
    if not isinstance(values, list):
        return valid_ids, invalid_values

    for value in values:
        parsed = parse_uuid_or_none(value)
        if parsed is None:
            invalid_values.append(str(value))
        elif parsed not in valid_ids:
            valid_ids.append(parsed)
    return valid_ids, invalid_values
