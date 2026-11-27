"""
Call envelope - turns asynchronous call webhooks into domain events.

  status-update  ringing      -> calls.status = ringing
                 in-progress  -> calls.status = in_progress + call.started
                 forwarding   -> calls.status = forwarding  + call.transferred (transfer report)
  end-of-call-report          -> (call.transferred if a transfer was open) + call.ended

The functions at the top are PURE (Vapi JSON in, our payload out) so they are easy to test.
CallEnvelopeProcessor applies them inside the webhook's transaction, so the inbox row,
the call update and the events are committed together ("Commit inbox + outbox").
"""

from uuid import UUID

import asyncpg

from services.api_service.transfers import service as transfer_service
from services.api_service.webhooks import repository
from services.api_service.webhooks.normalizer import ms_to_datetime
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger

logger = get_logger(__name__)

FORWARDED_ENDED_REASON = "assistant-forwarded-call"

# Vapi calls the assistant "bot" in some places; we always use "assistant".
ROLE_NAMES = {"assistant": "assistant", "bot": "assistant", "user": "user", "tool": "tool"}


# ----------------------------------------------------------------------
# Pure normalizers
# ----------------------------------------------------------------------


def _convert_messages(raw_messages: list) -> list[dict]:
    messages = []
    for raw in raw_messages or []:
        if not isinstance(raw, dict):
            continue
        role = ROLE_NAMES.get(raw.get("role"))
        content = raw.get("message")
        if role is None or not content:
            continue  # skip system prompts and empty lines
        messages.append(
            {
                "role": role,
                "content": content,
                "spoken_at": ms_to_datetime(raw["time"]).isoformat() if raw.get("time") else None,
            }
        )
    return messages


def build_call_ended_payload(message: dict) -> dict:
    """Payload of the call.ended event (docs/CONTRACTS.md)."""
    # Real Vapi puts some fields under "analysis" / "artifact"; the simulator sends them at the top.
    analysis = message.get("analysis") or {}
    artifact = message.get("artifact") or {}
    return {
        "provider_call_id": (message.get("call") or {}).get("id"),
        "ended_reason": message.get("endedReason"),
        "started_at": message.get("startedAt"),
        "ended_at": message.get("endedAt"),
        "duration_seconds": int(float(message.get("durationSeconds") or 0)),
        "summary": message.get("summary") or analysis.get("summary"),
        "transcript": message.get("transcript") or artifact.get("transcript"),
        "recording_url": message.get("recordingUrl") or artifact.get("recordingUrl"),
        "messages": _convert_messages(message.get("messages") or artifact.get("messages") or []),
    }


def build_call_started_payload(call: dict) -> dict:
    """Payload of the call.started event, from our (just updated) calls row."""
    return {
        "provider_call_id": call["provider_call_id"],
        "direction": call["direction"],
        "customer_id": str(call["customer_id"]) if call["customer_id"] else None,
        "customer_phone": call["customer_phone"],
        "started_at": call["started_at"].isoformat() if call["started_at"] else None,
    }


def transfer_status_for_ended_reason(ended_reason: str | None) -> str:
    """When the call ends with a transfer still open: was it forwarded, or did it fail?"""
    if ended_reason == FORWARDED_ENDED_REASON:
        return transfer_service.STATUS_FORWARDED
    return transfer_service.STATUS_FAILED


# ----------------------------------------------------------------------
# Applying a call envelope (inside the webhook transaction)
# ----------------------------------------------------------------------


class CallEnvelopeProcessor:
    """Updates our calls row and saves the matching domain events for one call webhook."""

    def __init__(self, source_service: str):
        self.source_service = source_service

    async def process(self, connection: asyncpg.Connection, tenant_id: UUID, call: dict, message: dict) -> None:
        message_type = message.get("type")
        if message_type == "status-update":
            await self._handle_status_update(connection, tenant_id, call, message)
        elif message_type == "end-of-call-report":
            await self._handle_end_of_call_report(connection, tenant_id, call, message)
        # Other types (transcript, conversation-update, ...) are only kept in the inbox.

    async def _handle_status_update(self, connection, tenant_id: UUID, call: dict, message: dict) -> None:
        status = message.get("status")

        if status == "ringing":
            await repository.mark_call_ringing(connection, tenant_id, call["id"])
            return

        if status == "in-progress":
            started_at = ms_to_datetime(message.get("timestamp"))
            updated_call = await repository.mark_call_in_progress(connection, tenant_id, call["id"], started_at)
            if updated_call is None:
                return  # already in progress or later: nothing new happened
            payload = build_call_started_payload(dict(updated_call))
            await save_event_to_outbox(connection, self._call_event(tenant_id, call, EventType.CALL_STARTED, payload))
            return

        if status == "forwarding":
            await repository.mark_call_forwarding(connection, tenant_id, call["id"])
            # We forward to OUR approved number only; the webhook's destination is just a report.
            await transfer_service.complete_transfer(
                connection, tenant_id, call["id"], transfer_service.STATUS_FORWARDED,
                ended_reason=None, source_service=self.source_service,
            )
        # "queued", "ended": the end-of-call-report carries the real end data.

    async def _handle_end_of_call_report(self, connection, tenant_id: UUID, call: dict, message: dict) -> None:
        """
        We only publish events here. The call-lifecycle consumer stores the
        messages and finalizes the call (keeps this webhook fast).
        """
        payload = build_call_ended_payload(message)

        # Transfer report first, so consumers see it before the call ends.
        # complete_transfer does nothing if "forwarding" already closed the transfer.
        await transfer_service.complete_transfer(
            connection, tenant_id, call["id"], transfer_status_for_ended_reason(payload["ended_reason"]),
            ended_reason=payload["ended_reason"], source_service=self.source_service,
        )
        await save_event_to_outbox(connection, self._call_event(tenant_id, call, EventType.CALL_ENDED, payload))

    def _call_event(self, tenant_id: UUID, call: dict, event_type: str, payload: dict) -> DomainEvent:
        # correlation_id = our call id, so every event of one call can be found together.
        return DomainEvent(
            event_type=event_type,
            source_service=self.source_service,
            tenant_id=str(tenant_id),
            call_id=str(call["id"]),
            correlation_id=str(call["id"]),
            payload=payload,
        )
