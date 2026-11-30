"""
Reads facts out of a call job's free-text reason. Pure logic -> unit tested.

The only fact we need today is an order id, which the dispatcher sends to the
voice provider as call metadata (so the order_status conversation can look the
order up). Which simulator script to play is NOT decided here: the voice
simulator picks it from the call reason itself
(services/voice_simulator/scenarios/factory.py::choose_scenario_name).
"""

import re

# Order ids look like "ORD-1234" (the commerce mock uses this format).
ORDER_ID_PATTERN = re.compile(r"\bORD-\d+\b", re.IGNORECASE)


def find_order_id(reason: str | None) -> str | None:
    """Return the first order id (e.g. "ORD-1234") mentioned in the reason, else None."""
    match = ORDER_ID_PATTERN.search(reason or "")
    if match is None:
        return None
    return match.group(0).upper()
