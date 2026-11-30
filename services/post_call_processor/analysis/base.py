"""
The call analyzer INTERFACE.

The post-call processor only depends on `CallAnalyzer`, never on a concrete
implementation, so the simple keyword rules can later be swapped for an LLM
(one new class + one line in factory.py) without touching the consumer.

The analyzer gets plain facts (no database rows, no customer contact details)
and returns a small `CallAnalysis`. That keeps every implementation easy to test.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

# How the call ended (the `outcome` of call.finalized, see docs/CONTRACTS.md).
OUTCOME_COMPLETED = "completed"
OUTCOME_FAILED = "failed"
OUTCOME_TRANSFERRED = "transferred"

# Resolution status values saved in calls.resolution_status.
RESOLUTION_RESOLVED = "resolved"
RESOLUTION_UNRESOLVED = "unresolved"
RESOLUTION_TRANSFERRED = "transferred"
RESOLUTION_CALLBACK_SCHEDULED = "callback_scheduled"
RESOLUTION_FAILED = "failed"

# Roles of a conversation line.
ROLE_CUSTOMER = "user"
ROLE_ASSISTANT = "assistant"


@dataclass(frozen=True)
class ConversationLine:
    """One spoken line. `role` is "user" (the customer), "assistant" or something else (e.g. "tool")."""

    role: str
    content: str


@dataclass(frozen=True)
class CallFacts:
    """Everything an analyzer may look at for one finished call."""

    outcome: str                                  # completed | failed | transferred
    ended_reason: str | None
    provider_summary: str | None                  # summary written by the voice provider (may be empty)
    lines: tuple[ConversationLine, ...]           # the conversation, in order
    tool_names: tuple[str, ...] = ()              # every tool the agent used (any result)
    callback_booked: bool = False                 # schedule_callback succeeded during the call
    ticket_created: bool = False                  # create_support_ticket succeeded during the call


@dataclass(frozen=True)
class CallAnalysis:
    """The analyzer's conclusions about one call."""

    intent: str                 # e.g. order_status, refund, product_question, support, other
    resolution_status: str      # one of the RESOLUTION_* values
    summary: str                # never empty
    needs_callback: bool        # True = we should call the customer back automatically


class CallAnalyzer(ABC):
    """Works out intent, resolution status and summary of a finished call."""

    @abstractmethod
    async def analyze(self, facts: CallFacts) -> CallAnalysis:
        """Return the conclusions. Async so a future LLM implementation can call an API."""
