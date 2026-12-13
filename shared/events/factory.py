"""Choose the configured event transport without loading optional Google clients."""

from shared.config import Settings
from shared.events.base import EventBus
from shared.events.redis_stream_event_bus import RedisStreamEventBus


def create_event_bus(settings: Settings) -> EventBus:
    """FACTORY: the only place that knows which event bus class we use."""
    if settings.event_bus_provider == "pubsub":
        # Imported here: the Pub/Sub adapter needs the optional google library.
        from shared.events.pubsub_event_bus import create_pubsub_event_bus

        return create_pubsub_event_bus(settings)
    return RedisStreamEventBus(
        redis_url=settings.redis_url,
        stream_name=settings.event_stream_name,
        dead_letter_stream_name=settings.dead_letter_stream_name,
    )
