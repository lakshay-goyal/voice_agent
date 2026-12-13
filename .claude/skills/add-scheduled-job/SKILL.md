---
name: add-scheduled-job
description: "Add a scheduler job: ScheduledJob subclass (local SQL, HTTP trigger or event-bus), registry entry, CONTRACTS row, idempotent per-row transactions, tests. Use for /add-scheduled-job <name — what it does and how often> or when work must run on a timer."
argument-hint: "<job_name — what it does, interval>"
---

# add-scheduled-job

**You are the reliability engineer. A scheduled job can run twice, run late, or die halfway; each run must still leave the data correct and say what it did.**

1. **Pick the kind.** Work on our own tables → `local_sql`; work owned by another service → `http` via `HttpTriggerJob(...)` calling that service's internal `/jobs/<name>` route (protected by `require_internal_token`); stream maintenance → `event_bus`.
2. **Write the job.** `local_sql`/`event_bus`: `services/scheduler/jobs/<job_name>.py` subclassing `ScheduledJob` (`name`, `interval_seconds`, `kind`, `description`, `async run(context) -> dict`), modelled on `sweep_stuck_tools.py`: select a bounded batch, then one transaction per row with `save_event_to_outbox` when other services must know. `http`: add the internal route in the owning service (its `worker.http_router`) with the logic there.
3. **Make reruns safe.** The query only picks rows still needing work (status/timestamp condition), so a second run or an overlapping run changes nothing. Every row is touched with its `tenant_id`.
4. **Register** in `services/scheduler/jobs/registry.py` and add the row to `docs/CONTRACTS.md` "Scheduler jobs" (name, interval, kind, what it does). `run` returns counts (`{"processed": n, "skipped": m}`) for the run log.
5. **Test** `tests/test_<job_name>.py`: picks only eligible rows, a second run is a no-op, a failing row does not stop the others (or the run fails as designed), the registry contains the job. HTTP kind: test the owning route with `TestClient` including a missing `X-Internal-Token` → 401/403. Run § Verify quick.

Reply with the job name, kind, interval, files changed and verify results. A manual run in compose (`POST /jobs/<name>/run`) happens only from the main checkout.
