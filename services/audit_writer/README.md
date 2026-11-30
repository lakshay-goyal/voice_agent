# Audit writer

Store a redacted business audit trail without emitting another event.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [consumer.py](consumer.py) | AuditWriterConsumer - writes EVERY accepted domain event into the `audit_log` table. |
| [main.py](main.py) | Start the audit writer worker:  python -m services.audit_writer.main |
| [repository.py](repository.py) | SQL for the business audit ledger (`audit_log`). Only SQL lives here, no decisions. |

## Run and verify

From the repository root: `python -m services.audit_writer.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_audit_terminal.py](../../tests/test_audit_terminal.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
