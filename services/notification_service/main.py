"""Compose and start notification delivery and its authenticated repair route."""

from shared.config import Settings
from shared.database.connection import Database
from shared.events import EventBus
from shared.worker_runner import run_worker

from services.notification_service.consumer import NotificationConsumer
from services.notification_service.routes import build_notification_jobs_router
from services.notification_service.stuck_sweep import StuckNotificationSweeper


def create_notification_worker(
    database: Database, event_bus: EventBus, settings: Settings
) -> NotificationConsumer:
    """Keep delivery and repair ownership inside the notification worker."""
    consumer = NotificationConsumer(database, event_bus, settings)
    consumer.http_router = build_notification_jobs_router(StuckNotificationSweeper(database, settings))
    return consumer


if __name__ == "__main__":
    run_worker(create_notification_worker)
