"""
Factory: turns a scenario name ("happy", "needs_ticket", "no_answer", "transfer",
"order_status", "crm_lookup", "policy_question") into a scenario object.

Adding a new scenario = write a new class + add one line to SCENARIO_CLASSES.
"""

from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.scenarios.crm_lookup import CrmLookupScenario
from services.voice_simulator.scenarios.happy_path import HappyPathScenario
from services.voice_simulator.scenarios.needs_ticket import NeedsTicketScenario
from services.voice_simulator.scenarios.no_answer import NoAnswerScenario
from services.voice_simulator.scenarios.order_status import OrderStatusScenario
from services.voice_simulator.scenarios.policy_question import PolicyQuestionScenario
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
    "crm_lookup": CrmLookupScenario,
    "policy_question": PolicyQuestionScenario,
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

    An explicit non-happy scenario always wins. Otherwise the call reason decides
    (see scenario_for_reason), so the demo can drive scenarios just by writing a
    call-job reason, without the dispatcher knowing about scenarios.
    """
    if requested and requested != DEFAULT_SCENARIO and requested in SCENARIO_CLASSES:
        return requested
    return scenario_for_reason(call_reason)


def scenario_for_reason(call_reason: str | None) -> str:
    """
    Map the call reason text to a scenario. Rules are checked top to bottom:

        "no answer"                   -> no_answer
        "transfer" / "human"          -> transfer
        "ticket" / "complaint"        -> needs_ticket
        "crm"                        -> crm_lookup
        "order" / "delay"             -> order_status
        "no-answer" (old spelling)    -> no_answer
        "policy"                      -> policy_question
        anything else (e.g. refunds)  -> happy

    This is the ONLY copy of the rule (the dispatcher used to have its own).
    "no-answer" is checked after the older words on purpose: that keeps the exact
    results the two old copies gave together. "policy" came later, so it comes last.
    """
    reason = (call_reason or "").lower()
    if "no answer" in reason:
        return "no_answer"
    if "transfer" in reason or "human" in reason:
        return "transfer"
    if "ticket" in reason or "complaint" in reason:
        return "needs_ticket"
    if "crm" in reason:
        return "crm_lookup"
    if "order" in reason or "delay" in reason:
        return "order_status"
    if "no-answer" in reason:
        return "no_answer"
    if "policy" in reason:
        return "policy_question"
    return DEFAULT_SCENARIO
