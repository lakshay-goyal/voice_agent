# Event telemetry

Translate domain events into operational metrics, separate from the audit ledger.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [consumer.py](consumer.py) | EventTelemetryConsumer - counts every domain event in Prometheus. |
| [main.py](main.py) | Start the event telemetry worker:  python -m services.event_telemetry.main |
| [metrics.py](metrics.py) | Prometheus metrics produced by the event telemetry worker. |

## Run and verify

From the repository root: `python -m services.event_telemetry.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_event_telemetry.py](../../tests/test_event_telemetry.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
