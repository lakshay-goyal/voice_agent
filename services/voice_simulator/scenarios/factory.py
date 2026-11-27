"""
Factory: turns a scenario name ("happy", "needs_ticket", "no_answer", "transfer",
"order_status") into a scenario object.

Adding a new scenario = write a new class + add one line to SCENARIO_CLASSES.
"""

from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.scenarios.happy_path import HappyPathScenario
from services.voice_simulator.scenarios.needs_ticket import NeedsTicketScenario
from services.voice_simulator.scenarios.no_answer import NoAnswerScenario
from services.voice_simulator.scenarios.order_status import OrderStatusScenario
from services.voice_simulator.scenarios.transfer import TransferScenario
from shared.telemetry import get_logger

logger = get_logger(__name__)

DEFAULT_SCENARIO = "happy"

SCENARIO_CLASSES: dict[str, type[CallScenario]] = {
    "happy": HappyPathScenario,
    "needs_ticket": NeedsTicketScenario,
    "no_answer": NoAnswerScenario,
    "transfer": TransferScenario,
    "order_status": OrderStatusScenario,
}

SCENARIO_NAMES = list(SCENARIO_CLASSES.keys())


def create_scenario(name: str | None) -> CallScenario:
    """Unknown or empty names fall back to the happy path instead of crashing the call."""
    scenario_class = SCENARIO_CLASSES.get(name or DEFAULT_SCENARIO)
    if scenario_class is None:
        logger.warning("Unknown scenario, using happy path", extra={"scenario": name})
        scenario_class = SCENARIO_CLASSES[DEFAULT_SCENARIO]
    return scenario_class()


def choose_scenario_name(requested: str | None, call_reason: str | None) -> str:
    """
    Pick the scenario for a call.

    An explicit non-happy scenario always wins. Otherwise we look for hints in the
    call reason (e.g. "no answer", "ticket") so the demo can drive scenarios just by
    writing a call-job reason, without the dispatcher knowing about scenarios.
    """
    if requested and requested != DEFAULT_SCENARIO and requested in SCENARIO_CLASSES:
        return requested

    reason = (call_reason or "").lower()
    if "no answer" in reason or "no-answer" in reason:
        return "no_answer"
    if "ticket" in reason or "complaint" in reason:
        return "needs_ticket"
    if "transfer" in reason or "human" in reason:
        return "transfer"
    if "order" in reason:
        return "order_status"
    return DEFAULT_SCENARIO
