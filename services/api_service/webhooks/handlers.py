"""
Vapi webhook handler - the orchestration behind POST /webhooks/vapi.

For every webhook:
  1. classify it (classifier.py, the diagram's "Request type?" diamond)
  2. resolve the tenant from TRUSTED data (tenant_resolver.py)
  3. hand it to the right path:

     TOOL_ENVELOPE  tool-calls
         inbox (one row per tool call) + our call row, then the Secure Tool Gateway runs
         the tools SYNCHRONOUSLY and we return the results. Never waits for the event bus.

     LIVE_LOOKUP    assistant-request / transfer-destination-request
         assistant: resolve tenant, load config, then inbox + call row (+ call.received).
         transfer: inbox + call row (+ call.transfer_requested), then approved destination.

     CALL_ENVELOPE  status-update / end-of-call-report / others
         inbox + events (+ call_reports / transfer row) in ONE transaction; we only answer
         {"ok": true} after the commit ("ack async webhooks after durable commit").
         If anything fails, nothing is saved and Vapi retries.

Unknown tenant: assistant-request is rejected (HTTP 403 via UnknownTenantError);
everything else is ignored and logged - never mapped to a default tenant.
"""

import time

from services.api_service.tools.gateway import ToolGateway
from services.api_service.webhooks import classifier, normalizer, tool_envelope
from services.api_service.webhooks.call_envelope import CallEnvelopeProcessor
from services.api_service.webhooks.call_resolver import get_or_create_call
from services.api_service.webhooks.inbox import save_to_inbox
from services.api_service.webhooks.live_lookup import LiveLookupHandler
from services.api_service.webhooks.metrics import TENANT_RESOLUTIONS, WEBHOOK_SECONDS, WEBHOOKS_RECEIVED
from services.api_service.webhooks.normalizer import ProviderCallInfo
from services.api_service.webhooks.tenant_resolver import TenantResolution, UnknownTenantError, resolve_tenant
from shared.config import Settings
from shared.database.connection import Database
from shared.telemetry import get_logger, get_tracer
from shared.voice.assistant_builder import build_assistant

logger = get_logger(__name__)
tracer = get_tracer(__name__)

OK_RESPONSE = {"ok": True}
UNKNOWN_CALL_ERROR = "This call does not belong to a known business line"


class InvalidWebhookError(Exception):
    """The webhook body is missing something we cannot work without."""


class VapiWebhookHandler:
    """Route provider webhooks to call updates, assistant setup, or live tool execution."""

    def __init__(
        self, database: Database, settings: Settings, tool_gateway: ToolGateway, agent_config_cache=None
    ):
        self.database = database
        self.settings = settings
        self.tool_gateway = tool_gateway
        self.live_lookup = LiveLookupHandler(settings, agent_config_cache)
        self.call_envelope = CallEnvelopeProcessor(settings.service_name)

    async def handle(self, body: dict) -> dict:
        body = normalizer.remove_unstorable_characters(body)
        message = body.get("message")
        if not isinstance(message, dict) or not message.get("type"):
            raise InvalidWebhookError("Body must look like {'message': {'type': ...}}")

        call_info = normalizer.read_call_info(message)
        if not call_info.provider_call_id:
            raise InvalidWebhookError("message.call.id is required")

        message_type = message["type"]
        envelope = classifier.classify_message_type(message_type)
        started = time.perf_counter()

        with tracer.start_as_current_span(f"vapi webhook {message_type}") as span:
            span.set_attribute("webhook.message_type", message_type)
            span.set_attribute("webhook.envelope", envelope)
            try:
                if envelope == classifier.TOOL_ENVELOPE:
                    return await self._handle_tool_envelope(body, message, call_info)
                if message_type == "assistant-request":
                    return await self._handle_assistant_request(body, message, call_info)
                if message_type == "transfer-destination-request":
                    return await self._handle_transfer_destination_request(body, message, call_info)
                return await self._handle_call_envelope(body, message, call_info)
            finally:
                WEBHOOK_SECONDS.labels(envelope=envelope).observe(time.perf_counter() - started)

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    async def _resolve_tenant(
        self, connection, call_info: ProviderCallInfo, message_type: str
    ) -> TenantResolution | None:
        resolution = await resolve_tenant(connection, call_info)
        if resolution is None:
            TENANT_RESOLUTIONS.labels(source="unknown").inc()
            WEBHOOKS_RECEIVED.labels(message_type=message_type, outcome="unknown_tenant").inc()
            # No phone numbers in logs (PII) - the provider call id is enough to investigate.
            logger.warning(
                "Webhook for an unknown tenant ignored",
                extra={"message_type": message_type, "provider_call_id": call_info.provider_call_id},
            )
            return None
        TENANT_RESOLUTIONS.labels(source=resolution.source).inc()
        return resolution

    async def _save_to_inbox(
        self, connection, event_key: str, message_type: str, body: dict, resolution
    ) -> bool:
        is_new = await save_to_inbox(connection, event_key, message_type, body, resolution.tenant_id)
        WEBHOOKS_RECEIVED.labels(message_type=message_type, outcome="new" if is_new else "duplicate").inc()
        return is_new

    # ------------------------------------------------------------------
    # TOOL_ENVELOPE: tool-calls (live, synchronous)
    # ------------------------------------------------------------------

    async def _handle_tool_envelope(self, body: dict, message: dict, call_info: ProviderCallInfo) -> dict:
        requests = tool_envelope.read_tool_calls(message)

        async with self.database.transaction() as conn:
            resolution = await self._resolve_tenant(conn, call_info, "tool-calls")
            if resolution is None:
                return tool_envelope.build_error_results(requests, UNKNOWN_CALL_ERROR)
            call = await get_or_create_call(conn, resolution, call_info, self.settings.service_name)
            for request in requests:
                event_key = tool_envelope.build_tool_dedupe_key(
                    call_info.provider_call_id, request.provider_tool_call_id
                )
                await self._save_to_inbox(conn, event_key, "tool-calls", body, resolution)

        # Outside the transaction: the gateway records tool.requested / succeeded / failed
        # in its own short transactions. Duplicates are answered from tool_invocations.
        # `call` includes tenant_id (from our calls row), which the gateway passes to the tool.
        results = await self.tool_gateway.run_tool_calls(call, requests)
        return {"results": results}

    # ------------------------------------------------------------------
    # LIVE_LOOKUP: assistant-request, transfer-destination-request
    # ------------------------------------------------------------------

    async def _handle_assistant_request(self, body: dict, message: dict, call_info: ProviderCallInfo) -> dict:
        """Answer an inbound call: which prompt, voice and tools should the agent use?"""
        resolution = await self._resolve_tenant(self.database, call_info, "assistant-request")
        if resolution is None:
            raise UnknownTenantError("Unknown phone number")
        agent_config = await self.live_lookup.load_config_for_call(
            self.database, resolution.tenant_id, resolution.existing_call
        )
        async with self.database.transaction() as conn:
            await self._save_to_inbox(
                conn, normalizer.build_dedupe_key(message), "assistant-request", body, resolution
            )
            call = await get_or_create_call(
                conn, resolution, call_info, self.settings.service_name, agent_config=agent_config
            )
            customer_name = await self.live_lookup.find_customer_name(
                conn, resolution.tenant_id, call, call_info
            )

        # An insert loser follows the winner's stored selection after releasing the connection.
        if resolution.existing_call is None and _as_text(call.get("agent_config_id")) != _as_text(
            agent_config.get("id")
        ):
            agent_config = await self.live_lookup.load_config_for_call(
                self.database, resolution.tenant_id, call
            )
        agent_config = await self.live_lookup.keep_permitted_tools(
            self.database, resolution.tenant_id, agent_config
        )
        # After the transaction: a slow or failing lookup must not hold or break the call's row.
        company_context = await self.live_lookup.load_company_context(
            self.database, resolution.tenant_id, call
        )
        assistant = build_assistant(
            agent_config,
            server_url=f"{self.settings.public_webhook_url}/webhooks/vapi",
            webhook_secret=self.settings.vapi_webhook_secret,
            customer_name=customer_name,
            company_context=company_context,
        )
        return {"assistant": assistant}

    async def _handle_transfer_destination_request(
        self, body: dict, message: dict, call_info: ProviderCallInfo
    ) -> dict:
        async with self.database.transaction() as conn:
            resolution = await self._resolve_tenant(conn, call_info, "transfer-destination-request")
            if resolution is None:
                return {"error": UNKNOWN_CALL_ERROR}
            is_new = await self._save_to_inbox(
                conn, normalizer.build_dedupe_key(message), "transfer-destination-request", body, resolution
            )
            call = await get_or_create_call(conn, resolution, call_info, self.settings.service_name)
            # transfer row + call.transfer_requested are saved in this same transaction
            return await self.live_lookup.transfer_destination_response(
                conn, resolution.tenant_id, call, is_new
            )

    # ------------------------------------------------------------------
    # CALL_ENVELOPE: status-update, end-of-call-report, others
    # ------------------------------------------------------------------

    async def _handle_call_envelope(self, body: dict, message: dict, call_info: ProviderCallInfo) -> dict:
        message_type = message["type"]

        async with self.database.transaction() as conn:
            resolution = await self._resolve_tenant(conn, call_info, message_type)
            if resolution is None:
                return OK_RESPONSE  # ignored + logged (never guessed)

            is_new = await self._save_to_inbox(
                conn, normalizer.build_dedupe_key(message), message_type, body, resolution
            )
            if not is_new:
                logger.info(
                    "Duplicate webhook ignored",
                    extra={"message_type": message_type, "tenant_id": str(resolution.tenant_id)},
                )
                return OK_RESPONSE

            if message_type in ("status-update", "end-of-call-report"):
                call = await get_or_create_call(conn, resolution, call_info, self.settings.service_name)
                await self.call_envelope.process(conn, resolution.tenant_id, call, message)
            # Other types (transcript, conversation-update, ...) are only kept in the inbox.

        # Only reached after the commit succeeded.
        return OK_RESPONSE


def _as_text(value) -> str | None:
    """Compare UUIDs from database rows and cached JSON using the same representation."""
    return str(value) if value is not None else None
