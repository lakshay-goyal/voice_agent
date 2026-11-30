"""
CRM update after a call (after-call step A10): record the call outcome on the customer.

    base.py              -> `CrmUpdater` interface + `CallOutcomeRecord`
    mock_http_updater.py -> talks to the commerce-mock CRM API (the local twin)
    in_memory_updater.py -> keeps records in a dict (unit tests)
    disabled_updater.py  -> does nothing (tenant without a CRM / feature switched off)
    factory.py           -> `create_crm_updater(settings)` picks one from CRM_PROVIDER

WHY a separate interface (and not a new method on CommerceProvider): the commerce
provider is used on the LIVE path and only reads. Writing call outcomes is a
different job for a different caller, so it gets its own small interface.
"""

from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUnavailableError, CrmUpdater
from services.post_call_processor.crm.factory import create_crm_updater

__all__ = ["CallOutcomeRecord", "CrmUnavailableError", "CrmUpdater", "create_crm_updater"]
