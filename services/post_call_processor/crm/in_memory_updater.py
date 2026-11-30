"""CRM updater that keeps the records in a dict (unit tests, trying things out in a shell)."""

from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUpdater


class InMemoryCrmUpdater(CrmUpdater):
    """Keep call outcome records in memory for tests and local experiments."""

    def __init__(self):
        # store_id -> {call_id -> record}; keyed by call id, so a retry overwrites instead of duplicating
        self.records_by_store: dict[str, dict[str, CallOutcomeRecord]] = {}

    async def record_call_outcome(self, tenant_id: str, store_id: str, record: CallOutcomeRecord) -> bool:
        self.records_by_store.setdefault(store_id, {})[record.call_id] = record
        return True
