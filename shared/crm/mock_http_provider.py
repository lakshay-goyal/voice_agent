"""Read contacts and write idempotent outcomes through commerce-mock's CRM API.

Reads run on the live path with a short per-phase timeout. Writes leave retries
to the event consumer. Only stable identifiers and error categories enter our
logs and spans; response bodies and exception messages may contain contact PII.
"""

from typing import NoReturn
from uuid import UUID

import httpx
from opentelemetry.trace import Span

from shared.commerce.mock_http_provider import url_segment
from shared.crm.base import CallOutcomeRecord, CrmContact, CrmProvider, CrmUnavailableError
from shared.telemetry import get_logger, get_tracer

CRM_READ_TIMEOUT_SECONDS = 3.0
CRM_WRITE_TIMEOUT_SECONDS = 5.0
RETRYABLE_CLIENT_ERRORS = (408, 429)

logger = get_logger(__name__)
tracer = get_tracer(__name__)


def build_crm_idempotency_key(call_id: str) -> str:
    """Use our stable call id across every retry of an outcome."""
    return f"crm:{call_id}"


def crm_url_segment(value: str) -> str:
    """Keep dot-only ids from being normalized into parent/current path segments."""
    if value in (".", ".."):
        return value.replace(".", "%2E")
    return url_segment(value)


class MockHttpCrmProvider(CrmProvider):
    """Map the mock store's customer and outcome APIs onto one CRM interface."""

    def __init__(
        self,
        base_url: str,
        read_timeout_seconds: float = CRM_READ_TIMEOUT_SECONDS,
        write_timeout_seconds: float = CRM_WRITE_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.read_timeout_seconds = read_timeout_seconds
        self.write_timeout_seconds = write_timeout_seconds
        self.transport = transport

    async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None:
        if not store_id.strip() or not phone.strip():
            return None
        context = {"tenant_id": str(tenant_id), "store_id": store_id}
        # Exception tracebacks can include HTTP exception messages with contact PII.
        with tracer.start_as_current_span("crm.find_contact", record_exception=False) as span:
            span.set_attribute("tenant_id", str(tenant_id))
            span.set_attribute("crm.store_id", store_id)
            path = f"/stores/{crm_url_segment(store_id)}"
            async with httpx.AsyncClient(
                timeout=self.read_timeout_seconds, transport=self.transport
            ) as client:
                customer = await self._get_json(
                    client, path + "/customers", phone, context, span, allow_not_found=True
                )
                if customer is None:
                    return None
                if not isinstance(customer.get("customer_id"), str):
                    self._invalid_body(context)
                outcomes = await self._get_json(client, path + "/call-outcomes", phone, context, span)
            if not isinstance(outcomes.get("call_outcomes"), list):
                self._invalid_body(context)
            records = outcomes["call_outcomes"]
            last_outcome = None
            if records:
                latest = records[-1]
                if not isinstance(latest, dict) or not isinstance(latest.get("resolution_status"), str):
                    self._invalid_body(context)
                last_outcome = latest["resolution_status"]
            tier = customer.get("loyalty_tier")
            return CrmContact(
                external_id=customer["customer_id"],
                name=customer.get("name") if isinstance(customer.get("name"), str) else None,
                email=customer.get("email") if isinstance(customer.get("email"), str) else None,
                tags=(f"loyalty:{tier}",) if isinstance(tier, str) and tier else (),
                last_outcome=last_outcome,
            )

    async def _get_json(
        self,
        client: httpx.AsyncClient,
        path: str,
        phone: str,
        context: dict[str, str],
        span: Span,
        allow_not_found: bool = False,
    ) -> dict | None:
        try:
            response = await client.get(self.base_url + path, params={"phone": phone})
        except httpx.HTTPError as error:
            logger.warning("CRM unreachable", extra={**context, "error_type": type(error).__name__})
            raise CrmUnavailableError("The CRM could not be reached") from error
        span.set_attribute("http.status_code", response.status_code)
        if allow_not_found and response.status_code == 404:
            return None
        if response.status_code != 200:
            logger.warning("CRM read failed", extra={**context, "status_code": response.status_code})
            raise CrmUnavailableError("The CRM returned an unexpected read status")
        try:
            body = response.json()
        except (ValueError, UnicodeError):
            self._invalid_body(context)
        if not isinstance(body, dict):
            self._invalid_body(context)
        return body

    @staticmethod
    def _invalid_body(context: dict[str, str]) -> NoReturn:
        logger.warning("CRM returned an unusable body", extra={**context, "error_type": "invalid_body"})
        raise CrmUnavailableError("The CRM returned an unusable body")

    async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool:
        if not store_id.strip() or not record.customer_phone.strip() or not record.call_id.strip():
            return False
        path = f"/stores/{crm_url_segment(store_id)}/call-outcomes/{crm_url_segment(record.call_id)}"
        context = {"tenant_id": str(tenant_id), "store_id": store_id, "call_id": record.call_id}
        body = {
            "customer_phone": record.customer_phone,
            "intent": record.intent,
            "resolution_status": record.resolution_status,
            "summary": record.summary,
        }
        with tracer.start_as_current_span("crm.record_call_outcome", record_exception=False) as span:
            span.set_attribute("tenant_id", str(tenant_id))
            span.set_attribute("crm.store_id", store_id)
            span.set_attribute("call.id", record.call_id)
            try:
                async with httpx.AsyncClient(
                    timeout=self.write_timeout_seconds, transport=self.transport
                ) as client:
                    response = await client.put(
                        self.base_url + path,
                        json=body,
                        headers={"Idempotency-Key": build_crm_idempotency_key(record.call_id)},
                    )
            except httpx.HTTPError as error:
                logger.warning("CRM unreachable", extra={**context, "error_type": type(error).__name__})
                raise CrmUnavailableError("The CRM could not be reached") from error
            span.set_attribute("http.status_code", response.status_code)
            if response.status_code in (200, 201):
                return True
            if 400 <= response.status_code < 500 and response.status_code not in RETRYABLE_CLIENT_ERRORS:
                if response.status_code != 404:
                    logger.warning(
                        "CRM rejected the call outcome",
                        extra={**context, "status_code": response.status_code},
                    )
                return False
            logger.warning("CRM write failed", extra={**context, "status_code": response.status_code})
            raise CrmUnavailableError("The CRM returned an unexpected write status")
