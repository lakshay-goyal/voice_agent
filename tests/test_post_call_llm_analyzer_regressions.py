"""Pin review timeout and transcript-budget boundaries; no Docker or network needed."""

import asyncio
import os
import re

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.post_call_processor.analysis.base import CallFacts, ConversationLine
from services.post_call_processor.analysis.llm_analyzer import LlmCallAnalyzer, build_analysis_prompt
from services.post_call_processor.analysis.metrics import POST_CALL_LLM_ANALYSIS
from shared.llm.fake_client import FakeLlmClient


def test_unexpected_client_timeout_propagates_without_counting_provider_failure(caplog):
    """F1: only expiration of the analyzer's own deadline permits timeout fallback."""
    call_facts = CallFacts("completed", None, None, (ConversationLine("user", "Please refund it."),))
    timeout = TimeoutError("client bug")
    before = POST_CALL_LLM_ANALYSIS.labels(result="fallback_unavailable")._value.get()
    with pytest.raises(TimeoutError) as raised:
        asyncio.run(LlmCallAnalyzer(FakeLlmClient(fail_with=timeout)).analyze(call_facts))
    assert raised.value is timeout
    assert POST_CALL_LLM_ANALYSIS.labels(result="fallback_unavailable")._value.get() == before
    assert not [record for record in caplog.records if record.name.endswith("llm_analyzer")]


def test_exactly_filled_head_and_tail_include_their_joining_separator_in_budget():
    """F2: independently full halves must not add a 12 001st retained character."""
    head = [ConversationLine("user", "x" * 490)] + [ConversationLine("user", "x" * 489)] * 11
    tail = [ConversationLine("user", "y" * 490)] + [ConversationLine("user", "y" * 489)] * 11
    lines = tuple(head + [ConversationLine("user", "middle")] + tail)
    call_facts = CallFacts("completed", None, None, lines)
    block = build_analysis_prompt(call_facts).split("<transcript>\n")[1].split("\n</transcript>")[0]
    marker_pattern = re.compile(r"\[\.\.\. (\d+) lines omitted \.\.\.\]")
    markers = [line for line in block.splitlines() if marker_pattern.fullmatch(line)]
    retained = [line for line in block.splitlines() if not marker_pattern.fullmatch(line)]
    assert len("\n".join(retained)) <= 12_000
    assert len(markers) == 1
    assert int(marker_pattern.fullmatch(markers[0]).group(1)) == len(lines) - len(retained)
    assert retained[0] == "Customer: " + head[0].content
    assert retained[-1] == "Customer: " + tail[-1].content
    assert all(line in ["Customer: " + spoken.content for spoken in lines] for line in retained)
