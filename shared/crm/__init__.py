"""Shared contact lookup and outcome recording for live and post-call consumers.

base.py defines the interface and frozen records; mock_http_provider.py reaches
commerce-mock; in_memory_provider.py provides a store-scoped fake;
disabled_provider.py supplies a null object; factory.py selects the adapter.
A future real CRM adapter implements CrmProvider beside these files and is
selected by the factory, with tenant credentials resolved from a secret store.
"""

from shared.crm.base import CallOutcomeRecord, CrmContact, CrmProvider, CrmUnavailableError
from shared.crm.factory import create_crm_provider

__all__ = [
    "CrmProvider",
    "CrmContact",
    "CallOutcomeRecord",
    "CrmUnavailableError",
    "create_crm_provider",
]
