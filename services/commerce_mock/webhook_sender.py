"""
Builds, signs and sends commerce webhooks to the API (POST /webhooks/commerce).

A real store (Shopify, ...) notifies us about order changes with signed
webhooks. This module does the same so the whole flow can be demoed locally:
    commerce-mock --(signed webhook)--> api --(commerce.* event)--> workflow-engine

The signature is an HMAC of the EXACT bytes we send, so we serialize the body
once and send those same bytes (re-serializing could change spacing and
break the signature).
"""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from services.commerce_mock.metrics import COMMERCE_MOCK_WEBHOOKS_SENT
from shared.config import Settings
from shared.security.signatures import sign_body
from shared.telemetry import get_logger, get_tracer, inject_trace_context

SIGNATURE_HEADER = "X-Commerce-Signature"
SEND_TIMEOUT_SECONDS = 5.0

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class WebhookDeliveryError(Exception):
    """The API could not be reached."""


@dataclass
class WebhookSendResult:
    """Return a sent commerce event's identifier and the API's response status."""

    event_id: str
    api_status: int


def build_webhook_body(webhook_type: str, store_id: str, data: dict) -> dict:
    """The body format from docs/CONTRACTS.md "Commerce webhooks"."""
    return {
        "event_id": "evt_" + uuid4().hex,
        "type": webhook_type,
        "store_id": store_id,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }


class CommerceWebhookSender:
    """Signs a webhook body with COMMERCE_WEBHOOK_SECRET and POSTs it to the API."""

    def __init__(self, settings: Settings):
        self.webhook_url = settings.api_base_url.rstrip("/") + "/webhooks/commerce"
        self.secret = settings.commerce_webhook_secret

    async def send(self, body: dict) -> WebhookSendResult:
        raw_body = json.dumps(body).encode()
        headers = {"Content-Type": "application/json", SIGNATURE_HEADER: sign_body(raw_body, self.secret)}

        with tracer.start_as_current_span("commerce_mock.send_webhook") as span:
            span.set_attribute("commerce.webhook_type", body["type"])
            span.set_attribute("commerce.event_id", body["event_id"])
            # Pass the trace on, so the API's work shows up in the same trace in Jaeger.
            headers.update(inject_trace_context())
            try:
                async with httpx.AsyncClient(timeout=SEND_TIMEOUT_SECONDS) as client:
                    response = await client.post(self.webhook_url, content=raw_body, headers=headers)
            except httpx.HTTPError as error:
                COMMERCE_MOCK_WEBHOOKS_SENT.labels(body["type"], "unreachable").inc()
                logger.warning(
                    "Could not deliver commerce webhook",
                    extra={"event_id": body["event_id"], "error_type": type(error).__name__},
                )
                raise WebhookDeliveryError("The API could not be reached") from error

        outcome = "accepted" if response.status_code < 300 else "rejected"
        COMMERCE_MOCK_WEBHOOKS_SENT.labels(body["type"], outcome).inc()
        logger.info(
            "Commerce webhook sent",
            extra={
                "event_id": body["event_id"],
                "webhook_type": body["type"],
                "api_status": response.status_code,
            },
        )
        return WebhookSendResult(event_id=body["event_id"], api_status=response.status_code)
