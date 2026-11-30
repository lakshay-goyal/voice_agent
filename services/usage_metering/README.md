# Usage metering

Rate unique billable voice and tool usage using the tenant's effective prices.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [consumer.py](consumer.py) | UsageMeteringConsumer - rates billable usage and writes it to the `usage_records` ledger. |
| [main.py](main.py) | Start the usage metering worker:  python -m services.usage_metering.main |
| [metrics.py](metrics.py) | Prometheus metrics of the usage metering worker (scraped on METRICS_PORT 9104). |
| [pricing.py](pricing.py) | Pricing - turns "what happened" into "how much it costs". |
| [rate_card.py](rate_card.py) | Rate card selection - which price list applies to a tenant at a moment. |
| [repository.py](repository.py) | SQL for the usage ledger (`usage_records`) and the tenant price lists (`rate_cards`). SQL only, no logic. |

## Run and verify

From the repository root: `python -m services.usage_metering.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_pricing.py](../../tests/test_pricing.py), [test_rate_card.py](../../tests/test_rate_card.py), [test_usage_metering_no_double_count.py](../../tests/test_usage_metering_no_double_count.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
