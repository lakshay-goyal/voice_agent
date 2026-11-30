"""CRM updater that does nothing (CRM_PROVIDER=disabled) - a "null object", so callers need no if-checks."""

from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUpdater


class DisabledCrmUpdater(CrmUpdater):
    """Accept CRM updates without work when the integration is disabled."""

    async def record_call_outcome(self, tenant_id: str, store_id: str, record: CallOutcomeRecord) -> bool:
        return False
