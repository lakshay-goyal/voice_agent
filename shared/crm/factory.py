"""Select the CRM adapter at composition time from existing CRM settings."""

from shared.config import Settings
from shared.crm.base import CrmProvider
from shared.crm.disabled_provider import DisabledCrmProvider
from shared.crm.in_memory_provider import InMemoryCrmProvider
from shared.crm.mock_http_provider import MockHttpCrmProvider

SUPPORTED_CRM_PROVIDERS = ("mock_http", "memory", "disabled")


def create_crm_provider(settings: Settings) -> CrmProvider:
    """Build the configured adapter; reject typos before any CRM operation."""
    provider_name = settings.crm_provider.strip().lower()
    if provider_name == "mock_http":
        return MockHttpCrmProvider(settings.crm_base_url)
    if provider_name == "memory":
        return InMemoryCrmProvider()
    if provider_name == "disabled":
        return DisabledCrmProvider()
    raise ValueError(
        f"Unknown CRM_PROVIDER '{settings.crm_provider}', expected one of {SUPPORTED_CRM_PROVIDERS}"
    )
