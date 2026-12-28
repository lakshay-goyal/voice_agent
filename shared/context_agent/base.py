"""One seam for "ask an agent about this call", so the live tool never depends on a vendor."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from uuid import UUID


class ContextAgentUnavailableError(Exception):
    """No usable answer in time, for any reason. The message is safe to log: no question, answer or token."""


@dataclass(frozen=True)
class ContextQuestion:
    """What the caller wants to know. Tenant and call come from our own calls row, never from the model."""

    tenant_id: UUID
    call_id: UUID
    question: str


@dataclass(frozen=True)
class ContextAnswer:
    """What the agent found, where it found it, and what it did (for example "e-mail queued")."""

    answered: bool  # False: the agent worked, but the company's data does not hold the answer
    answer: str
    sources: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()


class ContextAgent(ABC):
    """Answers one question from the tenant's own data."""

    @abstractmethod
    async def ask(self, question: ContextQuestion, deadline_seconds: float) -> ContextAnswer:
        """Answer within deadline_seconds or raise ContextAgentUnavailableError - never anything else."""
