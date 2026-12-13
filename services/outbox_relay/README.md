# Outbox relay

Publish committed outbox events and quarantine persistently failing rows.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [cleanup.py](cleanup.py) | Deletes old outbox rows that were already published. |
| [main.py](main.py) | Start the outbox relay:   python -m services.outbox_relay.main |
| [metrics.py](metrics.py) | Prometheus metrics that only the outbox relay uses. |
| [quarantine.py](quarantine.py) | Decision rules for "poison" outbox rows (pure functions, easy to unit test). |
| [relay.py](relay.py) | OutboxRelay - the ONLY code that publishes domain events to the event bus. |
| [repository.py](repository.py) | SQL for the outbox relay: the `outbox_events` table and its dead letters. SQL only, no logic. |

## Run and verify

From the repository root: `python -m services.outbox_relay.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_outbox_quarantine.py](../../tests/test_outbox_quarantine.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
