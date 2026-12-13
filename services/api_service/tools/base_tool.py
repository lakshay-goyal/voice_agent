"""
The base class every tool extends.

A tool is something the AI agent can "do" during a live call, like searching
help articles or creating a ticket. Each tool lives in its own file and only
has to implement `run`.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from shared.config import Settings
from shared.database.connection import Database


@dataclass
class ToolContext:
    """Everything a tool may need to know about the call it is running in."""

    database: Database
    settings: Settings
    tenant_id: UUID  # ALWAYS from our own calls row (trusted), never from tool arguments
    call_id: UUID | None
    customer_id: UUID | None
    agent_config_id: UUID | None
    correlation_id: str | None  # we use our call id, so all events of one call are linked
    # Our tool_invocations.id. Tools with side effects (tickets, callbacks, transfers)
    # use it as an idempotency key, so a retried webhook never creates the thing twice.
    tool_invocation_id: UUID | None = None


class ToolArgumentError(ValueError):
    """The agent called the tool with missing or wrong arguments."""


def require_argument(arguments: dict, name: str) -> Any:
    """Read a required argument or fail with a message the agent can understand."""
    value = arguments.get(name)
    if value is None or value == "":
        raise ToolArgumentError(f"Missing required argument '{name}'")
    return value


class Tool(ABC):
    """Implement one tool described by the shared voice tool catalog."""

    # The registry factory checks this against shared.voice.tool_catalog.
    name: str = ""

    @abstractmethod
    async def run(self, context: ToolContext, arguments: dict) -> dict:
        """Do the work and return a JSON-friendly dict that is read back to the agent."""
