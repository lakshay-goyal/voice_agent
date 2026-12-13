"""
Sends Vapi-shaped webhooks to our api service (POST /webhooks/vapi).

Real Vapi retries webhooks that fail, so we do the same. This also lets us
test that the api handles duplicates (it de-duplicates by semantic message keys without raw timestamps).
"""

import asyncio
import json
import time

import httpx

from services.voice_simulator.call_session import CallSession
from shared.config import Settings
from shared.telemetry import get_logger

logger = get_logger(__name__)

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = [0.5, 1.0, 2.0]


class VapiWebhookClient:
    """Send simulated provider events and decode the API's live call responses."""

    def __init__(self, api_base_url: str, webhook_secret: str, http_client: httpx.AsyncClient):
        self.webhook_url = f"{api_base_url.rstrip('/')}/webhooks/vapi"
        self.webhook_secret = webhook_secret
        self.http_client = http_client

    async def close(self) -> None:
        await self.http_client.aclose()

    # ----- the one generic sender -----

    async def send(
        self, session: CallSession, message_type: str, extra_fields: dict | None = None
    ) -> dict | None:
        """
        Send one webhook and return the api's JSON answer (or None if every attempt failed).

        The body is built ONCE before retrying, so a retry has the same timestamp
        and the api can recognise it as a duplicate.
        """
        message = {
            "type": message_type,
            "timestamp": int(time.time() * 1000),
            "call": session.to_vapi_call(),
            **(extra_fields or {}),
        }
        body = {"message": message}
        headers = {"X-Vapi-Secret": self.webhook_secret}

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = await self.http_client.post(self.webhook_url, json=body, headers=headers)
                if response.status_code < 400:
                    return response.json() if response.content else {}
                if response.status_code < 500:
                    # 4xx (like 401 wrong secret) will not fix itself, so do not retry.
                    logger.error(
                        "Webhook rejected by api",
                        extra={
                            "message_type": message_type,
                            "status_code": response.status_code,
                            "provider_call_id": session.provider_call_id,
                        },
                    )
                    return None
                problem = f"HTTP {response.status_code}"
            except (httpx.HTTPError, ValueError) as error:
                problem = repr(error)

            logger.warning(
                "Webhook attempt failed",
                extra={
                    "message_type": message_type,
                    "attempt": attempt,
                    "problem": problem,
                    "provider_call_id": session.provider_call_id,
                },
            )
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(BACKOFF_SECONDS[attempt - 1])

        logger.error(
            "Webhook gave up after retries",
            extra={"message_type": message_type, "provider_call_id": session.provider_call_id},
        )
        return None

    # ----- small helpers so scenarios read like a story -----

    async def send_status(self, session: CallSession, status: str, extra_fields: dict | None = None) -> None:
        session.status = status  # remembered for GET /calls (dial reconciliation)
        await self.send(session, "status-update", {"status": status, **(extra_fields or {})})

    async def request_transfer_destination(self, session: CallSession) -> str | None:
        """Ask the api where to forward the caller. Returns the approved number, or None."""
        answer = await self.send(session, "transfer-destination-request")
        destination = (answer or {}).get("destination")
        if isinstance(destination, dict) and destination.get("number"):
            return str(destination["number"])
        return None

    async def request_assistant(self, session: CallSession) -> dict | None:
        """Inbound calls: ask the api which assistant should answer."""
        answer = await self.send(session, "assistant-request")
        if answer and isinstance(answer.get("assistant"), dict):
            return answer["assistant"]
        return None

    async def call_tool(
        self, session: CallSession, tool_call_id: str, tool_name: str, arguments: dict
    ) -> dict | None:
        """
        Send a tool-calls webhook and decode results[0].result (a JSON string).
        Returns the decoded result, {"error": ...} if the tool failed, or None if unreachable.
        """
        tool_call = {
            "id": tool_call_id,
            "type": "function",
            "function": {"name": tool_name, "arguments": arguments},
        }
        answer = await self.send(session, "tool-calls", {"toolCallList": [tool_call]})
        if not answer or not answer.get("results"):
            return None

        first_result = answer["results"][0]
        if first_result.get("error"):
            return {"error": first_result["error"]}
        raw_result = first_result.get("result")
        if isinstance(raw_result, str):
            try:
                return json.loads(raw_result)
            except json.JSONDecodeError:
                return {"text": raw_result}
        return raw_result if isinstance(raw_result, dict) else {"value": raw_result}


def create_webhook_client(settings: Settings) -> VapiWebhookClient:
    """Factory: builds the client from settings so main.py does not need to know the details."""
    http_client = httpx.AsyncClient(timeout=10.0)
    return VapiWebhookClient(settings.api_base_url, settings.vapi_webhook_secret, http_client)
