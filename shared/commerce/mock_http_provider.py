"""
Commerce provider that calls our local fake store (services/commerce_mock) over HTTP.

This runs on the LIVE path (the caller is waiting on the phone), so the timeout
is short: if the store does not answer in a few seconds we raise
`CommerceUnavailableError` and the tool tells the caller we will follow up,
instead of leaving them in silence.
"""

from urllib.parse import quote
from uuid import UUID

import httpx

from shared.commerce.base import CommerceProvider, CommerceUnavailableError
from shared.telemetry import get_logger, get_tracer

# The voice agent should never wait longer than this for the store.
COMMERCE_TIMEOUT_SECONDS = 3.0

logger = get_logger(__name__)
tracer = get_tracer(__name__)


def url_segment(value: str) -> str:
    """
    URL-encode one path part. Order numbers come from the caller (via the LLM),
    so a value like "../admin" must never change which endpoint we call.
    """
    return quote(value, safe="")


class MockHttpCommerceProvider(CommerceProvider):
    """Talks to the commerce-mock service (port 8130) using its small REST API."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = COMMERCE_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        # Only tests pass a transport (e.g. httpx.ASGITransport to call the mock app in-process).
        self.transport = transport

    async def get_order(self, tenant_id: UUID, store_id: str, order_id: str) -> dict | None:
        path = f"/stores/{url_segment(store_id)}/orders/{url_segment(order_id)}"
        return await self._get_json(tenant_id, path, params=None)

    async def get_product(self, tenant_id: UUID, store_id: str, product_id: str) -> dict | None:
        path = f"/stores/{url_segment(store_id)}/products/{url_segment(product_id)}"
        return await self._get_json(tenant_id, path, params=None)

    async def search_products(self, tenant_id: UUID, store_id: str, query: str) -> list[dict]:
        path = f"/stores/{url_segment(store_id)}/products"
        body = await self._get_json(tenant_id, path, params={"query": query})
        if body is None:
            return []
        return list(body.get("products", []))

    async def find_customer_by_phone(self, tenant_id: UUID, store_id: str, phone: str) -> dict | None:
        # The phone goes in the query string (not the path); we never log it.
        path = f"/stores/{url_segment(store_id)}/customers"
        return await self._get_json(tenant_id, path, params={"phone": phone})

    async def _get_json(self, tenant_id: UUID, path: str, params: dict | None) -> dict | None:
        """
        GET one resource. Returns the JSON body, None on 404,
        and raises CommerceUnavailableError when the store is down or slow.
        """
        url = self.base_url + path
        with tracer.start_as_current_span("commerce.http_get") as span:
            span.set_attribute("tenant_id", str(tenant_id))
            span.set_attribute("commerce.path", path)
            try:
                # A fresh client per request keeps the code simple (no client to close at shutdown).
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self.transport
                ) as client:
                    response = await client.get(url, params=params)
            except httpx.HTTPError as error:
                logger.warning(
                    "Commerce store unreachable",
                    extra={"tenant_id": str(tenant_id), "path": path, "error_type": type(error).__name__},
                )
                raise CommerceUnavailableError("The commerce store could not be reached") from error

            span.set_attribute("http.status_code", response.status_code)
            if response.status_code == 404:
                return None
            if response.status_code >= 400:
                logger.warning(
                    "Commerce store returned an error",
                    extra={"tenant_id": str(tenant_id), "path": path, "status_code": response.status_code},
                )
                raise CommerceUnavailableError(
                    f"The commerce store answered with status {response.status_code}"
                )
            return response.json()
