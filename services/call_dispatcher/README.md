# Call dispatcher

Check call eligibility and place one recoverable, idempotent provider dial.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [call_job_repository.py](call_job_repository.py) | SQL for claiming call jobs, refusing dispatch, and recovering abandoned claims. |
| [call_reason.py](call_reason.py) | Reads facts out of a call job's free-text reason. Pure logic -> unit tested. |
| [call_repository.py](call_repository.py) | SQL for finding and failing calls whose provider webhooks never arrived. |
| [dial_attempt_repository.py](dial_attempt_repository.py) | Persist each dial attempt and its related job and call changes on one connection. |
| [dial_models.py](dial_models.py) | Describe the prepared dial and the outcomes shared by dispatch steps. |
| [dispatcher.py](dispatcher.py) | CallDispatcher - dials ONE call job when the task queue says it is due. |
| [eligibility.py](eligibility.py) | Eligibility - may we dial this customer RIGHT NOW? |
| [eligibility_refusals.py](eligibility_refusals.py) | Record eligibility refusals and quota alerts inside the dispatch transaction. |
| [eligibility_repository.py](eligibility_repository.py) | Tenant-scoped facts used to decide whether an outbound call is allowed. |
| [job_events.py](job_events.py) | Builds the events the call dispatcher emits, and records dial outcomes that |
| [main.py](main.py) | Start the call dispatcher:   python -m services.call_dispatcher.main |
| [metrics.py](metrics.py) | Prometheus metrics that only the call dispatcher uses. |
| [outbound_request.py](outbound_request.py) | Build provider requests from a committed dial plan without performing I/O. |
| [reconciliation.py](reconciliation.py) | Repair jobs - fix things that got stuck because something crashed or a |
| [repository.py](repository.py) | Keep the dispatcher's public repository API while SQL lives with its concern. |
| [routes.py](routes.py) | HTTP routes of the call dispatcher (served on port 8080 by run_worker). |
| [worker.py](worker.py) | CallDispatcherWorker - the object run_worker() starts. |
| [voice_providers/](voice_providers/) | Focused voice providers implementations and contracts |

## Run and verify

From the repository root: `python -m services.call_dispatcher.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_choose_scenario.py](../../tests/test_choose_scenario.py), [test_dispatch_eligibility.py](../../tests/test_dispatch_eligibility.py), [test_dispatch_flow.py](../../tests/test_dispatch_flow.py), [test_dispatch_repository.py](../../tests/test_dispatch_repository.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.

## Abandoned claims

`recover_stuck_jobs` counts lifetime resets in `call_jobs.recovery_resets`.
`MAX_STUCK_JOB_RESETS` defaults to 3: three old claims may return to pending;
the next detection fails the job permanently. A zero or negative cap fails it
on the first detection. Recovery emits `call_job.failed` with the count and
`will_retry=false` on give-up, so the task queue stops scheduling it. A linked
queued/ringing call is failed too; live and terminal calls stay unchanged.
The whole batch and its outbox events commit together; metrics count committed
repairs only. Recovery assumes the claiming dispatcher stopped; a dispatcher
that is merely slow can still race recovery (tracked for spec 17).
