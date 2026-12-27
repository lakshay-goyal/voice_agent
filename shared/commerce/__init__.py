"""
Commerce / CRM integration (diagram box "Commerce / CRM APIs - Orders / products / customers").

The AI agent looks up orders, products and customers DURING a live call
(diagram arrow "Live API lookup"), so everything here is small and fast.

How the pieces fit together:
  - base.py                  -> `CommerceProvider`, the interface every store adapter follows
  - mock_http_provider.py    -> talks to our local fake store (services/commerce_mock)
  - in_memory_provider.py    -> keeps data in a dict (unit tests)
  - factory.py               -> `create_commerce_provider(settings)` picks one from COMMERCE_PROVIDER
  - order_sorting.py         -> "newest order first", shared by the two fake stores
  - store_lookup.py          -> SQL lookups: which store belongs to a tenant, a customer's phone

Where a real adapter plugs in (for example Shopify):
  1. Write `shopify_provider.py` with `class ShopifyCommerceProvider(CommerceProvider)`.
     Map Shopify's REST/GraphQL answers to the SAME small dicts the mock returns
     (`order_id`, `status`, `eta`, `items`, ...), so tools never change.
  2. Read the per-tenant access token from a secret store (never from the database in plain text).
  3. Add `if provider_name == "shopify": return ShopifyCommerceProvider(...)` to factory.py.
Nothing else in the system needs to know which store is behind the interface.
"""

from shared.commerce.base import CommerceProvider, CommerceUnavailableError
from shared.commerce.factory import create_commerce_provider

__all__ = ["CommerceProvider", "CommerceUnavailableError", "create_commerce_provider"]
