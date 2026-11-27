"""
Classifier - the diamond "Request type?" in the architecture diagram.

Every Vapi webhook goes down exactly ONE of three paths:

  TOOL_ENVELOPE  (tool-calls)
      The agent is waiting on the phone for an answer. Run the tool through the
      Secure Tool Gateway SYNCHRONOUSLY and return the result in the HTTP response.
      Never wait for the event bus.

  LIVE_LOOKUP    (assistant-request, transfer-destination-request)
      Vapi needs data right now (which assistant? which number to forward to?).
      Answer quickly from cached config / approved destinations.

  CALL_ENVELOPE  (status-update, end-of-call-report and every other type)
      Asynchronous call facts. Save to the inbox + outbox in one transaction,
      then acknowledge ("ack after durable commit").

This is a pure function so it is easy to unit test (tests/test_webhook_classifier.py).
"""

TOOL_ENVELOPE = "tool_envelope"
LIVE_LOOKUP = "live_lookup"
CALL_ENVELOPE = "call_envelope"

TOOL_MESSAGE_TYPES = {"tool-calls"}
LIVE_LOOKUP_MESSAGE_TYPES = {"assistant-request", "transfer-destination-request"}


def classify_message_type(message_type: str | None) -> str:
    """Return TOOL_ENVELOPE, LIVE_LOOKUP or CALL_ENVELOPE for a Vapi `message.type`."""
    if message_type in TOOL_MESSAGE_TYPES:
        return TOOL_ENVELOPE
    if message_type in LIVE_LOOKUP_MESSAGE_TYPES:
        return LIVE_LOOKUP
    # status-update, end-of-call-report, transcript, conversation-update, hang, ...
    # Unknown types are kept in the inbox only (safe default: never lose a webhook).
    return CALL_ENVELOPE
