# Billing

Accrue rated usage into invoices, close billing periods, and execute payments.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [accrual.py](accrual.py) | Payload of `billing.usage.accrued` - "this usage was just added to the open invoice". |
| [consumer.py](consumer.py) | BillingConsumer - turns rated usage into lines on the tenant's open invoice. |
| [invoice_totals.py](invoice_totals.py) | Invoice totals - pure Decimal money math for invoices. |
| [invoicing.py](invoicing.py) | Finalize monthly invoices, then delegate their charges to PaymentCharger. |
| [main.py](main.py) | Compose and start the billing worker: python -m services.billing.main. |
| [metrics.py](metrics.py) | Prometheus metrics of the billing worker (scraped on METRICS_PORT 9110). |
| [periods.py](periods.py) | Billing periods - which monthly invoice a piece of usage belongs to. |
| [repository.py](repository.py) | SQL for billing: invoices, billing line items and payments. SQL only, no logic. |
| [routes.py](routes.py) | Internal job endpoints of the billing worker (served on port 8080 by run_worker). |
| [schemas.py](schemas.py) | Pydantic models at billing's boundaries: |
| [payments/](payments/) | Focused payments implementations and contracts |

## Run and verify

From the repository root: `python -m services.billing.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_stripe_mock.py](../../tests/integration/test_stripe_mock.py), [test_billing_payment_charger.py](../../tests/test_billing_payment_charger.py), [test_billing_periods.py](../../tests/test_billing_periods.py), [test_billing_usage_accrued.py](../../tests/test_billing_usage_accrued.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
