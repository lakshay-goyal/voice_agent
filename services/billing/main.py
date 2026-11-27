"""Start the billing worker:  python -m services.billing.main"""

from shared.worker_runner import run_worker

from services.billing.consumer import BillingConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: BillingConsumer(database, event_bus, settings))
