# Spec 13 — Retention deletes stored objects

Feature: 001-architecture-revamp · Task: T13 · Tier: standard · P: P15 · Depends: —

## Problem
`retention_cleanup` deletes expired `call_artifacts` rows with one SQL `DELETE`
(`services/scheduler/repository.py:250-255`, called from `services/scheduler/jobs/retention_cleanup.py:64-69`). The
transcript and recording objects those rows point to stay in storage forever, with nothing left that references
them. `StorageProvider.delete_object` exists in every provider but nothing calls it
(`shared/storage/base.py:54-56`). When this task is done, each run deletes, per tenant and in a bounded batch, the
stored object of every expired row and then the row. A failed object delete keeps its row for the next run and is
counted, so retention no longer orphans stored data (apart from the accepted re-upload race, E11).

## Requirements
- **R1** (P15) When `retention_cleanup` runs and `call_artifacts` is ready, the job shall, for each tenant, select at most `MAX_ARTIFACTS_PER_TENANT_PER_RUN` (500) of that tenant's rows with `created_at` older than `artifact_retention_days`, oldest first (`created_at`, then `id`).
- **R2** (P15) For each selected row, the job shall first delete the stored object (`StorageProvider.delete_object(storage_key)`), and only after that call returns shall it delete the row with a query bounded by `tenant_id`, `id` and `storage_key`.
- **R3** (P15) If the stored object is already missing, then the job shall treat the delete as successful and delete the row.
- **R4** (P15) If `delete_object` raises any exception or does not return within `OBJECT_DELETE_TIMEOUT_SECONDS` (10.0), then the job shall keep that row and count it in the run details as `call_artifact_objects_failed`. It shall log one WARNING with `tenant_id`, `artifact_id` and `error_type` only (no storage key, no exception message), and continue with the next row.
- **R5** (P15) If a row's `storage_key` does not start with `tenants/<that row's tenant_id>/`, then the job shall not call `delete_object` for it, shall keep the row, and shall count and log it as in R4 with `error_type="key_outside_tenant"`.
- **R6** (P15) While processing tenant A, the job shall never select, delete or touch the objects of tenant B's rows. Every select and delete query shall carry the tenant id in its WHERE clause.
- **R7** (P15) When a run is repeated, or two runs overlap, every row shall still be deleted at most once and an object delete shall be harmless to repeat. A row whose object was deleted but whose row delete did not happen (crash, DB error) shall be finished by the next run (R3). The run shall count only rows it actually deleted in `deleted.call_artifacts` and `scheduler_retention_rows_deleted_total{table="call_artifacts"}`.
- **R8** (P15) Rows that are not expired, and expired rows beyond the batch limit, shall be left untouched by a run. The leftover expired rows shall be processed by later runs.
- **R9** (P15) The job shall use the `StorageProvider` passed to its constructor. When none is passed, it shall create one with `create_storage_provider(context.settings)` on the first run where `call_artifacts` is ready, before deleting anything in that run, and reuse it afterwards. `RetentionCleanupJob()` with no arguments (as `jobs/registry.py:53` builds it) shall not create a provider.
- **R10** (P15) If `create_storage_provider` raises (for example an unknown `STORAGE_PROVIDER`), then the run shall fail with that exception before any table is cleaned, so the runner records it as a failed run.
- **R11** (P15) The run result shall keep its existing keys (`tenants`, `deleted` with the four tables, `call_artifacts_checked`) and add `call_artifact_objects_failed: int` and `call_artifact_cleanup_aborted: bool` (0 / false when the table is not ready).
- **R12** (P15) If `MAX_CONSECUTIVE_OBJECT_FAILURES` (5) object deletes in a row fail or time out (R4; R5 key-guard skips do not count and do not reset the streak), then the job shall stop artifact cleanup for the rest of the run, for every remaining tenant. It shall keep all unprocessed rows, set `call_artifact_cleanup_aborted: true` and log one WARNING. It shall still finish the audit/inbox/processed_events retention of the run. A successful delete resets the streak.

## Decisions
- Object first, then row — a row deleted first would leave an object with no reference, which this task exists to prevent. The other order is safe to repeat: `delete_object` on a missing key succeeds in every provider (`shared/storage/local_provider.py:66-68` `missing_ok=True`; `gcs_provider.py:97-100` swallows NotFound; `minio_provider.py:92-95` has no not-found handling and relies on S3 `DeleteObject` answering 204 for a missing key, which compose's SeaweedFS S3 gateway (`docker-compose.yml:87-92`) must honour, checked in Verification), so the next run finishes a half-done row — source: task brief, `shared/storage/base.py:54-56`.
- No database transaction spans the object delete. Network I/O stays outside transactions (the P6/P9 rule of this feature), and the row delete is a single autocommit statement.
- The row delete is bounded by `tenant_id`, `id` and `storage_key`. `storage_key` never changes after insert (the writer uses `ON CONFLICT DO NOTHING`, `services/post_call_processor/repository.py:165-179`), so the extra condition only guards against deleting a row whose key differs from the object just deleted. The answer `DELETE 0` (another run won) is not counted.
- One bounded batch per tenant per run, oldest first, the same shape as `sweep_stuck_tools.py:28` `MAX_ROWS_PER_RUN = 200`. The size 500 is not sourced: at two artifacts per call (transcript + recording, `011_storage_artifacts.sql:23`) and an hourly run it keeps up with 6,000 expired calls per tenant per day, while the R12 cutoff bounds a run when storage is down (Q6). Rows that fail stay oldest and are retried first (Q2).
- The object delete deadline is 10 s per object (`asyncio.timeout`), and R12 stops the run after 5 consecutive failures. The runner runs jobs one at a time while holding the job's lock (`services/scheduler/runner.py:115-122,131-152`), so without a cutoff a storage outage would block every other scheduler job for hours (500 rows × tenants × deadline), and timed-out delete threads would fill the default thread pool. Worst case with the cutoff: about 50 s per run. The MinIO and GCS clients run in a thread (`minio_provider.py:95`); the deadline stops the job from waiting, but the thread may still finish the delete later. That is harmless, because the row is kept and the next run repeats an idempotent delete — source: `.claude/rules/python-services.md` "Network calls always pass a timeout".
- The broad `except Exception as error:` around `delete_object` alone is a job boundary that records the failure and supports retry (`docs/CODEBASE_GUIDE.md:121-123`; precedent `services/scheduler/runner.py:164`). The three providers raise unrelated types (`OSError`, `S3Error`, google `GoogleAPIError`, `InvalidStorageKeyError`), and the job must not import vendor libraries. `asyncio.CancelledError` is not caught. This conflicts with the stricter wording of `.claude/rules/python-services.md` ("only at a process boundary that logs and re-raises or records a metric"): the catch logs and records the failure in the run details, but adds no Prometheus metric (Q1).
- Tenant key-prefix guard before calling the provider. `validate_storage_key` only checks the shape `tenants/<any id>/` (`shared/storage/base.py:68-89`), so without the guard a corrupt row of tenant A could delete tenant B's file. The guard is a pure function `storage_key_belongs_to_tenant(storage_key, tenant_id)` — source: golden rule 3 (`docs/CONTRACTS.md:36`).
- No new Prometheus counter. `services/scheduler/metrics.py` is not in T13's file list (workflow.md W2; no wave owns it), and the task brief allows only listed files. Failures are counted in the run details, which are stored in `scheduled_job_runs.details` and shown by `GET /jobs`, plus one WARNING per failed row. A failed provider creation shows as `scheduler_job_runs_total{outcome="failed"}` (Q1).
- The storage provider is created lazily in the job, not in `registry.py`, which T13 must not edit and which calls `RetentionCleanupJob()` with no arguments (`jobs/registry.py:53`). Creating it before the tenant loop makes a misconfiguration fail the whole run visibly instead of failing silently per row (Q3).
- `delete_old_call_artifacts` (row-only) is removed from `services/scheduler/repository.py`. Its only caller is the job (`retention_cleanup.py:66`), and leaving it would invite the orphaning delete back.
- No new Setting, no `.env.example` change, no compose change: compose already gives the scheduler `STORAGE_PROVIDER=minio` and the MinIO endpoint through the common env (`docker-compose.yml:18-29`).

## Contracts
`services/scheduler/repository.py` (used only by `retention_cleanup.py`):
```python
async def find_expired_call_artifacts(
    database: Database, tenant_id: UUID, retention_days: int, limit: int
) -> list[asyncpg.Record]:          # columns: id, tenant_id, storage_key
    # SELECT id, tenant_id, storage_key FROM call_artifacts
    # WHERE tenant_id = $1 AND created_at < now() - make_interval(days => $2)
    # ORDER BY created_at, id LIMIT $3

async def delete_call_artifact_row(
    database: Database, tenant_id: UUID, artifact_id: UUID, storage_key: str
) -> bool:                          # True only for "DELETE 1"
    # DELETE FROM call_artifacts WHERE tenant_id = $1 AND id = $2 AND storage_key = $3

# removed: delete_old_call_artifacts(database, tenant_id, retention_days)
```

`services/scheduler/jobs/retention_cleanup.py`:
```python
MAX_ARTIFACTS_PER_TENANT_PER_RUN = 500
OBJECT_DELETE_TIMEOUT_SECONDS = 10.0
MAX_CONSECUTIVE_OBJECT_FAILURES = 5
KEY_OUTSIDE_TENANT = "key_outside_tenant"

@dataclass(frozen=True)
class ArtifactCleanupResult:
    rows_deleted: int
    objects_failed: int
    aborted: bool                   # R12 cutoff reached inside this call

def storage_key_belongs_to_tenant(storage_key: str, tenant_id: UUID | str) -> bool
    # storage_key.startswith(f"tenants/{tenant_id}/")

async def cleanup_expired_call_artifacts(
    database: Database, storage: StorageProvider, tenant_id: UUID, retention_days: int,
    limit: int = MAX_ARTIFACTS_PER_TENANT_PER_RUN,
    delete_timeout_seconds: float = OBJECT_DELETE_TIMEOUT_SECONDS,
    max_consecutive_failures: int = MAX_CONSECUTIVE_OBJECT_FAILURES,
) -> ArtifactCleanupResult
    # the failure streak is per call; run() stops calling it for later tenants once a result is aborted

class RetentionCleanupJob(ScheduledJob):
    def __init__(self, storage_provider: StorageProvider | None = None)   # kept in self._storage_provider
    def storage_provider(self, settings: Settings) -> StorageProvider
        # returns self._storage_provider, creating it once with create_storage_provider(settings);
        # the attribute is private so it never shadows this method (as commerce_tool_support.py:28)
    async def run(self, context: JobContext) -> dict
```
Run result (stored in `scheduled_job_runs.details` by `runner.py:162-171`):
```json
{"tenants": 2,
 "deleted": {"audit_log": 0, "inbox_events": 0, "processed_events": 0, "call_artifacts": 3},
 "call_artifacts_checked": true,
 "call_artifact_objects_failed": 1,
 "call_artifact_cleanup_aborted": false}
```
WARNING log per failed row: `"retention could not delete stored artifact"`, `extra={"tenant_id": str, "artifact_id": str, "error_type": "<ExceptionClass>" | "TimeoutError" | "key_outside_tenant"}`. WARNING on the R12 cutoff: `"retention stopped artifact cleanup: storage keeps failing"`, `extra={"tenant_id": str, "consecutive_failures": int}`.

`docs/CONTRACTS.md` "Scheduler jobs" — new line placed after the paragraph that starts ``POST /jobs/close-billing-period` body`` (today `:248`; placed by text because T09 may add a row to the same table this wave; on a merge conflict keep both sides). The table row stays untouched:
`- retention_cleanup and stored objects (001-architecture-revamp T13): per tenant, up to 500 expired call_artifacts rows per run, oldest first; the stored object is deleted first (StorageProvider.delete_object, missing = done, 10 s deadline), then the row (WHERE tenant_id, id, storage_key). A failed delete, or a key outside tenants/<row tenant>/, keeps the row for the next run and is counted in run details call_artifact_objects_failed; 5 failures in a row stop artifact cleanup for that run (call_artifact_cleanup_aborted).`

## Changes
1. `docs/CONTRACTS.md` — insert the line from Contracts after the paragraph that starts ``POST /jobs/close-billing-period` body``. Nothing existing is edited.
2. `services/scheduler/repository.py` — replace `delete_old_call_artifacts` (`:250-255`) with `find_expired_call_artifacts` and `delete_call_artifact_row` (Contracts), in the "2d. retention_cleanup" section, modelled on the neighbouring delete functions (`:197-228`).
3. `services/scheduler/jobs/retention_cleanup.py` — module docstring gains why objects go first. Add the constants, `ArtifactCleanupResult`, `storage_key_belongs_to_tenant`, `cleanup_expired_call_artifacts` (per row: guard → `asyncio.timeout` + `delete_object` inside `except Exception as error:  # noqa: BLE001 - job boundary: keep the row, count, retry next run` → `delete_call_artifact_row`; stop with `aborted=True` after the R12 streak), the optional constructor argument (stored in `self._storage_provider`) and the lazy `storage_provider` method. In `run`, when the table is ready, get the provider before the tenant loop. The per-tenant artifact branch calls `cleanup_expired_call_artifacts`, adds `rows_deleted` to `deleted["call_artifacts"]`, sums `objects_failed`, and once a result is `aborted` skips the artifact branch for the remaining tenants (their audit/inbox/processed_events deletes still run). The result gains `call_artifact_objects_failed` and `call_artifact_cleanup_aborted`. Modelled on `services/scheduler/jobs/sweep_stuck_tools.py` (bounded batch, per-row work) and `services/api_service/tools/commerce_tool_support.py:26-33` (lazy provider).
4. `tests/test_retention_cleanup.py` (new) — module docstring: proves object-then-row retention, failure handling, tenant isolation and bounds; unit rows need no Docker, Postgres rows skip when it is unreachable. Fakes in the file: `FakeArtifactDatabase` answers the two repository calls from an in-memory list (`fetch(query, tenant_id, retention_days, limit)` filters by tenant, age and limit in `(created_at, id)` order; `execute(query, tenant_id, id, storage_key)` removes a matching row and returns `"DELETE 1"` / `"DELETE 0"`). `FakeStorage(StorageProvider)` is a dict of objects with `fail_keys` (raise `OSError(f"denied for {key} SECRET-DETAIL")`, a message that contains the key so log assertions can fail) and `hang_keys` (sleep 60 s), and treats a missing key as success. `FakeRetentionDatabase` (TP19 only) answers `call_artifacts_table_is_ready` with `None` from `fetchval`, one tenant from `fetch`, and `"DELETE 0"` from `execute`. Real files use `LocalStorageProvider(tmp_path)`.

## Edge cases
- **E1** No expired rows → no object or row deleted; `call_artifact_objects_failed == 0` (R1, R11).
- **E2** Object already gone (deleted by hand, or by a run that crashed before the row delete) → row deleted (R3, R7).
- **E3** One object fails (permission denied on one key) → row kept, counted, the next rows still processed (R4). Storage down for every key → 5 failures in a row stop artifact cleanup for the run (R12).
- **E4** Storage hangs → 10 s deadline per object → row kept, counted; 5 in a row stop artifact cleanup, so the run ends in about 50 s and other scheduler jobs are not blocked (R4, R12).
- **E5** Row of tenant A whose key is under `tenants/<B>/` (corrupt data) → B's object untouched, row kept, counted as `key_outside_tenant` (R5, R6).
- **E6** A key that fails `validate_storage_key` (for example containing `..`) → the provider raises `InvalidStorageKeyError` → row kept, counted (R4).
- **E7** More than 500 expired rows for one tenant → 500 oldest this run, the rest in later runs; other tenants are not starved, because the limit is per tenant (R1, R8).
- **E8** Two runs at once (manual trigger during a timer run) → the runner's advisory lock skips one (`runner.py:131-140`). If both still ran, the object delete is repeated harmlessly and the second row delete answers `DELETE 0`, which is not counted (R7).
- **E9** `STORAGE_PROVIDER` misconfigured → the run fails before cleaning anything and the runner records `failed` (R10).
- **E10** `call_artifacts` table not ready → no provider created, `call_artifact_objects_failed == 0` (R9, R11).
- **E11** The post-call writer re-uploads an artifact for an expired call between the object delete and the row delete (T15's late-report re-request) → the row is deleted, and the new object is left without a row. Accepted: artifacts are re-requested only shortly after a call ends, while retention acts after `artifact_retention_days` (default 90) (Q4).
- **E12** A tenant with `artifact_retention_days = 0` → every artifact older than now is expired (existing semantics, unchanged).

## Test plan
TDD order: pure helpers first, then `cleanup_expired_call_artifacts` with fakes, then the repository SQL and `run` against Postgres. Async via `asyncio.run`. All rows live in `tests/test_retention_cleanup.py`.

Postgres rows (TP13-TP18) skip when Postgres is unreachable and commit nothing. Each builds `Database(get_settings().database_url)`, runs `await database.connect()` (a connection error skips the test) and `await database.close()` in a `finally`, and takes one connection with `database.pool.acquire()`. It opens an outer transaction that is rolled back at the end, runs `SET LOCAL lock_timeout = '3s'` (a `LockNotAvailableError` skips with the reason "dev database busy"), and inserts throwaway tenants (unique `slug`, `artifact_retention_days = 30`, `audit_retention_days = 30`), one `calls` row per artifact row (`UNIQUE (call_id, kind)`, `011_storage_artifacts.sql:28`), and `call_artifacts` rows with keys `tenants/<tenant>/calls/<call>/transcript.json`. Every row gets its own explicit age, because `now()` is fixed inside one transaction: expired rows `now() - interval '40 days'`, `'41 days'`, `'42 days'` and so on, fresh rows `now() - interval '1 day'`. The code under test gets `SavepointDatabase(connection)`, a small class in the file: `transaction()` is a nested `connection.transaction()`, and `fetch`/`fetchrow`/`fetchval`/`execute` delegate to the connection.
- **TP01** (R5) `storage_key_belongs_to_tenant`: `tenants/<A>/calls/c/x.json` for A → True; for B → False; `tenants/<A>x/...` (prefix of another id) → False; `tenants/<A>` without a trailing segment → False (parametrized) · `tests/test_retention_cleanup.py`
- **TP02** (R1, R2) `FakeArtifactDatabase` with three expired rows of tenant A and objects present in `LocalStorageProvider(tmp_path)` → `ArtifactCleanupResult(rows_deleted=3, objects_failed=0)`, the three files are gone and the fake holds no rows of A · `tests/test_retention_cleanup.py`
- **TP03** (R3, E2) expired row whose object does not exist in storage → row deleted, `objects_failed == 0` · `tests/test_retention_cleanup.py`
- **TP04** (R4, E3) three expired rows, `FakeStorage.fail_keys` holds the middle key → `rows_deleted == 2`, `objects_failed == 1`, the failed row is still in the fake DB and its object still in `FakeStorage`; a second call with `fail_keys` cleared → that row and object are gone (`rows_deleted == 1`) · `tests/test_retention_cleanup.py`
- **TP05** (R4, E4) `FakeStorage.hang_keys` holds one key, `delete_timeout_seconds=0.05` → the call returns in under 1 s with `objects_failed == 1` and that row kept · `tests/test_retention_cleanup.py`
- **TP06** (R4, E6) row with key `tenants/<A>/calls/../x` on `LocalStorageProvider(tmp_path)` → row kept, `objects_failed == 1`, no exception · `tests/test_retention_cleanup.py`
- **TP07** (R5, R6, E5) tenant A row whose key is `tenants/<B>/calls/c/recording.wav`, with that file present for B in `LocalStorageProvider(tmp_path)` → B's file still exists, A's row kept, `objects_failed == 1` · `tests/test_retention_cleanup.py`
- **TP08** (R4, R5) with `caplog`, the TP04 and TP07 runs leave WARNING records carrying `tenant_id`, `artifact_id` and `error_type` (`OSError`, `key_outside_tenant`), and no record whose message or `__dict__` values contain the storage key or `SECRET-DETAIL` (the `OSError` text) · `tests/test_retention_cleanup.py`
- **TP09** (R6) fake DB with expired rows for tenants A and B; cleanup for A → only A's rows and objects removed; B's rows and files untouched · `tests/test_retention_cleanup.py`
- **TP10** (R8, E7) four expired rows with distinct `created_at`, plus one fresh row, `limit=2` → first call deletes the two oldest; second call deletes the other two; the fresh row and its object survive both · `tests/test_retention_cleanup.py`
- **TP11** (R7) fake DB whose `execute` answers `"DELETE 0"` for one row (another run won) → that row is not counted in `rows_deleted` and no exception is raised · `tests/test_retention_cleanup.py`
- **TP12** (R9) *regression guard:* `build_job_registry(Settings(storage_provider="not-a-provider"))` succeeds. Proof of R9: `RetentionCleanupJob().storage_provider(Settings(storage_provider="local", storage_local_root=str(tmp_path)))` is a `LocalStorageProvider` and the same object on a second call; a job built with an injected `FakeStorage` returns it · `tests/test_retention_cleanup.py`
- **TP13** (R10, E9) Postgres: tenant A (`audit_retention_days = 30`) has one expired artifact row and one `audit_log` row with `occurred_at = now() - interval '40 days'`; `RetentionCleanupJob().run(JobContext(SavepointDatabase, Settings(storage_provider="not-a-provider"), http_client=None))` raises `ValueError`, and both rows still exist · `tests/test_retention_cleanup.py`
- **TP14** (R1, R6) Postgres `find_expired_call_artifacts(db, A, 30, 10)` with A: expired rows aged 41 and 42 days and one fresh row, B: one expired row → exactly A's two expired rows, the 42-day row first, each with `tenant_id == A` · `tests/test_retention_cleanup.py`
- **TP15** (R1, R8) Postgres: A has expired rows aged 40, 41 and 42 days → `find_expired_call_artifacts(..., limit=2)` returns the 42-day then the 41-day row · `tests/test_retention_cleanup.py`
- **TP16** (R2, R6, R7) Postgres `delete_call_artifact_row`: `(A, id, key)` → True and the row is gone; the same call again → False; `(B, A's id, key)` → False and A's row stays; `(A, id, "tenants/<A>/other")` → False and the row stays · `tests/test_retention_cleanup.py`
- **TP17** (R1, R2, R11) Postgres `run` with `RetentionCleanupJob(FakeStorage)`, where A and B each have one expired and one fresh artifact with objects in `FakeStorage` → result `deleted["call_artifacts"] >= 2` (other dev tenants may add to it), `call_artifact_objects_failed == 0`, `call_artifact_cleanup_aborted` False, `call_artifacts_checked` True, keys `tenants` / `deleted` (four tables) present; by id, A's and B's expired rows and their `FakeStorage` objects are gone, and A's and B's fresh rows and objects are kept · `tests/test_retention_cleanup.py`
- **TP18** (R4, R11) Postgres `run` with `FakeStorage.fail_keys` = A's expired key → `call_artifact_objects_failed >= 1`; by id, A's expired row and its object are still present, and B's expired row and object are gone · `tests/test_retention_cleanup.py`

- **TP19** (R9, R11, E10) `FakeRetentionDatabase` (table not ready, one tenant) and `RetentionCleanupJob()` with `Settings(storage_provider="not-a-provider")` → `run` returns without error, `call_artifacts_checked is False`, `call_artifact_objects_failed == 0`, `call_artifact_cleanup_aborted is False` · `tests/test_retention_cleanup.py`
- **TP20** (R12, E3, E4) `FakeArtifactDatabase` with 20 expired rows of A, `FakeStorage.hang_keys` = every key, `delete_timeout_seconds=0.05` → returns in under 1 s with `objects_failed == 5`, `aborted is True`, `rows_deleted == 0`, all 20 rows kept; with `fail_keys` = keys 1, 2 and 4 only (key 3 succeeds) → no abort, `objects_failed == 3`, `rows_deleted == 17` · `tests/test_retention_cleanup.py`


- **TP21** (R11, R12) Fake job with two tenants: five object failures for A abort artifact cleanup for B, but expired audit/inbox/processed rows for both tenants and NULL bookkeeping are removed; exactly one cutoff warning. · `tests/test_retention_cleanup.py`
- **TP22** (R5, R12) Two object failures, foreign keys, then three failures abort after five; foreign keys alone never abort. Guards neither increment nor reset the streak. · `tests/test_retention_cleanup.py`
- **TP23** (R2, R3, R7) DB row delete raises after object deletion: error propagates and row survives; retry deletes the row despite missing object. · `tests/test_retention_cleanup.py`
- **TP24** (R2) Provider observes its row still present and no transaction active; DB row deletion observes the object absent. · `tests/test_retention_cleanup.py`
- **TP25** (R4) CancelledError from storage propagates, preserves all rows and later objects, and records no ordinary failure warning. · `tests/test_retention_cleanup.py`
- **TP26** (R1, R8, R11) Postgres: equal-age rows sort by id; exact-cutoff rows survive; zero retention selects only past rows; empty selection returns zero result. · `tests/test_retention_cleanup.py`
- **TP27** (R7, R11) Job with one DELETE 1 and one DELETE 0 increments the call_artifacts metric by exactly one, matching returned details. · `tests/test_retention_cleanup.py`

## Out of scope
- A Prometheus counter for failed object deletes (`services/scheduler/metrics.py` is not owned) — Q1.
- Registering or rescheduling the job (`jobs/registry.py` is owned by T09 in wave 2; interval stays 1 h).
- Deleting objects that have no row at all (orphans left by today's row-only deletes) — would need a storage listing API that `StorageProvider` does not have (Q5).
- Retention of `notifications`, `call_reports`, `calls` or `tool_invocations` — not in P15.
- Recording the change in `docs/ARCHITECTURE_REVIEW.md` / README §7 — T17.

## Open questions
- **Q1** Should failed object deletes also be a Prometheus counter (`scheduler_retention_object_delete_failures_total{error_type}`) with an alert? This would also satisfy the letter of `.claude/rules/python-services.md` for the broad catch. — default: no new metric in T13, because `services/scheduler/metrics.py` is not in T13's file list (no wave owns it). Run details `call_artifact_objects_failed` / `call_artifact_cleanup_aborted` plus WARNING logs; if the feature lead adds `metrics.py` to T13's files, append the counter there and increment it next to the WARNING — blocks: nothing.
- **Q2** Rows that fail forever (for example a key outside the tenant) stay oldest and use part of every batch; with 500 or more of them a tenant's newer expired rows would never be reached — default: accept, because each one is a data-integrity anomaly that is logged every hour for an operator — blocks: nothing.
- **Q3** A bad `STORAGE_PROVIDER` fails the whole run, so the audit/inbox/processed_events retention of that hour is skipped too — default: yes, fail loudly before any deletion (the runner records a failed run and `scheduler_job_runs_total{outcome="failed"}` counts it) — blocks: R10.
- **Q4** A re-upload by the post-call processor that races with retention (E11) can leave one object without a row — default: accept; artifacts are re-requested only shortly after the call ends, far from the retention age — blocks: nothing.
- **Q5** Objects orphaned by today's row-only deletes (before T13) are never cleaned — default: out of scope; a one-off sweep needs a list-by-prefix method on `StorageProvider` — blocks: nothing.
- **Q6** Batch size 500 and cutoff values (10 s per object, 5 failures in a row) are not sourced from the PRD — default: these constants, kept as module constants with function overrides for tests — blocks: nothing.

## Verification
Run from the worktree root with the main checkout's venv (`.claude/CLAUDE.md` § Verify, § Worktree setup). The worktree never runs `docker compose`. After merge, from the main checkout: `docker compose up -d --build scheduler`, check that `docker compose ps` shows it healthy, then `POST /jobs/retention_cleanup/run` with `X-Internal-Token` and read `call_artifact_objects_failed` in `GET /jobs`. Check the S3 path once: delete the object of an expired artifact by hand in object-storage (SeaweedFS), run the job, and confirm that the row is gone with `call_artifact_objects_failed == 0` (S3 `DeleteObject` on a missing key must answer success). `scripts/demo_call.py` is not affected (no live-path change).
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-13
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_retention_cleanup.py tests/test_scheduler_registry.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-13 <base-sha: the integration branch after wave 1 merged (BASE: in decisions.md)>
```
