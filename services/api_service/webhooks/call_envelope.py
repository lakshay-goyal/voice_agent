"""
Call envelope - turns asynchronous call webhooks into domain events.

  status-update  ringing      -> calls.status = ringing (raw provider fact, no event)
                 in-progress  -> call.started            (once per call)
                 forwarding   -> call.transferred        (transfer report)
                 ended        -> call.ended              (once per call; the customer hung up)
  end-of-call-report          -> (call.transferred if a transfer was open)
                                 + row in call_reports   + call.report.received

Who sets the call status? The call-lifecycle worker (owner's workflow: "Fires
call.started -> Call Lifecycle Manager updates the call status"). This file only
records what Vapi told us and emits the event; the lifecycle moves the status
forward when it reads the event. The one exception is 'ringing', see
repository.mark_call_ringing.

The call ends in two steps, like real Vapi: first the hang-up (status-update "ended"),
then the final report. The call-lifecycle worker finalizes the call once the report is saved.

The functions at the top are PURE (Vapi JSON in, our payload out) so they are easy to test.
CallEnvelopeProcessor applies them inside the webhook's transaction, so the inbox rows
and the events are committed together ("Commit inbox + outbox").
"""

import math
from datetime import datetime, timezone
from uuid import UUID

import asyncpg

from services.api_service.transfers import service as transfer_service
from services.api_service.webhooks import repository
from services.api_service.webhooks.inbox import save_to_inbox
from services.api_service.webhooks.normalizer import build_call_event_key, ms_to_datetime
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


def iso_to_datetime(value) -> datetime | None:
    """
    Vapi sends startedAt / endedAt as ISO text; the database wants real datetimes.
    A value we cannot read becomes None: a bad date must not make Vapi retry the report forever.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _read_whole_seconds(value) -> int | None:
    """A reported duration, or None when it is missing, not a number or negative."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return int(seconds)


def read_duration_seconds(message: dict) -> int | None:
    """
    How long the call lasted, or None when nobody can tell.

    Vapi's report has no durationSeconds, only startedAt and endedAt. Unknown must stay
    None and never become 0: "0 seconds" means a failed call that is not billed.
    """
    reported_seconds = _read_whole_seconds(message.get("durationSeconds"))
    if reported_seconds is not None:
        return reported_seconds

    started_at = iso_to_datetime(message.get("startedAt"))
    ended_at = iso_to_datetime(message.get("endedAt"))
    if started_at is None or ended_at is None or ended_at < started_at:
        return None
    return round((ended_at - started_at).total_seconds())


def build_call_ended_payload(message: dict, ended_at: datetime) -> dict:
    """Payload of the call.ended event (docs/CONTRACTS.md): only the hang-up facts, no report yet."""
    return {
        "provider_call_id": (message.get("call") or {}).get("id"),
        "ended_reason": message.get("endedReason"),
        "ended_at": ended_at.isoformat(),
    }


def build_call_report_payload(message: dict) -> dict:
    """
    The end-of-call report in our own words. It is saved in `call_reports` and,
    with the new row id added, becomes the call.report.received payload.
    """
    # Real Vapi puts some fields under "analysis" / "artifact"; the simulator sends them at the top.
    analysis = message.get("analysis") or {}
    artifact = message.get("artifact") or {}
    return {
        "provider_call_id": (message.get("call") or {}).get("id"),
        "ended_reason": message.get("endedReason"),
        "started_at": message.get("startedAt"),
        "ended_at": message.get("endedAt"),
        "duration_seconds": read_duration_seconds(message),
        "summary": message.get("summary") or analysis.get("summary"),
        "transcript": message.get("transcript") or artifact.get("transcript"),
        "recording_url": message.get("recordingUrl") or artifact.get("recordingUrl"),
        "messages": _convert_messages(message.get("messages") or artifact.get("messages") or []),
    }


def build_call_started_payload(call: dict, started_at: datetime) -> dict:
    """
    Payload of the call.started event (docs/CONTRACTS.md), from our calls row as it is
    now plus the webhook's time. The row is not updated first: the lifecycle sets
    status and started_at when it reads this event.
    """
    return {
        "provider_call_id": call["provider_call_id"],
        "direction": call["direction"],
        "customer_id": str(call["customer_id"]) if call["customer_id"] else None,
        "customer_phone": call["customer_phone"],
        "started_at": started_at.isoformat(),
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
    """Saves the matching domain events (and the call report) for one call webhook."""

    def __init__(self, source_service: str):
        self.source_service = source_service

    async def process(
        self, connection: asyncpg.Connection, tenant_id: UUID, call: dict, message: dict
    ) -> None:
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
            payload = build_call_started_payload(dict(call), ms_to_datetime(message.get("timestamp")))
            await self._save_event_once(connection, tenant_id, call, message, EventType.CALL_STARTED, payload)
            return

        if status == "forwarding":
            # call.transferred (status "forwarded") tells the lifecycle to set 'forwarding'.
            # We forward to OUR approved number only; the webhook's destination is just a report.
            await transfer_service.complete_transfer(
                connection,
                tenant_id,
                call["id"],
                transfer_service.STATUS_FORWARDED,
                ended_reason=None,
                source_service=self.source_service,
            )
            return

        if status == "ended":
            await self._handle_hang_up(connection, tenant_id, call, message)
        # "queued" and unknown statuses: nothing to change.

    async def _handle_hang_up(self, connection, tenant_id: UUID, call: dict, message: dict) -> None:
        """The customer hung up: tell everyone (call.ended); the lifecycle sets status 'ended'."""
        payload = build_call_ended_payload(message, ms_to_datetime(message.get("timestamp")))
        await self._save_event_once(connection, tenant_id, call, message, EventType.CALL_ENDED, payload)

    async def _save_event_once(
        self, connection, tenant_id: UUID, call: dict, message: dict, event_type: str, payload: dict
    ) -> None:
        """
        Save call.started / call.ended only the FIRST time for this call.

        WHY: a retried webhook is already dropped by the inbox (same dedupe key), but
        Vapi may send the same status twice with two timestamps. We cannot ask
        calls.status ("did it change?") because the lifecycle owns it and may not have
        read the first event yet. So a second inbox row, keyed by call + event type
        (normalizer.build_call_event_key), is the "already sent" marker. A LATE first
        event (e.g. in-progress after ended) is still sent; the lifecycle ignores it
        because a status never moves backwards.
        """
        marker_key = build_call_event_key(call["id"], event_type)
        if not await save_to_inbox(connection, marker_key, event_type, message, tenant_id):
            logger.info(
                "Call event already sent, duplicate status ignored",
                extra={"tenant_id": str(tenant_id), "call_id": str(call["id"]), "event_type": event_type},
            )
            return
        await save_event_to_outbox(connection, self._call_event(tenant_id, call, event_type, payload))

    async def _handle_end_of_call_report(
        self, connection, tenant_id: UUID, call: dict, message: dict
    ) -> None:
        """
        Save the report and publish call.report.received. The call-lifecycle consumer
        stores the conversation and finalizes the call (keeps this webhook fast).
        """
        payload = build_call_report_payload(message)

        # Transfer report first, so consumers see it before the call is finalized.
        # complete_transfer does nothing if "forwarding" already closed the transfer.
        await transfer_service.complete_transfer(
            connection,
            tenant_id,
            call["id"],
            transfer_status_for_ended_reason(payload["ended_reason"]),
            ended_reason=payload["ended_reason"],
            source_service=self.source_service,
        )

        call_report_id = await repository.insert_call_report(
            connection,
            tenant_id,
            call["id"],
            ended_reason=payload["ended_reason"],
            started_at=iso_to_datetime(payload["started_at"]),
            ended_at=iso_to_datetime(payload["ended_at"]),
            duration_seconds=payload["duration_seconds"],
            summary=payload["summary"],
            transcript=payload["transcript"],
            recording_url=payload["recording_url"],
        )
        if call_report_id is None:
            logger.info(
                "Duplicate end-of-call report ignored",
                extra={"tenant_id": str(tenant_id), "call_id": str(call["id"])},
            )
            return  # this call already has its report (and its event)

        payload["call_report_id"] = str(call_report_id)
        await save_event_to_outbox(
            connection, self._call_event(tenant_id, call, EventType.CALL_REPORT_RECEIVED, payload)
        )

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
