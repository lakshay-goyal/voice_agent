"""Prove provider selection and compatibility imports without Docker or Google SDKs."""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.config import Settings
from shared.events import EventBus, create_event_bus
from shared.events import event_bus
from shared.events.base import GroupHealth, PendingMessage, ReceivedMessage
from shared.events.redis_stream_event_bus import RedisStreamEventBus


def test_legacy_imports_are_the_same_contracts_and_provider():
    assert event_bus.EventBus is EventBus
    assert event_bus.GroupHealth is GroupHealth
    assert event_bus.PendingMessage is PendingMessage
    assert event_bus.ReceivedMessage is ReceivedMessage
    assert event_bus.RedisStreamEventBus is RedisStreamEventBus
    assert event_bus.create_event_bus is create_event_bus


def test_redis_factory_applies_configured_streams_without_connecting():
    settings = Settings(
        _env_file=None,
        event_bus_provider="redis",
        redis_url="redis://localhost:6379/7",
        event_stream_name="configured-events",
        dead_letter_stream_name="configured-dead-letters",
    )

    bus = create_event_bus(settings)
    try:
        assert isinstance(bus, EventBus)
        assert isinstance(bus, RedisStreamEventBus)
        assert bus.stream_name == "configured-events"
        assert bus.dead_letter_stream_name == "configured-dead-letters"
        assert bus.client.connection_pool.connection_kwargs["db"] == 7
    finally:
        asyncio.run(bus.close())


def test_pubsub_factory_delegates_without_constructing_google_clients():
    settings = Settings(_env_file=None, event_bus_provider="pubsub", pubsub_project_id="test-project")

    def create_local_pubsub_bus(selected_settings):
        return SimpleNamespace(project_id=selected_settings.pubsub_project_id)

    with patch("shared.events.pubsub_event_bus.create_pubsub_event_bus", create_local_pubsub_bus):
        bus = create_event_bus(settings)

    assert bus.project_id == "test-project"


def test_default_bus_import_and_construction_do_not_import_google_clients():
    # Use a fresh process: other tests may already have imported optional clients.
    script = '''
import asyncio
import sys

class RejectGoogleImports:
    """Fail if the default provider tries to load optional Pub/Sub libraries."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname in {"google.cloud", "google.api_core"}:
            raise AssertionError("Redis must not import optional Google clients")

sys.meta_path.insert(0, RejectGoogleImports())
from shared.config import Settings
from shared.events.factory import create_event_bus
bus = create_event_bus(Settings(_env_file=None, event_bus_provider="redis"))
asyncio.run(bus.close())
'''
    subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True)
