"""Retry CRM writes independently of committed post-call conclusions."""

from dataclasses import dataclass
from uuid import UUID
from shared.commerce.store_lookup import find_store_id_for_tenant
from shared.crm import CallOutcomeRecord, CrmProvider
from shared.events import DomainEvent
from services.post_call_processor import repository
from services.post_call_processor.metrics import POST_CALL_CRM_UPDATES

CRM_RESULTS = ("updated", "not_updated", "skipped_no_customer", "skipped_no_store", "already_synced")


@dataclass(frozen=True)
class PreparedCrmUpdate:
    """External write result awaiting a short transactional completion record."""

    result: str


class CrmUpdateStep:
    """Read trusted CRM targets, write without locks, and mark only successful syncs."""

    def __init__(self, database, crm_provider: CrmProvider):
        self.database = database
        self.crm_provider = crm_provider

    async def prepare(self, event: DomainEvent) -> PreparedCrmUpdate:
        row = await repository.read_crm_target(self.database, event.tenant_id, event.call_id)
        if row is None:
            raise ValueError(f"CRM update requested for unknown call {event.call_id}")
        if row["crm_synced_at"] is not None:
            return PreparedCrmUpdate("already_synced")
        if row["customer_id"] is None or not row["customer_phone"]:
            return PreparedCrmUpdate("skipped_no_customer")
        tenant_id = UUID(str(event.tenant_id))
        store_id = await find_store_id_for_tenant(self.database, tenant_id)
        if store_id is None:
            return PreparedCrmUpdate("skipped_no_store")
        record = CallOutcomeRecord(
            call_id=event.call_id,
            customer_phone=row["customer_phone"],
            intent=event.payload["intent"],
            resolution_status=event.payload["resolution_status"],
            summary=event.payload["summary"],
        )
        # Outages propagate so only this event is retried. The provider deduplicates by call id.
        updated = await self.crm_provider.record_call_outcome(tenant_id, store_id, record)
        return PreparedCrmUpdate("updated" if updated else "not_updated")

    async def handle_prepared(self, event: DomainEvent, connection, prepared: PreparedCrmUpdate) -> None:
        if not isinstance(prepared, PreparedCrmUpdate):
            raise TypeError("expected PreparedCrmUpdate")
        if prepared.result == "updated":
            await repository.mark_crm_synced(connection, event.tenant_id, event.call_id)
        POST_CALL_CRM_UPDATES.labels(prepared.result).inc()
