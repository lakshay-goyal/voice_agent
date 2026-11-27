"""
AuditWriterConsumer - writes EVERY accepted domain event into the `audit_log` table.

Diagram: "Audit Log Writer - All accepted domain events" -> "Persist audit entry".

This is the BUSINESS audit ledger: "what happened to call X, and when?"
(used by GET /calls/{id}/timeline). It is different from ops telemetry
(logs, traces, metrics - see services/event_telemetry), which is for
engineers debugging the system and may be sampled or lost.

Rules this consumer follows:
    - PII + secrets: the payload goes through `shared.security.redaction.mask_pii`
      (secret values -> "***", phones / e-mails / cards / customer names masked,
      also deep inside nested dicts and lists).
    - Tenancy: every row stores `event.tenant_id`. An event without a tenant is
      a producer bug; we refuse it so it ends up in the dead-letter table
      instead of being stored as "nobody's" data.
    - Idempotency: `audit_log.event_id` is UNIQUE and the base class records
      `processed_events` in the same transaction.
    - TERMINAL: it NEVER calls `save_event_to_outbox`. Writing an audit row does
      not emit another event (otherwise it would audit its own events forever).
      tests/test_audit_terminal.py checks this.
    - Retention: old rows are deleted by the scheduler's `retention_cleanup` job,
      per tenant, using `tenants.audit_retention_days` (services/scheduler).
"""

import asyncpg

from shared.events import BaseEventConsumer, DomainEvent
from shared.telemetry.logging_setup import get_logger

from services.audit_writer import repository

logger = get_logger(__name__)


class MissingEventTenantError(ValueError):
    """The event has no tenant_id, so we cannot know whose audit trail it belongs to."""


class AuditWriterConsumer(BaseEventConsumer):
    """Terminal consumer: one masked audit row per event, nothing else."""

    consumer_name = "audit-writer"
    interested_event_types: set[str] = set()   # empty set = ALL events

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        if not event.tenant_id:
            raise MissingEventTenantError(f"event {event.event_id} has no tenant_id")

        inserted = await repository.insert_audit_entry(connection, event)
        if not inserted:
            logger.info("event already in audit log", extra={"event_id": event.event_id})
