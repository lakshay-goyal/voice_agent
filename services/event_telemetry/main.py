"""Start the event telemetry worker:  python -m services.event_telemetry.main"""

from shared.worker_runner import run_worker

from services.event_telemetry.consumer import EventTelemetryConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: EventTelemetryConsumer(database, event_bus, settings))
