"""Allow deployments without CRM integration to use the same provider interface."""

from uuid import UUID

from shared.crm.base import CallOutcomeRecord, CrmContact, CrmProvider


class DisabledCrmProvider(CrmProvider):
    """Report absence without reaching any external system."""

    async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None:
        return None

    async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool:
        return False
