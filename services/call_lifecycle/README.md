# Call lifecycle

Update conversation state and finalize each call once.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [call_status.py](call_status.py) | The order of `calls.status` values and the "never move backwards" rule. |
| [consumer.py](consumer.py) | CallLifecycleConsumer - keeps the `calls` table in sync with what happens on the phone |
| [finalizer.py](finalizer.py) | CallFinalizer - the last step of every call ("Finalize / emit" in the diagram). |
| [main.py](main.py) | Start the call lifecycle worker:  python -m services.call_lifecycle.main |
| [metrics.py](metrics.py) | Prometheus metrics for the call lifecycle worker (shown on the worker's /metrics port). |
| [outcome.py](outcome.py) | Pure helper functions for the call lifecycle (no database, easy to unit test). |
| [repository.py](repository.py) | All SQL used by the call lifecycle worker. |

## Run and verify

From the repository root: `python -m services.call_lifecycle.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_call_outcome.py](../../tests/test_call_outcome.py), [test_call_status.py](../../tests/test_call_status.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.


## Missing and late reports

`call.report.missing` finalizes an `ended` call from its stored timestamps and
ended reason after `REPORT_GRACE_MINUTES` (default 10). A report already saved by
the API wins over that timeout. Other statuses are unchanged.

Late `call.report.received` events fill empty fields and store conversation lines
on `finalized`/`failed` calls, then emit `call.report.enriched` for downstream
processing. They preserve status and billed duration and never finalize again.
`late_report_duration_drift_seconds` records the absolute difference from the
first billed duration; a NULL stored duration counts as zero.
