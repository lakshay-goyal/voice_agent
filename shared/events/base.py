"""Provider-independent event bus contract and delivery metadata.

Consumers depend on these types so that Redis Streams and Pub/Sub can share
one processing loop without knowing how either provider stores messages.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from shared.events.domain_event import DomainEvent
from shared.events.retry_policy import PendingMessage


@dataclass
class ReceivedMessage:
    """One message read from the stream."""

    message_id: str
    event: DomainEvent | None  # None when the message could not be parsed
    raw_data: str


@dataclass
class GroupHealth:
    """How far behind one consumer group is."""

    group: str
    lag: int | None  # entries not read yet (None = the bus cannot tell)
    pending: int  # entries read but not acknowledged yet


class EventBus(ABC):
    """What every event bus must be able to do."""

    @abstractmethod
    async def publish(self, event: DomainEvent) -> str:
        """Publish an envelope and return its provider-assigned message id."""

    @abstractmethod
    async def create_consumer_group(self, group_name: str) -> None:
        """Create a subscription if this consumer group does not already exist."""

    @abstractmethod
    async def read_new_messages(
        self, group_name: str, consumer_name: str, count: int = 10, block_ms: int = 2000
    ) -> list[ReceivedMessage]:
        """Read new deliveries, retaining invalid envelopes for dead-letter handling."""

    @abstractmethod
    async def list_pending(self, group_name: str, count: int = 100) -> list[PendingMessage]:
        """Messages of this group that were delivered but not acknowledged, oldest first."""

    @abstractmethod
    async def claim_messages(
        self, group_name: str, consumer_name: str, message_ids: list[str], min_idle_ms: int
    ) -> list[ReceivedMessage]:
        """Take ownership of these pending messages (only those idle >= min_idle_ms) to handle them again."""

    @abstractmethod
    async def acknowledge(self, group_name: str, message_id: str) -> None:
        """Mark a delivery as successfully handled by this consumer group."""

    @abstractmethod
    async def publish_dead_letter(self, consumer_name: str, raw_data: str, error_message: str) -> None:
        """Publish a diagnostic copy of a failed delivery after it is persisted."""

    @abstractmethod
    async def stream_health(self) -> list[GroupHealth]:
        """Lag + pending per consumer group (empty list when the bus cannot tell)."""

    @abstractmethod
    async def stream_length(self) -> int | None:
        """Number of entries kept in the event stream (None when the bus cannot tell)."""

    @abstractmethod
    async def trim_acknowledged(self) -> int:
        """Delete entries every group has read AND acknowledged. Returns how many were deleted."""

    @abstractmethod
    async def is_healthy(self) -> bool:
        """Report whether the transport is reachable."""

    @abstractmethod
    async def close(self) -> None:
        """Release provider resources during worker shutdown."""
