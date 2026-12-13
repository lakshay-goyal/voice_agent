# Spec 16 — Stuck-job reset cap

Feature: 001-architecture-revamp · Task: T16 · Tier: deep · P: P12 · Depends: T10 (same `reconciliation.py`)

## Problem
`DispatchReconciler.recover_stuck_jobs` (`services/call_dispatcher/reconciliation.py`) puts every job stuck in `claimed`
back to `pending` with `call_job.failed {will_retry: true}` (`call_job_repository.reset_stuck_claimed_jobs`) forever: a job
that crashes the dispatcher every time it is claimed is re-queued every few minutes with no counter and no end (F18).
When this task is done each reset is counted in `call_jobs.recovery_resets`; once a job has been reset
`max_stuck_job_resets` times, the next recovery fails it instead — job through the dispatcher's existing give-up SQL —
and emits `call_job.failed` with `will_retry: false` and `resets`, plus `call.failed` only when an undialed call of the
job was actually failed, so the task queue stops re-enqueuing it.

## Requirements
- **R1** (P12) Migration `022_call_job_recovery_resets.sql` shall add `call_jobs.recovery_resets INT NOT NULL DEFAULT 0`
  with a CHECK `recovery_resets >= 0`.
- **R2** (P12) When `recover_stuck_jobs` runs, the dispatcher shall, in one transaction, lock at most `ROWS_PER_RUN` jobs
  of any tenant whose status is `claimed` and `claimed_at` is older than `stuck_job_minutes` (`FOR UPDATE SKIP LOCKED`,
  oldest first) and decide each with `decide_stuck_job_action(recovery_resets, settings.max_stuck_job_resets)`.
- **R3** (P12) When a locked job's `recovery_resets` is below `max_stuck_job_resets`, the dispatcher shall set it
  `pending`, `scheduled_at = now()`, `recovery_resets = recovery_resets + 1`, `last_error = 'reset by recovery: stuck in
  claimed'`, save `call_job.failed {call_job_id, error: "stuck in claimed (dispatcher stopped before dialing)", attempt,
  will_retry: true, next_attempt_at, resets}` with `resets` = the new count, and count
  `call_dispatcher_repairs_total{recover_stuck_jobs, reset}`.
- **R4** (P12) When a locked job's `recovery_resets` is equal to or above `max_stuck_job_resets`, the dispatcher shall
  give up: fail the job through `DispatchRepository.mark_job_failed(connection, tenant_id, job_id, None, None, error)`
  with `error = "gave up: stuck in claimed after <n> recovery resets"`, leave `recovery_resets` unchanged, and save
  `call_job.failed {call_job_id, error, attempt, will_retry: false, next_attempt_at: null, resets: <n>}`.
- **R5** (P12) When the dispatcher gives up on a job that has a `call_id`, it shall fail that call with
  `fail_undialed_call` (status `failed`, `ended_reason='error'`, only while `queued` / `ringing`) and save
  `call.failed {reason: error, call_job_id, provider_call_id: null}` only if that call was actually changed; a job
  without `call_id`, or whose call is already past `ringing` or final, gets no `call.failed`.
- **R6** (P12) When the dispatcher gives up on a stuck job, it shall count `call_jobs_failed_total{will_retry="false"}`
  and `call_dispatcher_repairs_total{recover_stuck_jobs, gave_up}`.
- **R7** (P12) The `recover_stuck_jobs` method shall return the number of jobs reset plus the number given up.
- **R8** (P12) If a job is no longer `claimed` when the reset UPDATE runs, or belongs to another tenant than the one given,
  then `reset_claimed_job` shall change nothing and return `None`, and the dispatcher shall save no event for it.
- **R9** (P12) When the task queue receives the give-up `call_job.failed` (`will_retry: false`), it shall create no dial
  task (existing rule `services/task_queue/commands.py::find_delivery_time`, unchanged).
- **R10** (P12) The `Settings` shall have `max_stuck_job_resets: int = 3` (env `MAX_STUCK_JOB_RESETS`); a value of 0 or
  below gives up on the first stuck detection.
- **R11** (P12) If any write or event save in the recovery transaction raises, then the dispatcher shall roll back the
  whole run (no job reset or failed, no counter or call changed, no event) and re-raise, so the next scheduler run retries
  from the same state.
- **R12** (P12) The lock query shall use `FOR UPDATE SKIP LOCKED` and the reset UPDATE shall re-check
  `status = 'claimed'`, so overlapping runs handle each job at most once (guaranteed by SQL shape, TP06).

## Decisions
- TDD edge review adds TP17–TP20; TP04 also checks oldest-first selection with limit1 and TP06 pins LIMIT. Postgres recovery tests shadow call_jobs/calls/outbox_events with rolled-back private temporary LIKE-public tables, preventing cross-tenant scans from locking or changing ambient running-stack rows.
- The counter lives on the job row and is never reset: it counts recovery resets over the job's whole life — see Q3.
- Cap semantics: `max_stuck_job_resets` = resets allowed; the `(max+1)`-th stuck detection gives up (default 3 → reset 3
  times, then failed) — source: P12 "stops resetting a job after a configured number of attempts".
- Lock-then-decide: `lock_stuck_claimed_jobs` selects and locks, a pure function decides, and the job's give-up write goes
  through the existing `mark_job_failed` — source: task brief "reuse, don't duplicate";
  `dial_attempt_repository.py::mark_job_failed`.
- The call is failed with a new `fail_undialed_call` (same UPDATE as `mark_job_failed`'s call part, plus `RETURNING`) so
  the reconciler knows whether it changed the call: `call.failed` is saved only then. Emitting it unconditionally (as
  `DialFailureRecorder.record` does) would let the lifecycle finalize a live call as failed or finalize an
  already-failed call a second time (`call_lifecycle/outcome.py::should_finalize` returns True for live statuses and, for
  `call.failed`, for `failed`) — source: spec review; Q4.
- `DialFailureRecorder.record` (`job_events.py`) is not called: it derives `will_retry` from `attempt < max_call_attempts`,
  has no `resets`, emits `call.failed` unconditionally, and `job_events.py` is outside T16's files — Q2.
- `dial_idempotency_key` is passed as `None`: a `claimed` job has no open dial attempt (attempt and `dialing` are committed
  together, `dispatcher.py::CallDispatcher.check_and_prepare`).
- Event ids are strings: `call_job_id = str(job["id"])`, `call_id = str(job["call_id"]) if job["call_id"] else None`,
  `correlation_id = call_id or str(job["id"])` (asyncpg returns `UUID`; `DomainEvent.correlation_id` is `str`) — source:
  `reconciliation.py::reconcile_one_dial` and `shared/events/domain_event.py`.
- `resets` is added to recovery-emitted `call_job.failed` events only; dial-failure events keep their shape (consumers
  treat `resets` as optional) — source: contracts.md event row "adds `resets: int`".
- Metrics: the give-up counts `call_jobs_failed_total{will_retry="false"}` (a job failed for good, as the dial give-up
  does); the reset path keeps today's counting (only `REPAIRS{reset}`) — keeps the dashboards' "jobs failed for good" meaning.
- No task-queue change: `will_retry is not True` already yields no task; the requeue safety net only re-emits `pending`
  jobs (`docs/CONTRACTS.md` "Scheduler jobs" `requeue_overdue_jobs`).
- Whole run stays one transaction (as today): an error rolls everything back — source: golden rule 1.
- The facade method `reset_stuck_claimed_jobs` and its SQL are replaced (only caller `recover_stuck_jobs`) — Q1.
- `docs/CONTRACTS.md` gets an appended T16 section; the old `call_job.failed` and `recover_stuck_jobs` lines are not
  edited in place (append-only this wave; T17 cleans up) — source: workflow.md "Append-only in every wave".

## Contracts
Migration `db/migrations/022_call_job_recovery_resets.sql` (new; writer/reader `services/call_dispatcher/call_job_repository.py`):
```sql
-- 022: stuck call-job recovery cap (001-architecture-revamp T16)
--   recovery_resets: how many times recover_stuck_jobs moved this job from 'claimed' back to 'pending'.
--   At MAX_STUCK_JOB_RESETS the next recovery fails the job (call_job.failed will_retry=false).
ALTER TABLE call_jobs ADD COLUMN IF NOT EXISTS recovery_resets INT NOT NULL DEFAULT 0;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'call_jobs_recovery_resets_not_negative') THEN
        ALTER TABLE call_jobs ADD CONSTRAINT call_jobs_recovery_resets_not_negative CHECK (recovery_resets >= 0);
    END IF;
END $$;
```
SQL (`services/call_dispatcher/call_job_repository.py`; facade methods of the same names in `repository.py`):
```python
async def lock_stuck_claimed_jobs(connection, stuck_minutes: int, limit: int) -> list[dict]
    # Candidate scan across tenants (like today's reset_stuck_claimed_jobs); every write below filters by tenant.
    # SELECT id, tenant_id, call_id, attempts, recovery_resets FROM call_jobs
    # WHERE status = 'claimed' AND claimed_at < now() - make_interval(mins => $1)
    # ORDER BY claimed_at LIMIT $2 FOR UPDATE SKIP LOCKED
async def reset_claimed_job(tenant_id, connection, job_id) -> dict | None
    # UPDATE call_jobs SET status = 'pending', scheduled_at = now(), recovery_resets = recovery_resets + 1,
    #   last_error = 'reset by recovery: stuck in claimed', updated_at = now()
    # WHERE id = $1 AND tenant_id = $2 AND status = 'claimed'
    # RETURNING id, tenant_id, attempts, scheduled_at, recovery_resets
async def fail_undialed_call(tenant_id, connection, call_id) -> bool
    # UPDATE calls SET status = 'failed', ended_reason = 'error', updated_at = now()
    # WHERE id = $1 AND tenant_id = $2 AND status IN ('queued', 'ringing') RETURNING id   -> True when a row came back
# reset_stuck_claimed_jobs is removed (module + facade).
# Facade (repository.py):
#   async def lock_stuck_claimed_jobs(self, connection, stuck_minutes, limit) -> list[dict]
#   async def reset_claimed_job(self, connection, tenant_id, job_id) -> dict | None
#   async def fail_undialed_call(self, connection, tenant_id, call_id) -> bool
#   mark_job_failed(connection, tenant_id, job_id, call_id, dial_idempotency_key, error)  -- existing, reused (call_id None)
```
Reconciler (`services/call_dispatcher/reconciliation.py`):
```python
STUCK_JOB_RESET_ERROR = "stuck in claimed (dispatcher stopped before dialing)"   # today's literal, now a constant
ACTION_RESET_STUCK_JOB, ACTION_GIVE_UP_STUCK_JOB = "reset", "give_up"

def decide_stuck_job_action(recovery_resets: int, max_resets: int) -> str
    # "give_up" when recovery_resets >= max_resets (max_resets <= 0 -> always give_up), else "reset"
def stuck_job_give_up_error(recovery_resets: int) -> str
    # f"gave up: stuck in claimed after {recovery_resets} recovery resets"

async def recover_stuck_jobs(self) -> int
    # async with self.database.transaction() as connection:
    #   jobs = await self.repository.lock_stuck_claimed_jobs(connection, settings.stuck_job_minutes, ROWS_PER_RUN)
    #   per job: reset   -> reset_claimed_job; None -> skip; else call_job.failed (will_retry true, resets) + REPAIRS reset
    #            give_up -> self._give_up_stuck_job(connection, job)
    # metrics are incremented after the transaction commits; return reset_count + gave_up_count
async def _give_up_stuck_job(self, connection, job: dict) -> None
    # mark_job_failed(connection, tenant, job id, None, None, error); call_job.failed (will_retry false, resets);
    # if job call_id and fail_undialed_call(...) -> call.failed
```
Events (producer call-dispatcher `recover_stuck_jobs`; consumers task-queue, call-lifecycle):
```python
# reset (call_id None, correlation_id = str(job id)):
{"call_job_id": str, "error": STUCK_JOB_RESET_ERROR, "attempt": int, "will_retry": True,
 "next_attempt_at": "<scheduled_at ISO UTC>", "resets": int}           # resets = recovery_resets after the increment
# give-up (call_id = str(job call_id) or None, correlation_id = call_id or str(job id)):
{"call_job_id": str, "error": "gave up: stuck in claimed after <n> recovery resets", "attempt": int,
 "will_retry": False, "next_attempt_at": None, "resets": n}
# give-up, only when fail_undialed_call returned True, CALL_FAILED (same call_id / correlation_id):
{"reason": "gave up: stuck in claimed after <n> recovery resets", "call_job_id": str, "provider_call_id": None}
```
Settings (`shared/config.py`, appended block) and `.env.example` (`# Stuck-job reset cap (T16)` + `MAX_STUCK_JOB_RESETS=3`):
```python
# --- stuck call-job recovery cap (001-architecture-revamp T16) ---
# recover_stuck_jobs resets a job stuck in 'claimed' at most this many times, then fails it
max_stuck_job_resets: int = 3
```
`docs/CONTRACTS.md` appended section "Stuck-job reset cap (001-architecture-revamp T16)" (no in-place edits): migration
row 022 appended as the last "Migrations" row; recovery `call_job.failed` adds `resets` and, at the cap, `will_retry: false`
plus `call.failed` (producer `recover_stuck_jobs`, consumer call-lifecycle) when an undialed call was failed; the
`recover_stuck_jobs` behaviour "back to pending at most `MAX_STUCK_JOB_RESETS` times, then failed"; setting
`MAX_STUCK_JOB_RESETS`.

## Changes
1. `docs/CONTRACTS.md` — append row `| 022_call_job_recovery_resets.sql | dispatcher (001 T16) | call_jobs.recovery_resets INT NOT NULL DEFAULT 0 (+ CHECK >= 0) |` as the last "Migrations" row, and the T16 section above.
2. `db/migrations/022_call_job_recovery_resets.sql` (new) — as in Contracts, modelled on `db/migrations/013_redials.sql`.
3. `shared/config.py` — append the T16 settings block.
4. `.env.example` — append `# Stuck-job reset cap (T16)` + `MAX_STUCK_JOB_RESETS=3`.
5. `services/call_dispatcher/call_job_repository.py` — `lock_stuck_claimed_jobs`, `reset_claimed_job`, `fail_undialed_call`; remove `reset_stuck_claimed_jobs`; module docstring.
6. `services/call_dispatcher/repository.py` — facade methods for the three; remove `reset_stuck_claimed_jobs`.
7. `services/call_dispatcher/reconciliation.py` — constants, `decide_stuck_job_action`, `stuck_job_give_up_error`, `recover_stuck_jobs` per Contracts, `_give_up_stuck_job` (imports `CALL_JOBS_FAILED` from `metrics.py`); module docstring item 2. `reconcile_calls` (T05 / T10) untouched.
8. `tests/test_call_job_repository.py` (new) — TP03-TP06. TP06 no Docker; TP03-TP05 Postgres (skip when unreachable; one pooled connection, outer transaction rolled back; a throwaway acme customer; `limit=100000`; asserts only on its own job ids).
9. `tests/test_dispatch_repository.py` (existing test of `repository.py`) — TP07, no Docker, `RecordingConnection` style of its lines 12-31.
10. `tests/test_dispatch_reconciliation.py` (extend; owner of `reconciliation.py` in wave 3, see Q5) — TP01-TP02 pure; TP08-TP13 no Docker (`FakeRepository` keeping job / call state in dicts keyed by `uuid.UUID`, rows carry `uuid.UUID` ids like asyncpg; `FakeDatabase` whose transaction buffers outbox inserts, commits on clean exit, discards on error); TP14-TP16 Postgres (`SavepointDatabase` over one rolled-back connection — `transaction()` = savepoint, `fetch*` / `execute` delegate — real `DispatchRepository`, `DispatchEvents`; `DispatchReconciler(Settings(_env_file=None, stuck_job_minutes=5, max_stuck_job_resets=3), db, repository, voice_provider=None, events, failure_recorder=None)`; `ROWS_PER_RUN` monkeypatched to 100000; assertions on its own rows only). Counter deltas are read with `prometheus_client.REGISTRY.get_sample_value(...)` before and after.

## Edge cases
- **E1** Job stuck for the first time (resets 0, max 3) → reset, `resets: 1`, `will_retry: true` (R3).
- **E2** Job at the cap (resets 3, max 3) → failed, `will_retry: false`, `resets: 3`, no reset (R4).
- **E3** Give-up of a job with an undialed `queued` call → call `failed` (`error`) + `call.failed` (R5).
- **E4** Give-up of a job whose call is `in_progress`, or already `failed` / `finalized` (earlier attempt) → call
  untouched, no `call.failed` (R5).
- **E5** Give-up of a job without `call_id` → only `call_job.failed` (R5).
- **E6** `max_stuck_job_resets = 0` → first stuck detection gives up (R10).
- **E7** Wrong tenant passed to `reset_claimed_job` / `fail_undialed_call` → nothing changed (R8).
- **E8** Event save fails mid-run → whole run rolled back (R11).
- **E9** Overlapping runs → each job handled once (R12).
- **E10** Give-up event reaches the task queue → no dial task (R9).
- **E11** Job claimed 3 min ago (younger than `stuck_job_minutes`) → not locked (R2).
- **E12** Stuck jobs of two tenants in one run → each event carries its own tenant and job id (R2).
- **E13** The claiming dispatcher is only slow, not dead → see Q7 (not handled by T16).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R2, R10, E6) `decide_stuck_job_action`: (0, 3) reset; (2, 3) reset; (3, 3) give_up; (5, 3) give_up; (0, 0) give_up; (0, -1) give_up · `tests/test_dispatch_reconciliation.py`
- **TP02** (R4, R10) `stuck_job_give_up_error(3) == "gave up: stuck in claimed after 3 recovery resets"`; `Settings(_env_file=None).max_stuck_job_resets == 3` with `MAX_STUCK_JOB_RESETS` removed from the environment, and `4` with `MAX_STUCK_JOB_RESETS=4` · `tests/test_dispatch_reconciliation.py`
- **TP03** (R1) After migrations: `call_jobs.recovery_resets` exists, `NOT NULL`, 0 for a newly inserted job; updating it to `-1` inside a savepoint raises `asyncpg.CheckViolationError` · `tests/test_call_job_repository.py`
- **TP04** (R2, E11) Acme jobs: A `claimed` 6 min ago (resets 2), B `claimed` 3 min ago, C `pending` → `lock_stuck_claimed_jobs(conn, 5, 100000)` includes A with `tenant_id`, `call_id`, `attempts`, `recovery_resets` 2, and excludes B and C · `tests/test_call_job_repository.py`
- **TP05** (R3, R5, R8, E7) `reset_claimed_job(acme, conn, A)` → row `pending`, `recovery_resets` 3, `scheduled_at` within 5 s of `now()`, `last_error` `reset by recovery: stuck in claimed`; returned dict has `recovery_resets` 3; again → `None`; `reset_claimed_job(globex, conn, <claimed acme job>)` → `None`, row unchanged; `fail_undialed_call(acme, conn, <queued call>)` → True, call `failed` / `error`; on an `in_progress` call → False, unchanged; with globex → False · `tests/test_call_job_repository.py`
- **TP06** (R12, E9) No Docker, recording connection: the SQL sent by `lock_stuck_claimed_jobs` contains `status = 'claimed'`, `ORDER BY claimed_at` and `FOR UPDATE SKIP LOCKED`; the SQL sent by `reset_claimed_job` contains `tenant_id = $2` and `status = 'claimed'`; the SQL of `fail_undialed_call` contains `tenant_id = $2` and `status IN ('queued', 'ringing')` · `tests/test_call_job_repository.py`
- **TP07** (R3, R5, R8) No Docker, `RecordingConnection`: facade `reset_claimed_job(conn, "tenant", "job")` and `fail_undialed_call(conn, "tenant", "call")` send arguments `("job", "tenant")` / `("call", "tenant")` in that order; `lock_stuck_claimed_jobs(conn, 5, 100)` sends `(5, 100)` and returns plain dicts · `tests/test_dispatch_repository.py`
- **TP08** (R3, R7, E1) No Docker: fake job resets 0, max 3 → fake job `pending`, count 1; one committed `call_job.failed` `{call_job_id: str, error: "stuck in claimed (dispatcher stopped before dialing)", attempt, will_retry: true, next_attempt_at: <scheduled_at ISO>, resets: 1}` with `call_id` None and `correlation_id` = `str(job id)`; return 1; `call_dispatcher_repairs_total{recover_stuck_jobs, reset}` +1 · `tests/test_dispatch_reconciliation.py`
- **TP09** (R4, R5, R6, R7, E2, E3) No Docker: fake job resets 3, max 3, `call_id` K (`uuid.UUID`, fake call `queued`) → job `failed` with `last_error` `gave up: stuck in claimed after 3 recovery resets`, count still 3, call K `failed` / `error`; committed outbox: one `call_job.failed {will_retry: false, next_attempt_at: None, resets: 3, attempt, error}` and one `call.failed {reason: "gave up: stuck in claimed after 3 recovery resets", call_job_id, provider_call_id: None}`, both `call_id` and `correlation_id` = `str(K)`; return 1; `call_jobs_failed_total{will_retry="false"}` +1, `repairs_total{recover_stuck_jobs, gave_up}` +1 · `tests/test_dispatch_reconciliation.py`
- **TP10** (R5, E5) No Docker: give-up of a job without `call_id` → one `call_job.failed` (`will_retry: false`), no `call.failed` · `tests/test_dispatch_reconciliation.py`
- **TP11** (R5, E4) No Docker: give-up of a job whose fake call is `in_progress`, and of one whose call is already `failed` → calls unchanged, `call_job.failed` saved for each, no `call.failed` · `tests/test_dispatch_reconciliation.py`
- **TP12** (R8) No Docker: fake `reset_claimed_job` answers `None` for the job (settled meanwhile) → no event, `repairs_total{reset}` unchanged, return 0 · `tests/test_dispatch_reconciliation.py`
- **TP13** (R7) No Docker: three locked jobs (resets 0, 1, 3; max 3) → two resets (`resets` 1 and 2) and one give-up, return 3, all events committed by the one transaction · `tests/test_dispatch_reconciliation.py`
- **TP14** (R11, E8) Postgres: acme jobs J1 (resets 0) and J2 (resets 3) stuck; `reconciliation.save_event_to_outbox` monkeypatched to raise `RuntimeError("outbox down")` on its 2nd call → `recover_stuck_jobs` raises that `RuntimeError`; afterwards J1 and J2 are still `claimed` with resets 0 and 3, no outbox row for either job, J2's call still `queued` · `tests/test_dispatch_reconciliation.py`
- **TP15** (R2, R3, R4, R5, E12) Postgres end-to-end: acme job J1 `claimed` 6 min ago with resets 1; acme job J2 `claimed` 6 min ago with resets 3 and a `queued` call; globex job G `claimed` 6 min ago with resets 0 → `recover_stuck_jobs()` → J1 `pending`, resets 2; J2 `failed`, resets 3, its call `failed` / `error`; G `pending`, resets 1; outbox: J1 `call_job.failed will_retry true resets 2` (tenant acme), J2 `call_job.failed will_retry false resets 3` + `call.failed` for its call (tenant acme), G `call_job.failed will_retry true resets 1` with tenant globex and G's id · `tests/test_dispatch_reconciliation.py`
- **TP16** (R9, E10) Contract guard: run a Postgres give-up as in TP15 for J2, rebuild the `DomainEvent` from J2's stored `call_job.failed` outbox envelope and pass it to `services.task_queue.commands.build_dial_task` → `None`; the same for J1's reset event → a `QueuedTask` for J1 · `tests/test_dispatch_reconciliation.py`

- **TP17** (R11) Postgres: raise saving `call.failed` after the undialed call changes; assert every job, call and outbox row rolls back and all three recovery metric deltas remain zero · `tests/test_dispatch_reconciliation.py`
- **TP18** (R5) Give-up with ringing call fails it and emits call.failed; finalized call remains unchanged and gets only call_job.failed · `tests/test_dispatch_reconciliation.py`
- **TP19** (R2, R7, R12) Recover twice without reclaiming: second run returns zero, changes no job or event, and increments no metric · `tests/test_dispatch_reconciliation.py`
- **TP20** (R4, R10) Service with cap0 and cap-1 fails a resets-zero job on its first detection, preserves zero and emits will_retry=false · `tests/test_dispatch_reconciliation.py`

## Out of scope
- Task-queue change (none needed).
- A dispatcher that is slow rather than dead when recovery resets or fails its job — Q7.
- Resetting `recovery_resets` after a successful dial — Q3.
- Moving the give-up into `DialFailureRecorder.record` — Q2.
- Stale wording outside T16's files: `services/scheduler/jobs/registry.py` `recover_stuck_jobs` description ("back to
  pending + re-schedule"), the label comment in `services/call_dispatcher/metrics.py` (`REPAIRS`, no `gave_up`), and the
  superseded `docs/CONTRACTS.md` lines — T17.
- `reconcile_calls` / provider poll (T05, T10), `routes.py` (response shape unchanged).
- `ARCHITECTURE_REVIEW.md` F18 row, README §7 — T17.

## Open questions
- **Q1** contracts.md row 022 names only the column; this spec replaces the internal `reset_stuck_claimed_jobs` by
  `lock_stuck_claimed_jobs` + `reset_claimed_job` + `fail_undialed_call` and reuses `mark_job_failed`, and adds a CHECK —
  default: as written (only caller is `recover_stuck_jobs`; both files are T16's); contracts.md row 022 gains "+ CHECK
  >= 0" when the owner next edits it — blocks: nothing.
- **Q2** "Reuse the existing give-up path": `DialFailureRecorder.record` cannot be forced to `will_retry: false`, has no
  `resets` and emits `call.failed` unconditionally; `job_events.py` is not owned by T16 — default: reuse its job SQL
  (`mark_job_failed`) and event shapes from `_give_up_stuck_job`; the feature lead may later unify them — blocks: nothing.
- **Q3** Should a successful dial clear `recovery_resets`? — default: no, the counter covers the job's whole life — blocks:
  nothing.
- **Q4** The dial give-up path (`DialFailureRecorder.record`) still emits `call.failed` even when the call is no longer
  undialed, which can finalize a live call or finalize a failed call twice — default: not changed by T16 (not owned);
  T17 records it as a known hazard — blocks: nothing.
- **Q5** T16 adds rows to `tests/test_dispatch_reconciliation.py` (created by T05, extended by T10) and to
  `tests/test_dispatch_repository.py` — default: yes, the wave-3 owner of `reconciliation.py` / `repository.py` owns
  their test files — blocks: nothing.
- **Q6** contracts.md adds `resets` to `call_job.failed` without naming producers — default: only recovery events carry it;
  consumers treat it as optional — blocks: nothing.
- **Q7** `CallDispatcher.check_and_prepare` never re-checks the job status after claiming and `start_dialing` sets
  `dialing` without a status guard, so a dispatcher that is slow (not crashed) can dial a job that recovery already reset
  or failed; it also locks `calls` before `call_jobs` while the give-up locks the other way (possible deadlock → run
  rolled back, R11) — default: out of scope for T16 (`dispatcher.py`, `dial_attempt_repository.py` not owned); exists
  today for resets; T17 records it in `ARCHITECTURE_REVIEW.md` — blocks: nothing.
- **Q8** Running `shared.database.migrate` from the worktree records 022 as applied in the shared local Postgres; if 022
  changes during review it is not re-applied — default: edit 022 only before the first migrate, or drop the column and the
  `schema_migrations` row by hand — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-16
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m shared.database.migrate   # applies 022 to the local Postgres (see Q8)
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_call_job_repository.py tests/test_dispatch_reconciliation.py tests/test_dispatch_repository.py tests/test_task_queue.py tests/test_dispatch_flow.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
BASE=$(git -C /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-16 merge-base HEAD "$(grep '^- BASE:' /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/docs/features/001-architecture-revamp/decisions.md | tail -1 | sed 's/^- BASE: \([^ ]*\).*/\1/')")
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-16 "$BASE"
# After merge, from the main checkout only (dispatcher runtime changed):
docker compose up -d --build migrate call-dispatcher && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
