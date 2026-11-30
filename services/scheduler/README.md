# Scheduler

Run registered maintenance jobs on timers or authenticated internal HTTP requests.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [main.py](main.py) | Start the scheduler ("Cloud Scheduler"):  python -m services.scheduler.main |
| [metrics.py](metrics.py) | Prometheus metrics for the scheduler (served on its METRICS_PORT, 9108). |
| [repository.py](repository.py) | SQL used by the scheduler (nothing else lives here). |
| [routes.py](routes.py) | HTTP routes of the scheduler (port 8080 in the container, 8120 on the host). |
| [runner.py](runner.py) | SchedulerRunner - our local "Cloud Scheduler". |
| [timing_rules.py](timing_rules.py) | Pure timing rules of the scheduler (no database, no clock inside). |
| [jobs/](jobs/) | Focused jobs implementations and contracts |

## Run and verify

From the repository root: `python -m services.scheduler.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_scheduler_registry.py](../../tests/test_scheduler_registry.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
