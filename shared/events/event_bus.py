"""Compatibility imports for callers using the original event bus module.

New code should import contracts from ``base``, the Redis adapter from
``redis_stream_event_bus``, and provider selection from ``factory``.
"""

from shared.events.base import EventBus, GroupHealth, PendingMessage, ReceivedMessage
from shared.events.factory import create_event_bus
from shared.events.redis_stream_event_bus import RedisStreamEventBus

__all__ = [
    "EventBus",
    "GroupHealth",
    "PendingMessage",
    "ReceivedMessage",
    "RedisStreamEventBus",
    "create_event_bus",
]
