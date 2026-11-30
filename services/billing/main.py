"""Compose and start the billing worker: python -m services.billing.main."""

from shared.config import Settings
from shared.database.connection import Database
from shared.events import EventBus
from shared.worker_runner import run_worker

from services.billing.consumer import BillingConsumer
from services.billing.invoicing import InvoiceCloser
from services.billing.payments.factory import create_payment_provider
from services.billing.routes import build_jobs_router


def create_billing_worker(database: Database, event_bus: EventBus, settings: Settings) -> BillingConsumer:
    """Wire usage consumption and scheduled billing jobs at the process boundary."""
    consumer = BillingConsumer(database, event_bus, settings)
    payment_provider = create_payment_provider(settings)
    invoice_closer = InvoiceCloser(database, payment_provider, settings)
    consumer.invoice_closer = invoice_closer
    consumer.http_router = build_jobs_router(invoice_closer, invoice_closer.payment_charger)
    return consumer


if __name__ == "__main__":
    run_worker(create_billing_worker)
