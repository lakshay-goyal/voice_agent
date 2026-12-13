"""Start the usage metering worker:  python -m services.usage_metering.main"""

from shared.worker_runner import run_worker

from services.usage_metering.consumer import UsageMeteringConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: UsageMeteringConsumer(database, event_bus, settings))
