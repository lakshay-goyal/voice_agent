"""Start the notification worker:  python -m services.notification_service.main"""

from shared.worker_runner import run_worker

from services.notification_service.consumer import NotificationConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: NotificationConsumer(database, event_bus, settings))
