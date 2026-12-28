"""
Reads the event stream of one Eve turn (stream version 27). No network, so it is easy to test.

The stream is NDJSON: one JSON object per line. Three kinds of lines exist:

    {"at": "...", "facts": [...]}       stored: everything one state change recorded
    {"progress": {...}}                 stored: streamed text, which we do not need
    {"$eve": "heartbeat" | ...}         transport: says something about the connection

Only STORED lines count for `startIndex`, the position to continue from after a
reconnect. Eve may add new facts and records in a minor release, so everything
we do not know is skipped.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from shared.context_agent.base import ContextAgentUnavailableError, ContextAnswer

EVE_STREAM_VERSION = "27"
RESULT_KIND = "result"


@dataclass
class EveTurnReader:
    """Collects what we need from the lines of one turn, across reconnects."""

    next_line: int = 0  # the startIndex for a reconnect
    turn_outcome: str | None = None  # completed | failed | cancelled, once the turn has settled
    is_paused: bool = False  # the turn waits for a person, and nobody will answer
    session_has_ended: bool = False
    result: Any = field(default=None, repr=False)  # repr=False: an answer must never reach a log

    @property
    def is_finished(self) -> bool:
        return self.turn_outcome is not None or self.is_paused or self.session_has_ended

    def read_line(self, line: bytes) -> None:
        """Take in one line. A line is read completely, because its facts belong together."""
        if not line.strip():
            return
        try:
            record = json.loads(line)
        except ValueError:
            raise ContextAgentUnavailableError("The agent sent a line that is not JSON") from None

        if isinstance(record, dict) and isinstance(record.get("$eve"), str):
            self._read_transport_record(record)
            return
        self.next_line += 1
        facts = record.get("facts") if isinstance(record, dict) else None
        for fact in facts if isinstance(facts, list) else []:
            self._read_fact(fact)

    def _read_transport_record(self, record: dict) -> None:
        """
        A heartbeat needs no reaction. After "stream.lease-ended" the server closes the
        connection, and the client continues from next_line.
        """
        if record["$eve"] == "stream.ended":
            self.session_has_ended = True
        elif record["$eve"] == "position" and isinstance(record.get("next"), int):
            self.next_line = max(self.next_line, record["next"])

    def _read_fact(self, fact: Any) -> None:
        if not isinstance(fact, dict) or not isinstance(fact.get("data"), dict):
            return
        fact_type, data = fact.get("type"), fact["data"]
        if fact_type == "content.completed" and data.get("kind") == RESULT_KIND:
            # A retried model run can send a second result; the last one counts.
            self.result = data.get("value")
        elif fact_type == "turn.settled":
            self.turn_outcome = str(data.get("outcome"))
        elif fact_type == "turn.paused":
            self.is_paused = True
        elif fact_type == "session.ended":
            self.session_has_ended = True

    def read_answer(self) -> ContextAnswer:
        """The answer of the finished turn; anything but a completed turn is "unavailable"."""
        if self.turn_outcome is None:
            reason = "paused for a person" if self.is_paused else "ended without a settled turn"
            raise ContextAgentUnavailableError(f"The agent's turn {reason}")
        if self.turn_outcome != "completed":
            raise ContextAgentUnavailableError("The agent's turn failed or was cancelled")
        return parse_answer(self.result)


def parse_answer(value: Any) -> ContextAnswer:
    """Check the structured result ourselves: a half answer must not be read to a caller."""
    if not isinstance(value, dict):
        raise ContextAgentUnavailableError("The agent sent no structured result")
    answered, answer = value.get("answered"), value.get("answer")
    if not isinstance(answered, bool) or not isinstance(answer, str):
        raise ContextAgentUnavailableError("The agent's result has the wrong shape")
    if answered and not answer.strip():
        raise ContextAgentUnavailableError("The agent's result has an empty answer")
    return ContextAnswer(
        answered=answered,
        answer=answer.strip(),
        sources=_read_text_list(value, "sources"),
        actions=_read_text_list(value, "actions"),
    )


def _read_text_list(value: dict, key: str) -> tuple[str, ...]:
    items = value.get(key)
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise ContextAgentUnavailableError(f"The agent's result has no valid '{key}' list")
    return tuple(items)


async def split_lines(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    r"""
    Split on "\n" only. httpx's aiter_lines() also splits on characters like U+2028, which
    are legal inside a JSON string and would cut an answer in two.
    """
    buffer = b""
    async for chunk in chunks:
        *complete_lines, buffer = (buffer + chunk).split(b"\n")
        for line in complete_lines:
            yield line
    if buffer:
        yield buffer
