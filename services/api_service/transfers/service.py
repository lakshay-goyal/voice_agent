"""
Transfer service - the rules for handing a caller over to a human.

Used from two places on the LIVE path:
  - the `transfer_to_human` tool (the agent decides a human is needed)
  - the `transfer-destination-request` webhook (Vapi asks "where do I forward to?")
and from the call envelope when Vapi reports the forward happened
(status-update `forwarding` / end-of-call-report `assistant-forwarded-call`).

Safety rule: the destination number ALWAYS comes from the tenant's approved
`transfer_destinations`, never from the LLM's tool arguments or the webhook body.

Live-path functions take an existing transaction connection so transfer changes
and events commit together. Destination management owns its own transaction.
"""

from dataclasses import dataclass
from uuid import UUID

import asyncpg

from services.api_service.transfers import repository
from services.api_service.transfers.metrics import CALL_TRANSFERS_TOTAL
from services.api_service.transfers.schemas import TransferDestinationCreate
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger

logger = get_logger(__name__)

TRANSFER_MESSAGE = "Please hold while I connect you to a member of our support team."

STATUS_FORWARDED = "forwarded"
STATUS_FAILED = "failed"


class TransferCallNotFoundError(Exception):
    """The call is missing or belongs to another tenant."""


class DuplicateTransferDestinationError(Exception):
    """The tenant has already approved this destination number."""


class NoTransferDestinationError(ValueError):
    """The tenant has no approved destination, so we cannot transfer (a ValueError: safe to show the agent)."""


@dataclass
class TransferResult:
    """A transfer row plus whether THIS request created it (only new transfers emit an event)."""

    transfer: dict
    is_new: bool

    @property
    def destination_number(self) -> str:
        return self.transfer["destination_number"]


async def request_transfer(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID,
    customer_id: UUID | None,
    reason: str | None,
    provider_tool_call_id: str | None,
    source_service: str,
) -> TransferResult:
    """
    Create (or re-use) the open transfer of a call and save `call.transfer_requested`.

    Idempotent:
      - the same tool call twice           -> same row (provider_tool_call_id is UNIQUE)
      - tool call, then destination request -> same row (one open transfer per call)
    """
    existing = await _find_existing_transfer(connection, tenant_id, call_id, provider_tool_call_id)
    if existing is not None:
        return TransferResult(dict(existing), is_new=False)

    destination = await repository.get_default_destination(connection, tenant_id)
    if destination is None:
        CALL_TRANSFERS_TOTAL.labels(outcome="no_destination").inc()
        raise NoTransferDestinationError("No approved human support number is configured for this business")

    transfer = await repository.insert_transfer(
        connection,
        tenant_id=tenant_id,
        call_id=call_id,
        destination_id=destination["id"],
        destination_number=destination["phone_number"],
        reason=reason,
        provider_tool_call_id=provider_tool_call_id,
    )
    if transfer is None:
        # A parallel request won the race - use its row.
        winner = await _find_race_winner(connection, tenant_id, call_id, provider_tool_call_id)
        return TransferResult(dict(winner), is_new=False)

    await _save_transfer_requested_event(
        connection, tenant_id, call_id, customer_id, reason, source_service, transfer, destination
    )
    return TransferResult(dict(transfer), is_new=True)


async def _find_existing_transfer(
    connection: asyncpg.Connection, tenant_id: UUID, call_id: UUID, provider_tool_call_id: str | None
) -> asyncpg.Record | None:
    """The transfer of the same tool call, else the call's open transfer, else None."""
    if provider_tool_call_id:
        existing = await repository.find_transfer_by_tool_call(connection, tenant_id, provider_tool_call_id)
        if existing is not None:
            return existing
    return await repository.find_open_transfer(connection, tenant_id, call_id)


async def _find_race_winner(
    connection: asyncpg.Connection, tenant_id: UUID, call_id: UUID, provider_tool_call_id: str | None
) -> asyncpg.Record:
    """Our INSERT conflicted: read the row the other request created."""
    transfer = await repository.find_open_transfer(connection, tenant_id, call_id)
    if transfer is None and provider_tool_call_id:
        transfer = await repository.find_transfer_by_tool_call(connection, tenant_id, provider_tool_call_id)
    if transfer is None:
        raise RuntimeError("Transfer insert conflicted but no existing transfer was found")
    return transfer


async def _save_transfer_requested_event(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID,
    customer_id: UUID | None,
    reason: str | None,
    source_service: str,
    transfer: asyncpg.Record,
    destination: asyncpg.Record,
) -> None:
    event = DomainEvent(
        event_type=EventType.CALL_TRANSFER_REQUESTED,
        source_service=source_service,
        tenant_id=str(tenant_id),
        call_id=str(call_id),
        correlation_id=str(call_id),
        payload={
            "transfer_id": str(transfer["id"]),
            "reason": reason,
            "customer_id": str(customer_id) if customer_id else None,
            "destination_id": str(destination["id"]),
            "destination_number": destination["phone_number"],
        },
    )
    await save_event_to_outbox(connection, event)
    CALL_TRANSFERS_TOTAL.labels(outcome="requested").inc()
    logger.info(
        "Transfer requested",
        extra={"tenant_id": str(tenant_id), "call_id": str(call_id), "transfer_id": str(transfer["id"])},
    )


async def complete_transfer(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID,
    new_status: str,
    ended_reason: str | None,
    source_service: str,
) -> dict | None:
    """
    Close the open transfer of a call (forwarded / failed) and save the
    `call.transferred` event (the "transfer report"). Returns None if nothing was open,
    so repeated webhooks never report the same transfer twice.
    """
    transfer = await repository.complete_open_transfer(connection, tenant_id, call_id, new_status)
    if transfer is None:
        return None

    event = DomainEvent(
        event_type=EventType.CALL_TRANSFERRED,
        source_service=source_service,
        tenant_id=str(tenant_id),
        call_id=str(call_id),
        correlation_id=str(call_id),
        payload={
            "transfer_id": str(transfer["id"]),
            "destination_number": transfer["destination_number"],
            "status": new_status,
            "ended_reason": ended_reason,
        },
    )
    await save_event_to_outbox(connection, event)
    CALL_TRANSFERS_TOTAL.labels(outcome=new_status).inc()
    logger.info(
        "Transfer completed",
        extra={
            "tenant_id": str(tenant_id),
            "call_id": str(call_id),
            "transfer_id": str(transfer["id"]),
            "status": new_status,
        },
    )
    return dict(transfer)


async def lookup_idempotency_key(connection, tenant_id: UUID, tool_invocation_id: UUID | None) -> str | None:
    """The tool knows its tool_invocation_id; the transfer row is keyed by the provider's tool call id."""
    if tool_invocation_id is None:
        return None
    return await repository.find_provider_tool_call_id(connection, tenant_id, tool_invocation_id)


async def current_destination_number(connection, tenant_id: UUID, call_id: UUID) -> str | None:
    """
    Read-only answer for a DUPLICATE transfer-destination-request: the open transfer's
    number, else the tenant's approved default. Changes nothing in the database.
    """
    open_transfer = await repository.find_open_transfer(connection, tenant_id, call_id)
    if open_transfer is not None:
        return open_transfer["destination_number"]
    destination = await repository.get_default_destination(connection, tenant_id)
    if destination is not None:
        return destination["phone_number"]
    return None


async def list_transfer_destinations(database: Database, tenant_id: UUID) -> list[dict]:
    rows = await repository.list_destinations(database, tenant_id)
    return [dict(row) for row in rows]


async def create_transfer_destination(
    database: Database, tenant_id: UUID, body: TransferDestinationCreate
) -> dict:
    try:
        async with database.transaction() as connection:
            if body.is_default:
                await repository.clear_default_destination(connection, tenant_id)
            destination = await repository.insert_destination(
                connection, tenant_id, body.name, body.phone_number, body.is_default
            )
    except asyncpg.UniqueViolationError as error:
        raise DuplicateTransferDestinationError() from error
    logger.info(
        "Transfer destination approved",
        extra={"tenant_id": str(tenant_id), "destination_id": str(destination["id"])},
    )
    return dict(destination)


async def list_call_transfers(database: Database, tenant_id: UUID, call_id: UUID) -> list[dict]:
    if not await repository.call_belongs_to_tenant(database, tenant_id, call_id):
        raise TransferCallNotFoundError()
    rows = await repository.list_transfers_for_call(database, tenant_id, call_id)
    return [dict(row) for row in rows]
