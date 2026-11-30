"""A store-scoped CRM fake that models absence, outages and idempotent updates."""

from dataclasses import replace
from uuid import UUID

from shared.crm.base import CallOutcomeRecord, CrmContact, CrmProvider, CrmUnavailableError


class InMemoryCrmProvider(CrmProvider):
    """Keep contacts and first-recorded outcome order without network dependencies."""

    def __init__(self):
        self.unavailable: bool = False
        self.contacts_by_store: dict[str, dict[str, CrmContact]] = {}
        self.records_by_store: dict[str, dict[str, CallOutcomeRecord]] = {}

    def add_contact(self, store_id: str, phone: str, contact: CrmContact) -> None:
        self.contacts_by_store.setdefault(store_id, {})[phone] = contact

    async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None:
        if not store_id.strip() or not phone.strip():
            return None
        if self.unavailable:
            raise CrmUnavailableError("The CRM could not be reached")
        contact = self.contacts_by_store.get(store_id, {}).get(phone)
        if contact is None:
            return None
        for record in reversed(self.records_by_store.get(store_id, {}).values()):
            if record.customer_phone == phone:
                return replace(contact, last_outcome=record.resolution_status)
        return contact

    async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool:
        if not store_id.strip() or not record.customer_phone.strip() or not record.call_id.strip():
            return False
        if self.unavailable:
            raise CrmUnavailableError("The CRM could not be reached")
        if record.customer_phone not in self.contacts_by_store.get(store_id, {}):
            return False
        # Replacing a dict value keeps the call's first-recorded position.
        self.records_by_store.setdefault(store_id, {})[record.call_id] = record
        return True
