"""
KeywordCallAnalyzer - works out intent and resolution with simple, readable rules.

No AI model and no account needed, and every rule is a plain function that is
unit tested in tests/test_post_call_analysis.py.

Intent (after-call step A9):
    1. the TOOLS the agent used are the strongest hint (lookup_order -> order_status, ...)
    2. otherwise KEYWORDS in what the customer said ("refund", "delivery", ...)
    3. otherwise "other"
    The rules are checked in the order of INTENT_RULES; the first match wins.

Resolution status (after-call step A9):
    failed call                       -> failed
    transferred to a human            -> transferred
    callback booked during the call   -> callback_scheduled
    support ticket created            -> unresolved (the ticket owns the follow-up, no callback)
    asked for a human but stayed with the AI, or said it is not solved
                                      -> unresolved + needs_callback
    anything else                     -> resolved
"""

from dataclasses import dataclass

from services.post_call_processor.analysis.base import (
    OUTCOME_FAILED,
    OUTCOME_TRANSFERRED,
    RESOLUTION_CALLBACK_SCHEDULED,
    RESOLUTION_FAILED,
    RESOLUTION_RESOLVED,
    RESOLUTION_TRANSFERRED,
    RESOLUTION_UNRESOLVED,
    CallAnalysis,
    CallAnalyzer,
    CallFacts,
)
from services.post_call_processor.analysis.summary import build_summary, customer_text

INTENT_OTHER = "other"
TRANSFER_TOOL_NAME = "transfer_to_human"


@dataclass(frozen=True)
class IntentRule:
    """Associate an intent with the tool names and keywords that suggest it."""

    intent: str
    tool_names: tuple[str, ...]
    keywords: tuple[str, ...]


# Order matters: "I want a refund for my order" is a refund, not an order status question.
INTENT_RULES: tuple[IntentRule, ...] = (
    IntentRule("refund", (), ("refund", "money back", "reimburse", "return my", "return the")),
    IntentRule(
        "order_status",
        ("lookup_order",),
        ("order", "delivery", "package", "shipping", "shipped", "tracking", "where is my"),
    ),
    IntentRule("product_question", ("get_product_info",), ("product", "price", "in stock", "available")),
    IntentRule(
        "support", ("create_support_ticket",), ("problem", "broken", "not working", "issue", "complaint")
    ),
    IntentRule("human_request", (TRANSFER_TOOL_NAME,), ("real person", "a human", "speak to someone")),
    IntentRule("callback_request", ("schedule_callback",), ("call me back", "call back")),
    IntentRule("general_question", ("search_knowledge_base",), ("question",)),
)

# Things a customer says when the problem is NOT solved.
UNRESOLVED_PHRASES: tuple[str, ...] = (
    "not solved",
    "not resolved",
    "doesn't solve",
    "does not solve",
    "didn't help",
    "did not help",
    "still not",
    "still broken",
    "not working",
    "not happy",
    "real person",
    "speak to a human",
    "talk to a human",
)


def detect_intent(tool_names: tuple[str, ...], spoken_text: str) -> str:
    """First pass: tools (hard evidence). Second pass: keywords. Else 'other'."""
    for rule in INTENT_RULES:
        if any(tool_name in tool_names for tool_name in rule.tool_names):
            return rule.intent
    for rule in INTENT_RULES:
        if any(keyword in spoken_text for keyword in rule.keywords):
            return rule.intent
    return INTENT_OTHER


def sounds_unresolved(spoken_text: str) -> bool:
    """True when the customer said something like "that doesn't solve it"."""
    return any(phrase in spoken_text for phrase in UNRESOLVED_PHRASES)


def resolution_from_facts(facts: CallFacts) -> tuple[str, bool] | None:
    """Keep recorded outcomes and follow-up actions authoritative for every analyzer."""
    if facts.outcome == OUTCOME_FAILED:
        return RESOLUTION_FAILED, False
    if facts.outcome == OUTCOME_TRANSFERRED:
        return RESOLUTION_TRANSFERRED, False
    if facts.callback_booked:
        return RESOLUTION_CALLBACK_SCHEDULED, False
    if facts.ticket_created:
        return RESOLUTION_UNRESOLVED, False
    # A transfer tool on a call that was NOT transferred = the customer wanted a human and did not get one.
    if TRANSFER_TOOL_NAME in facts.tool_names:
        return RESOLUTION_UNRESOLVED, True
    return None


def decide_resolution(facts: CallFacts, spoken_text: str) -> tuple[str, bool]:
    """Use recorded facts first, then the existing unresolved-phrase heuristic."""
    factual_resolution = resolution_from_facts(facts)
    if factual_resolution is not None:
        return factual_resolution
    if sounds_unresolved(spoken_text):
        return RESOLUTION_UNRESOLVED, True
    return RESOLUTION_RESOLVED, False


class KeywordCallAnalyzer(CallAnalyzer):
    """Rule-based analyzer (CALL_ANALYZER_PROVIDER=keyword, the default)."""

    async def analyze(self, facts: CallFacts) -> CallAnalysis:
        spoken_text = customer_text(facts.lines)

        intent = detect_intent(facts.tool_names, spoken_text)
        resolution_status, needs_callback = decide_resolution(facts, spoken_text)
        summary = build_summary(facts.provider_summary, facts.lines, facts.outcome, facts.ended_reason)
        return CallAnalysis(
            intent=intent,
            resolution_status=resolution_status,
            summary=summary,
            needs_callback=needs_callback,
        )
