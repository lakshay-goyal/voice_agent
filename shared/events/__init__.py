"""Public event-processing contracts and helpers shared by services."""

from shared.events.base_consumer import BaseEventConsumer
from shared.events.domain_event import DomainEvent
from shared.events.base import EventBus
from shared.events.factory import create_event_bus
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox

__all__ = [
    "BaseEventConsumer",
    "DomainEvent",
    "EventBus",
    "EventType",
    "create_event_bus",
    "save_event_to_outbox",
]
