"""
Runs fake calls in the background.

The HTTP route must answer quickly (like Vapi does), so the actual call is
played in an asyncio task after the response is sent.
"""

import asyncio

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.metrics import simulated_calls_total
from services.voice_simulator.scenarios.factory import choose_scenario_name, create_scenario
from services.voice_simulator.webhook_client import VapiWebhookClient
from shared.telemetry import get_logger

logger = get_logger(__name__)

# Keep a reference to running tasks, otherwise Python may garbage-collect them mid-call.
_running_tasks: set[asyncio.Task] = set()


def start_call_in_background(
    call_session: CallSession,
    webhook_client: VapiWebhookClient,
    requested_scenario: str | None,
    is_inbound: bool = False,
) -> None:
    task = asyncio.create_task(_run_call(call_session, webhook_client, requested_scenario, is_inbound))
    _running_tasks.add(task)
    task.add_done_callback(_running_tasks.discard)


async def _run_call(
    call_session: CallSession,
    webhook_client: VapiWebhookClient,
    requested_scenario: str | None,
    is_inbound: bool,
) -> None:
    try:
        if is_inbound:
            # Like real Vapi: for inbound calls ask the api which assistant should answer.
            assistant = await webhook_client.request_assistant(call_session)
            if assistant is None:
                logger.warning(
                    "No assistant returned, using a basic one",
                    extra={"provider_call_id": call_session.provider_call_id},
                )
                assistant = {"firstMessage": "Hello! How can I help you today?"}
            call_session.assistant = assistant

        scenario_name = choose_scenario_name(requested_scenario, call_session.call_reason)
        call_session.scenario_name = scenario_name
        scenario = create_scenario(scenario_name)
        simulated_calls_total.labels(scenario=scenario.name, direction=call_session.direction).inc()

        logger.info(
            "Playing simulated call",
            extra={
                "provider_call_id": call_session.provider_call_id,
                "scenario": scenario.name,
                "direction": call_session.direction,
            },
        )
        await scenario.play(call_session, webhook_client)
        logger.info("Simulated call finished", extra={"provider_call_id": call_session.provider_call_id})
    except Exception:
        # A crash in one fake call must never take down the simulator.
        logger.exception("Simulated call crashed", extra={"provider_call_id": call_session.provider_call_id})
