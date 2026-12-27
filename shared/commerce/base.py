"""
The commerce provider INTERFACE.

Tools (lookup_order, get_product_info, ...) only depend on this class, never on a
concrete store. That way we can swap the local fake store for a real one
(Shopify, a CRM, ...) by changing one setting: COMMERCE_PROVIDER.

Every method receives `tenant_id` AND `store_id`:
  - store_id  says which store to ask,
  - tenant_id lets a real adapter pick that tenant's credentials and lets us
    log/trace per tenant. The store id is always resolved from OUR database
    (`tenant_integrations`), never from what the caller or the LLM says.

All methods return plain dicts (JSON-friendly) or None when nothing was found.
"""

from abc import ABC, abstractmethod
from uuid import UUID


class CommerceUnavailableError(Exception):
    """The store could not be reached (timeout, connection error, 5xx). Callers should degrade gracefully."""


class CommerceProvider(ABC):
    """What every store adapter must be able to do."""

    @abstractmethod
    async def get_order(self, tenant_id: UUID, store_id: str, order_id: str) -> dict | None:
        """One order (status, eta, items, ...) or None if the store has no such order."""

    @abstractmethod
    async def get_product(self, tenant_id: UUID, store_id: str, product_id: str) -> dict | None:
        """One product (name, price, stock, ...) or None if it does not exist."""

    @abstractmethod
    async def search_products(self, tenant_id: UUID, store_id: str, query: str) -> list[dict]:
        """Products whose name or description matches the query (may be empty)."""

    @abstractmethod
    async def find_customer_by_phone(self, tenant_id: UUID, store_id: str, phone: str) -> dict | None:
        """The store's customer record for this phone number, or None."""

    @abstractmethod
    async def list_orders(self, tenant_id: UUID, store_id: str, phone: str, limit: int) -> list[dict]:
        """At most `limit` orders placed with this phone number, newest first (may be empty)."""
