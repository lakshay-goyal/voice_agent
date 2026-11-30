"""
CRM updater that calls the CRM API of our local fake store (services/commerce_mock).

    PUT {base_url}/stores/{store_id}/call-outcomes/{call_id}
    body {customer_phone, intent, resolution_status, summary}

PUT keyed by OUR call id is idempotent by design: sending it twice leaves one
entry. We also send an `Idempotency-Key` header, as most real CRM APIs accept one.

Answers:
    200 / 201 -> True  (saved)
    404       -> False (store or customer unknown to the CRM: nothing to update, no retry)
    other 4xx -> False (the CRM rejected OUR request, e.g. 422 for a summary longer than
                 it accepts; sending the same body again can never succeed, so retrying
                 would only dead-letter the event and block the customer summary, the
                 support alert and the callback of this call)
    408 / 429 / 5xx / network error / timeout -> CrmUnavailableError (the event is retried later)
"""

import httpx

from shared.commerce.mock_http_provider import url_segment
from shared.telemetry import get_logger, get_tracer

from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUnavailableError, CrmUpdater

# Not on the live path, but this runs inside the consumer's DB transaction, so keep it short.
CRM_TIMEOUT_SECONDS = 5.0

# Client errors that ARE worth retrying: the CRM timed out on its side or asks us to slow down.
RETRYABLE_CLIENT_ERRORS = (408, 429)

logger = get_logger(__name__)
tracer = get_tracer(__name__)


def build_crm_idempotency_key(call_id: str) -> str:
    """One CRM entry per call, however often we send it."""
    return f"crm:{call_id}"


class MockHttpCrmUpdater(CrmUpdater):
    """Save call outcomes through the local mock commerce system's CRM API."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = CRM_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        # Only tests pass a transport (e.g. httpx.ASGITransport to call the mock app in-process).
        self.transport = transport

    async def record_call_outcome(self, tenant_id: str, store_id: str, record: CallOutcomeRecord) -> bool:
        path = f"/stores/{url_segment(store_id)}/call-outcomes/{url_segment(record.call_id)}"
        body = {
            "customer_phone": record.customer_phone,
            "intent": record.intent,
            "resolution_status": record.resolution_status,
            "summary": record.summary,
        }
        headers = {"Idempotency-Key": build_crm_idempotency_key(record.call_id)}

        with tracer.start_as_current_span("crm.record_call_outcome") as span:
            span.set_attribute("tenant_id", tenant_id)
            span.set_attribute("call.id", record.call_id)
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self.transport
                ) as client:
                    response = await client.put(self.base_url + path, json=body, headers=headers)
            except httpx.HTTPError as error:
                logger.warning(
                    "CRM unreachable",
                    extra={
                        "tenant_id": tenant_id,
                        "call_id": record.call_id,
                        "error_type": type(error).__name__,
                    },
                )
                raise CrmUnavailableError("The CRM could not be reached") from error

            span.set_attribute("http.status_code", response.status_code)
            if response.status_code in (200, 201):
                return True
            if response.status_code == 404:
                return False
            if is_permanent_rejection(response.status_code):
                logger.warning(
                    "CRM rejected the call outcome, not retrying",
                    extra={
                        "tenant_id": tenant_id,
                        "call_id": record.call_id,
                        "status_code": response.status_code,
                    },
                )
                return False
            raise CrmUnavailableError(f"The CRM answered with status {response.status_code}")


def is_permanent_rejection(status_code: int) -> bool:
    """A 4xx answer (except 408 / 429) means our request is wrong: a retry gets the same answer."""
    return 400 <= status_code < 500 and status_code not in RETRYABLE_CLIENT_ERRORS
