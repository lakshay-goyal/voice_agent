"""
Picks a voice-simulator scenario from the call reason (handy for demos).

The simulator plays a scripted conversation; the call reason tells us which
script fits best. Real Vapi ignores the scenario. Pure logic -> unit tested.
"""

import re

# Order ids look like "ORD-1234" (the commerce mock uses this format).
ORDER_ID_PATTERN = re.compile(r"\bORD-\d+\b", re.IGNORECASE)


def choose_scenario(reason: str | None) -> str:
    """
    Map the reason text to a scenario. Rules are checked top to bottom:

        "no answer"                   -> no_answer
        "transfer" / "human"          -> transfer
        "ticket" / "complaint"        -> needs_ticket
        "order" / "delay"             -> order_status
        anything else (e.g. refunds)  -> happy
    """
    text = (reason or "").lower()
    if "no answer" in text:
        return "no_answer"
    if "transfer" in text or "human" in text:
        return "transfer"
    if "ticket" in text or "complaint" in text:
        return "needs_ticket"
    if "order" in text or "delay" in text:
        return "order_status"
    return "happy"


def find_order_id(reason: str | None) -> str | None:
    """Return the first order id (e.g. "ORD-1234") mentioned in the reason, else None."""
    match = ORDER_ID_PATTERN.search(reason or "")
    if match is None:
        return None
    return match.group(0).upper()
