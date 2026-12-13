"""Tests for the call analyzer: intent, resolution status and summary (pure rules, no database)."""

import asyncio

import pytest

from services.post_call_processor.analysis import CallFacts, ConversationLine, create_call_analyzer
from services.post_call_processor.analysis.keyword_analyzer import (
    KeywordCallAnalyzer,
    decide_resolution,
    detect_intent,
    sounds_unresolved,
)
from services.post_call_processor.analysis.summary import build_summary, customer_text, lines_from_transcript
from shared.config import Settings


def customer(text: str) -> ConversationLine:
    return ConversationLine(role="user", content=text)


def agent(text: str) -> ConversationLine:
    return ConversationLine(role="assistant", content=text)


def facts(
    outcome="completed",
    lines=(),
    tool_names=(),
    callback_booked=False,
    ticket_created=False,
    provider_summary=None,
) -> CallFacts:
    return CallFacts(
        outcome=outcome,
        ended_reason="customer-ended-call",
        provider_summary=provider_summary,
        lines=tuple(lines),
        tool_names=tuple(tool_names),
        callback_booked=callback_booked,
        ticket_created=ticket_created,
    )


# ----- intent -----


def test_tool_used_wins_over_keywords():
    assert detect_intent(("lookup_order",), "i have a question about a refund") == "order_status"


def test_keywords_decide_when_no_tool_matches():
    assert detect_intent((), "i want my money back please") == "refund"
    assert detect_intent((), "where is my package") == "order_status"
    assert detect_intent((), "is the charger in stock") == "product_question"


def test_refund_rule_comes_before_order_rule():
    assert detect_intent((), "i want a refund for my order") == "refund"


def test_unknown_conversation_is_other():
    assert detect_intent(("get_customer_profile",), "hello there") == "other"


# ----- resolution -----


def test_failed_and_transferred_calls_keep_their_outcome():
    assert decide_resolution(facts(outcome="failed"), "") == ("failed", False)
    assert decide_resolution(facts(outcome="transferred"), "not solved") == ("transferred", False)


def test_callback_booked_during_the_call():
    assert decide_resolution(facts(callback_booked=True), "still not working") == (
        "callback_scheduled",
        False,
    )


def test_ticket_means_unresolved_but_no_automatic_callback():
    assert decide_resolution(facts(ticket_created=True), "that doesn't solve it") == ("unresolved", False)


def test_customer_saying_it_is_not_solved_needs_a_callback():
    assert decide_resolution(facts(), "that doesn't solve it") == ("unresolved", True)


def test_transfer_tool_on_a_completed_call_means_the_human_never_came():
    assert decide_resolution(facts(tool_names=("transfer_to_human",)), "") == ("unresolved", True)


def test_happy_call_is_resolved():
    assert decide_resolution(facts(), "great, that answers my question") == ("resolved", False)
    assert sounds_unresolved("great, thank you") is False


# ----- summary -----


def test_provider_summary_is_registered_as_is():
    assert (
        build_summary("  The customer asked about X.  ", (), "completed", None)
        == "The customer asked about X."
    )


def test_summary_is_generated_from_the_conversation():
    lines = (agent("Hello!"), customer("Where is my order?"), agent("It ships tomorrow."))
    summary = build_summary(None, lines, "completed", None)
    assert (
        summary == 'The customer said: "Where is my order?". The agent last answered: "It ships tomorrow.".'
    )


def test_generated_summary_is_short():
    summary = build_summary("", (customer("x" * 1000),), "completed", None)
    assert len(summary) < 200
    assert summary.endswith('..".')


def test_summary_for_call_without_conversation():
    assert "did not connect (customer-busy)" in build_summary(None, (), "failed", "customer-busy")
    assert build_summary(None, (), "completed", None) == "No conversation was recorded for this call."


def test_plain_text_transcript_becomes_lines():
    lines = lines_from_transcript("AI: Hello\nUser: My order is late\nnoise without label\nCustomer:   \n")
    assert lines == (agent("Hello"), customer("My order is late"))
    assert customer_text(lines) == "my order is late"


# ----- analyzer + factory -----


def test_keyword_analyzer_puts_it_all_together():
    lines = (agent("How can I help?"), customer("I have a problem with my charger. That doesn't solve it."))
    analysis = asyncio.run(KeywordCallAnalyzer().analyze(facts(lines=lines)))
    assert analysis.intent == "support"
    assert analysis.resolution_status == "unresolved"
    assert analysis.needs_callback is True
    assert analysis.summary.startswith("The customer said:")


def test_factory_creates_keyword_analyzer():
    assert isinstance(create_call_analyzer(Settings(call_analyzer_provider="Keyword")), KeywordCallAnalyzer)


def test_factory_rejects_unknown_analyzer():
    with pytest.raises(ValueError):
        create_call_analyzer(Settings(call_analyzer_provider="magic"))


def test_tp15_factory_selects_llm_with_keyword_fallback():
    from services.post_call_processor.analysis.llm_analyzer import LlmCallAnalyzer
    from shared.llm.fake_client import FakeLlmClient

    analyzer = create_call_analyzer(Settings(call_analyzer_provider=" LLM ", llm_provider="fake"))
    assert isinstance(analyzer, LlmCallAnalyzer)
    assert isinstance(analyzer.llm_client, FakeLlmClient)
    assert isinstance(analyzer.fallback, KeywordCallAnalyzer)
    assert isinstance(create_call_analyzer(Settings(call_analyzer_provider="keyword")), KeywordCallAnalyzer)
    with pytest.raises(ValueError, match=r"\('keyword', 'llm'\)"):
        create_call_analyzer(Settings(call_analyzer_provider="gpt"))
    with pytest.raises(ValueError):
        create_call_analyzer(Settings(call_analyzer_provider="llm", llm_provider="anthropic", llm_api_key=""))


def test_tp16_fact_resolution_is_shared_without_changing_keyword_rules():
    from services.post_call_processor.analysis.keyword_analyzer import resolution_from_facts

    for call_facts, expected in (
        (facts(outcome="failed"), ("failed", False)),
        (facts(outcome="transferred"), ("transferred", False)),
        (facts(callback_booked=True), ("callback_scheduled", False)),
        (facts(ticket_created=True), ("unresolved", False)),
        (facts(tool_names=("transfer_to_human",)), ("unresolved", True)),
        (facts(), None),
    ):
        assert resolution_from_facts(call_facts) == expected
