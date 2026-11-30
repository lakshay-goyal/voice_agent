"""
FACTORY for the CRM updater.

    CRM_PROVIDER=mock_http (default) -> MockHttpCrmUpdater (commerce-mock CRM API at CRM_BASE_URL)
    CRM_PROVIDER=memory              -> InMemoryCrmUpdater (unit tests)
    CRM_PROVIDER=disabled            -> DisabledCrmUpdater (never updates a CRM)

A real CRM (HubSpot, Salesforce, ...) = a new CrmUpdater class + one branch here.
"""

from shared.config import Settings

from services.post_call_processor.crm.base import CrmUpdater
from services.post_call_processor.crm.disabled_updater import DisabledCrmUpdater
from services.post_call_processor.crm.in_memory_updater import InMemoryCrmUpdater
from services.post_call_processor.crm.mock_http_updater import MockHttpCrmUpdater

SUPPORTED_CRM_PROVIDERS = ("mock_http", "memory", "disabled")


def create_crm_updater(settings: Settings) -> CrmUpdater:
    provider_name = settings.crm_provider.strip().lower()
    if provider_name == "mock_http":
        return MockHttpCrmUpdater(settings.crm_base_url)
    if provider_name == "memory":
        return InMemoryCrmUpdater()
    if provider_name == "disabled":
        return DisabledCrmUpdater()
    raise ValueError(
        f"Unknown CRM_PROVIDER '{settings.crm_provider}', expected one of {SUPPORTED_CRM_PROVIDERS}"
    )
