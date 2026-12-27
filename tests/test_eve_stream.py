"""Reading one Eve turn: the real recorded stream, unknown records and broken results. No Docker needed."""

import asyncio
import json
import os
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from shared.context_agent import ContextAgentUnavailableError
from shared.context_agent.eve_stream import EveTurnReader, parse_answer, split_lines

FIXTURES = Path(__file__).resolve().parents[1] / "context_agent/test/fixtures"
GOOD_RESULT = {"answered": True, "answer": "Yes.", "sources": ["Refund policy"], "actions": []}


def event_line(*facts) -> bytes:
    return json.dumps({"at": "2026-12-22T00:00:00Z", "facts": list(facts)}).encode()


def result_fact(value) -> dict:
    return {"type": "content.completed", "data": {"kind": "result", "value": value}}


def settled_fact(outcome="completed") -> dict:
    return {"type": "turn.settled", "data": {"turnId": "turn_0", "outcome": outcome}}


def read(*lines) -> EveTurnReader:
    reader = EveTurnReader()
    for line in lines:
        reader.read_line(line)
    return reader


def test_recorded_stream_of_a_real_eve_turn_gives_its_answer():
    reader = read(*(FIXTURES / "session-stream.ndjson").read_bytes().split(b"\n"))
    assert reader.is_finished
    answer = reader.read_answer()
    assert answer.answered is True
    assert "refund for order A-1001" in answer.answer
    assert answer.sources == ("Refund policy", "order A-1001")
    assert answer.actions == ()


def test_only_stored_lines_move_the_reconnect_position():
    reader = read(
        b'{"$eve":"heartbeat"}',
        event_line({"type": "turn.started", "data": {}}),
        b'{"progress":{"type":"content.delta","data":{}}}',
        b'{"$eve":"stream.lease-ended"}',
        b"",
    )
    assert reader.next_line == 2
    assert not reader.is_finished
    reader.read_line(b'{"$eve":"position","next":7}')
    assert reader.next_line == 7


def test_unknown_records_and_facts_are_skipped():
    reader = read(
        b'{"$eve":"something-new","x":1}',
        b'{"future":true}',
        b"[1]",
        event_line({"type": "new.family", "data": {}}, {"type": "turn.settled"}, "text", None),
        event_line(result_fact(GOOD_RESULT), settled_fact()),
    )
    assert reader.read_answer().answer == "Yes."


def test_facts_after_the_settled_turn_on_the_same_line_still_count():
    assert read(event_line(settled_fact(), result_fact(GOOD_RESULT))).read_answer().answered


def test_last_result_wins_after_a_retried_model_run():
    second = {**GOOD_RESULT, "answer": "No."}
    reader = read(event_line(result_fact(GOOD_RESULT)), event_line(result_fact(second), settled_fact()))
    assert reader.read_answer().answer == "No."


@pytest.mark.parametrize(
    "lines",
    [
        [event_line(result_fact(GOOD_RESULT), settled_fact("failed"))],
        [event_line(result_fact(GOOD_RESULT), settled_fact("cancelled"))],
        [event_line(settled_fact())],
        [event_line({"type": "turn.paused", "data": {"awaiting": [{"interactionId": "i"}]}})],
        [event_line({"type": "session.ended", "data": {"outcome": "failed"}})],
        [b'{"$eve":"stream.ended"}'],
    ],
    ids=["failed", "cancelled", "no-result", "paused", "session-ended", "stream-ended"],
)
def test_turn_without_a_usable_end_is_unavailable(lines):
    reader = read(*lines)
    assert reader.is_finished
    with pytest.raises(ContextAgentUnavailableError):
        reader.read_answer()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "Yes.",
        {**GOOD_RESULT, "answered": "true"},
        {**GOOD_RESULT, "answer": None},
        {**GOOD_RESULT, "answer": "  "},
        {**GOOD_RESULT, "sources": "Refund policy"},
        {**GOOD_RESULT, "actions": [1]},
        {"answered": True, "answer": "Yes."},
    ],
)
def test_result_with_the_wrong_shape_is_unavailable(value):
    with pytest.raises(ContextAgentUnavailableError):
        parse_answer(value)


def test_line_that_is_not_json_is_unavailable():
    with pytest.raises(ContextAgentUnavailableError):
        read(b"<html>")


def test_lines_are_split_only_at_newlines_and_across_chunks():
    text = json.dumps({"answer": "a\u2028b\u0085c"}, ensure_ascii=False).encode()

    async def chunks():
        for position in range(0, len(text), 3):
            yield text[position : position + 3]
        yield b"\nlast"

    async def run():
        return [line async for line in split_lines(chunks())]

    assert asyncio.run(run()) == [text, b"last"]
