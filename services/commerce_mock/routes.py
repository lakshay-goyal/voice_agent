"""
HTTP endpoints of the fake store (see docs/CONTRACTS.md, "Commerce mock API").

Lookups (used live by the agent's tools through MockHttpCommerceProvider):
    GET  /stores/{store_id}/orders/{order_id}
    GET  /stores/{store_id}/orders?phone=&limit=
    GET  /stores/{store_id}/products/{product_id}
    GET  /stores/{store_id}/products?query=
    GET  /stores/{store_id}/customers?phone=
    POST /stores/{store_id}/customers          (register an extra customer for a demo)

CRM (written after a call by the post-call processor, idempotent per call id):
    PUT  /stores/{store_id}/call-outcomes/{call_id}
    GET  /stores/{store_id}/call-outcomes?phone=

Webhook simulation (what a real store would do on its own):
    POST /simulate/order-delayed | refund-requested | order-shipped

Routes stay thin: data lives in StoreData, sending lives in CommerceWebhookSender.
"""

from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from services.commerce_mock.metrics import COMMERCE_MOCK_CALL_OUTCOMES, COMMERCE_MOCK_LOOKUPS
from services.commerce_mock.store_data import StoreData
from services.commerce_mock.webhook_sender import (
    CommerceWebhookSender,
    WebhookDeliveryError,
    build_webhook_body,
)

router = APIRouter()

# URL action -> (webhook "type" sent to the API, new order status in our fake store)
SIMULATED_WEBHOOKS: dict[str, tuple[str, str]] = {
    "order-delayed": ("order.delayed", "delayed"),
    "refund-requested": ("refund.requested", "refund_requested"),
    "order-shipped": ("order.shipped", "shipped"),
}


class NewCustomerRequest(BaseModel):
    """Body of POST /stores/{store_id}/customers."""

    phone: str = Field(min_length=4, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    email: str | None = None
    loyalty_tier: str = "standard"


class CallOutcomeRequest(BaseModel):
    """Body of PUT /stores/{store_id}/call-outcomes/{call_id}."""

    customer_phone: str = Field(min_length=4, max_length=32)
    intent: str = Field(min_length=1, max_length=64)
    resolution_status: str = Field(min_length=1, max_length=64)
    summary: str = Field(default="", max_length=4000)


class SimulateWebhookRequest(BaseModel):
    """Body of POST /simulate/{action}."""

    store_id: str
    customer_phone: str = Field(min_length=4, max_length=32)
    order_id: str | None = None


def get_store_data(request: Request) -> StoreData:
    return request.app.state.store_data


def get_webhook_sender(request: Request) -> CommerceWebhookSender:
    return request.app.state.webhook_sender


def require_store(store_data: StoreData, store_id: str) -> None:
    if not store_data.store_exists(store_id):
        raise HTTPException(status_code=404, detail="Unknown store")


def record_lookup(lookup: str, found: bool) -> None:
    COMMERCE_MOCK_LOOKUPS.labels(lookup, "found" if found else "not_found").inc()


@router.get("/health/live")
async def health_live() -> dict:
    return {"status": "ok"}


@router.get("/stores/{store_id}/orders/{order_id}")
async def get_order(store_id: str, order_id: str, request: Request) -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    order = store_data.get_order(store_id, order_id)
    record_lookup("order", order is not None)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.get("/stores/{store_id}/orders")
async def list_orders(
    store_id: str, phone: str, request: Request, limit: int = Query(default=10, ge=1, le=50)
) -> dict:
    """One customer's orders, newest first. The phone is required: a store never lists everybody's orders."""
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    orders = store_data.list_orders_for_phone(store_id, phone)[:limit]
    record_lookup("order_list", len(orders) > 0)
    return {"orders": orders}


@router.get("/stores/{store_id}/products/{product_id}")
async def get_product(store_id: str, product_id: str, request: Request) -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    product = store_data.get_product(store_id, product_id)
    record_lookup("product", product is not None)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@router.get("/stores/{store_id}/products")
async def search_products(store_id: str, request: Request, query: str = "") -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    products = store_data.search_products(store_id, query)
    record_lookup("product_search", len(products) > 0)
    return {"products": products}


@router.get("/stores/{store_id}/customers")
async def find_customer(store_id: str, phone: str, request: Request) -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    customer = store_data.find_customer_by_phone(store_id, phone)
    record_lookup("customer", customer is not None)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    return customer


@router.post("/stores/{store_id}/customers", status_code=201)
async def add_customer(store_id: str, body: NewCustomerRequest, request: Request) -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    customer = {
        "customer_id": "CUST-" + body.phone.lstrip("+"),
        "name": body.name,
        "phone": body.phone,
        "email": body.email,
        "loyalty_tier": body.loyalty_tier,
    }
    return store_data.add_customer(store_id, customer)


@router.put("/stores/{store_id}/call-outcomes/{call_id}")
async def save_call_outcome(store_id: str, call_id: str, body: CallOutcomeRequest, request: Request) -> dict:
    """CRM update: note the call's intent, resolution and summary on the customer (PUT = safe to repeat)."""
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    if store_data.find_customer_by_phone(store_id, body.customer_phone) is None:
        COMMERCE_MOCK_CALL_OUTCOMES.labels("customer_not_found").inc()
        raise HTTPException(status_code=404, detail="Customer not found")

    call_outcome = {"call_id": call_id, **body.model_dump()}
    created = store_data.save_call_outcome(store_id, call_id, call_outcome)
    COMMERCE_MOCK_CALL_OUTCOMES.labels("created" if created else "updated").inc()
    return {"call_id": call_id, "created": created}


@router.get("/stores/{store_id}/call-outcomes")
async def list_call_outcomes(store_id: str, phone: str, request: Request) -> dict:
    store_data = get_store_data(request)
    require_store(store_data, store_id)
    return {"call_outcomes": store_data.list_call_outcomes(store_id, phone)}


@router.post("/simulate/{action}")
async def simulate_webhook(action: str, body: SimulateWebhookRequest, request: Request) -> dict:
    """Pretend the store changed an order: send the matching signed webhook to the API."""
    if action not in SIMULATED_WEBHOOKS:
        raise HTTPException(
            status_code=404, detail=f"Unknown action. Use one of {sorted(SIMULATED_WEBHOOKS)}"
        )
    store_data = get_store_data(request)
    require_store(store_data, body.store_id)
    webhook_type, new_order_status = SIMULATED_WEBHOOKS[action]

    order = find_order_for_simulation(store_data, body)
    order_id = body.order_id or (order["order_id"] if order else "ORD-UNKNOWN")
    customer = store_data.find_customer_by_phone(body.store_id, body.customer_phone)

    data = {"order_id": order_id, "customer_phone": body.customer_phone}
    if customer is not None:
        data["customer_name"] = customer["name"]
    data.update(build_event_details(webhook_type, order))

    store_data.set_order_status(body.store_id, order_id, new_order_status)
    webhook_body = build_webhook_body(webhook_type, body.store_id, data)
    try:
        result = await get_webhook_sender(request).send(webhook_body)
    except WebhookDeliveryError:
        raise HTTPException(status_code=502, detail="The API could not be reached")
    return {"event_id": result.event_id, "api_status": result.api_status}


def find_order_for_simulation(store_data: StoreData, body: SimulateWebhookRequest) -> dict | None:
    """The given order, or the customer's latest order when no order id was given."""
    if body.order_id:
        return store_data.get_order(body.store_id, body.order_id)
    return store_data.find_latest_order_for_phone(body.store_id, body.customer_phone)


def build_event_details(webhook_type: str, order: dict | None) -> dict:
    """Extra fields a real store would include for each kind of webhook."""
    if webhook_type == "order.delayed":
        new_eta = (date.today() + timedelta(days=5)).isoformat()
        return {"reason": "carrier delay", "new_eta": new_eta}
    if webhook_type == "refund.requested":
        amount = order["total"] if order else 0.0
        currency = order["currency"] if order else "USD"
        return {"amount": amount, "currency": currency, "reason": "item not as described"}
    if webhook_type == "order.shipped":
        tracking_number = order.get("tracking_number", "TRACK-0001") if order else "TRACK-0001"
        return {"carrier": "UPS", "tracking_number": tracking_number}
    return {}
