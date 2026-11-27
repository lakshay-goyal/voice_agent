"""
FACTORY for the commerce provider.

Reads COMMERCE_PROVIDER from the settings:
  - "mock"   -> MockHttpCommerceProvider (our local commerce-mock service, the default)
  - "memory" -> InMemoryCommerceProvider (unit tests, no network)
A real store (e.g. "shopify") would be added here, see shared/commerce/__init__.py.
"""

from shared.commerce.base import CommerceProvider
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.commerce.mock_http_provider import MockHttpCommerceProvider
from shared.config import Settings


def create_commerce_provider(settings: Settings) -> CommerceProvider:
    provider_name = settings.commerce_provider.strip().lower()

    if provider_name == "mock":
        return MockHttpCommerceProvider(settings.commerce_base_url)
    if provider_name == "memory":
        return InMemoryCommerceProvider()

    raise ValueError(f"Unknown COMMERCE_PROVIDER '{settings.commerce_provider}'. Use 'mock' or 'memory'.")
