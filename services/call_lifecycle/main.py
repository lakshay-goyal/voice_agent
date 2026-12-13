"""Start the call lifecycle worker:  python -m services.call_lifecycle.main"""

from shared.worker_runner import run_worker

from services.call_lifecycle.consumer import CallLifecycleConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: CallLifecycleConsumer(database, event_bus, settings))
