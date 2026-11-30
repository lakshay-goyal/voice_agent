"""
UsageMeteringConsumer - rates billable usage and writes it to the `usage_records` ledger.

    call.finalized  -> voice seconds   (source_key "voice:<call_id>")
    tool.succeeded  -> one tool call   (source_key "tool:<tool_invocation_id>")
    tool.failed     -> NOT billable    (only counted in a metric)

WHY failed tools are not billed: the customer got no value from a tool that
failed (or was not authorized), and failures are often our own fault.

Diagram rule: "metering rates unique billable units and emits usage.recorded;
avoid counting calls twice". So:
    - the price comes from the tenant's rate card (rate_card.py / pricing.py)
    - `usage_records.source_key` is UNIQUE -> the same call or tool is never
      recorded twice, even if the event is delivered twice
    - usage.recorded is emitted ONLY when the insert really happened, in the
      same transaction as the insert (outbox)

Workflow steps 26-27 (during the call) and after-call steps A1-A3
(ids from docs/ARCHITECTURE_REVIEW.md section 8):
    - each successful tool is recorded while the call is running, keyed by its
      own tool_invocation_id ("tool:<id>")
    - the final call consumption is ONLY the talk time ("voice:<call_id>").
      It never adds the tools again (tool_call_count in call.finalized is
      ignored on purpose), and a replayed call.finalized hits the same
      source_key, so it is recorded once.
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.usage_metering import repository
from services.usage_metering.metrics import USAGE_METERING_RATED_AMOUNT, USAGE_METERING_RECORDS
from services.usage_metering.pricing import (
    USAGE_TYPE_TOOL_CALL,
    USAGE_TYPE_VOICE_SECONDS,
    RateCard,
    UsageCharge,
)
from services.usage_metering.rate_card import select_effective_rate_card

logger = get_logger(__name__)
tracer = get_tracer(__name__)


def voice_source_key(call_id: str) -> str:
    """One voice usage per call, however often call.finalized is delivered."""
    return f"voice:{call_id}"


def tool_source_key(tool_invocation_id: str) -> str:
    """One tool usage per tool invocation, separate from the call's voice usage."""
    return f"tool:{tool_invocation_id}"


class UsageMeteringConsumer(BaseEventConsumer):
    """Turns finished calls and successful tools into rated, unique usage records."""

    consumer_name = "usage-metering"
    interested_event_types = {EventType.CALL_FINALIZED, EventType.TOOL_SUCCEEDED, EventType.TOOL_FAILED}

    def __init__(self, database: Database, event_bus: EventBus, settings: Settings):
        super().__init__(database, event_bus, settings)
        # Used only when a tenant has no rate card in the database yet.
        self.fallback_rate_card = RateCard.from_settings(settings)
        self.handlers = {
            EventType.CALL_FINALIZED: self.handle_call_finalized,
            EventType.TOOL_SUCCEEDED: self.handle_tool_succeeded,
            EventType.TOOL_FAILED: self.handle_tool_failed,
        }

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        await self.handlers[event.event_type](event, connection)

    async def handle_call_finalized(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        duration_seconds = event.payload.get("duration_seconds")
        if not duration_seconds or not event.call_id:
            logger.info("call had no talk time, nothing to bill", extra={"call_id": event.call_id})
            USAGE_METERING_RECORDS.labels(USAGE_TYPE_VOICE_SECONDS, "skipped").inc()
            return

        rate_card = await self._rate_card_for(event, connection)
        charge = rate_card.price_voice_call(duration_seconds)
        await self._record_usage(event, connection, charge, source_key=voice_source_key(event.call_id))

    async def handle_tool_succeeded(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        if not event.tool_invocation_id:
            logger.warning("tool.succeeded without tool_invocation_id", extra={"event_id": event.event_id})
            USAGE_METERING_RECORDS.labels(USAGE_TYPE_TOOL_CALL, "skipped").inc()
            return

        rate_card = await self._rate_card_for(event, connection)
        charge = rate_card.price_tool_call()
        await self._record_usage(
            event, connection, charge, source_key=tool_source_key(event.tool_invocation_id)
        )

    async def handle_tool_failed(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """Failed tools are not billed (see module docstring); we only count them."""
        USAGE_METERING_RECORDS.labels(USAGE_TYPE_TOOL_CALL, "not_billable").inc()
        logger.info(
            "failed tool call is not billable",
            extra={"tool_invocation_id": event.tool_invocation_id, "tenant_id": event.tenant_id},
        )

    async def _rate_card_for(self, event: DomainEvent, connection: asyncpg.Connection) -> RateCard:
        """The tenant's price list that was valid when the usage happened."""
        stored_rate_cards = await repository.list_rate_cards(connection, event.tenant_id)
        return select_effective_rate_card(stored_rate_cards, event.occurred_at, self.fallback_rate_card)

    async def _record_usage(
        self, event: DomainEvent, connection: asyncpg.Connection, charge: UsageCharge, source_key: str
    ) -> None:
        with tracer.start_as_current_span("usage_metering.record_usage") as span:
            span.set_attribute("usage.source_key", source_key)
            span.set_attribute("usage.type", charge.usage_type)
            span.set_attribute("tenant.id", event.tenant_id or "")

            usage_record_id = await repository.insert_usage_record(
                connection, event.tenant_id, event.call_id, charge, source_key
            )
            if usage_record_id is None:
                span.set_attribute("usage.duplicate", True)
                USAGE_METERING_RECORDS.labels(charge.usage_type, "duplicate").inc()
                logger.info(
                    "usage already recorded", extra={"source_key": source_key, "tenant_id": event.tenant_id}
                )
                return

            # Money and quantities are sent as decimal STRINGS: JSON has no
            # Decimal type and floats would lose cents (billing parses them back).
            usage_event = event.create_follow_up(
                EventType.USAGE_RECORDED,
                {
                    "usage_record_id": usage_record_id,
                    "source_key": source_key,
                    "usage_type": charge.usage_type,
                    "quantity": str(charge.quantity),
                    "unit": charge.unit,
                    "unit_cost": str(charge.unit_cost),
                    "total_cost": str(charge.total_cost),
                    "currency": charge.currency,
                    "rate_card_id": charge.rate_card_id,
                },
                self.settings.service_name,
            )
            await save_event_to_outbox(connection, usage_event)

        USAGE_METERING_RECORDS.labels(charge.usage_type, "recorded").inc()
        USAGE_METERING_RATED_AMOUNT.labels(charge.usage_type, charge.currency).inc(float(charge.total_cost))
        logger.info(
            "usage recorded",
            extra={
                "source_key": source_key,
                "usage_type": charge.usage_type,
                "tenant_id": event.tenant_id,
                "total_cost": str(charge.total_cost),
                "rate_card_id": charge.rate_card_id,
            },
        )
