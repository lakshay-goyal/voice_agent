# Notes — T13 Retention deletes stored objects (explore findings)

Lines verified on `feat/workflow-alignment` (e71dc9b). T13 has no dependency; its worktree bases on the integration
branch after wave 1 merged (BASE: in decisions.md). Owned files: `services/scheduler/jobs/retention_cleanup.py`, `services/scheduler/repository.py`
(NOT `jobs/registry.py` — T09 owns it in wave 2; NOT `services/scheduler/metrics.py` — owned by nobody).

## Today's job
- `services/scheduler/jobs/retention_cleanup.py:36-89` `RetentionCleanupJob(ScheduledJob)`: `name="retention_cleanup"`, `interval_seconds=3600`, `kind="local_sql"` (:39-42). `run` :44-89: `artifacts_table_ready = call_artifacts_table_is_ready` :47; per tenant (`list_tenant_retention_settings` :50) deletes audit_log :53-55, inbox :56-58, processed_events :59-63 and, if ready, `delete_old_call_artifacts` :64-69 (ROW ONLY — the object stays in storage forever); tenant-less bookkeeping :71-77; `SCHEDULER_RETENTION_ROWS_DELETED.labels(table=...)` :79-80; returns `{"tenants", "deleted": {...4 tables}, "call_artifacts_checked"}` :85-89.
- `:30-33` `parse_deleted_count("DELETE 42") -> 42` (imported by `tests/test_scheduler_registry.py:11`, keep it).
- Registry builds it with NO arguments: `services/scheduler/jobs/registry.py:17,53` `RetentionCleanupJob()` → any storage provider must be optional in `__init__` and created lazily from `context.settings`.

## Repository
- `services/scheduler/repository.py:191-194` `list_tenant_retention_settings` → `id, audit_retention_days, artifact_retention_days` ordered by id.
- `:231-247` `call_artifacts_table_is_ready` (to_regclass + `tenant_id`, `created_at` columns).
- `:250-255` `delete_old_call_artifacts(database, tenant_id, retention_days)` → `DELETE FROM call_artifacts WHERE tenant_id = $1 AND created_at < now() - make_interval(days => $2)`. Only caller: `retention_cleanup.py:66` (grep of services/tests/scripts).
- Style: module-level async functions, tenant first, `$n` params (`:1-9` docstring: find queries may scan, every row carries tenant_id).

## Job framework
- `services/scheduler/jobs/base.py:26-34` `JobContext(database, settings, http_client, event_bus=None)`; `:37-49` `ScheduledJob` (raise → run failed).
- `services/scheduler/runner.py:131-152` per-job `pg_try_advisory_lock` → overlapping runs of the same job are skipped (`already_running`); `:162-171` exception → status failed, `details={"error": "<Type>: <msg>"[:1000]}`, `logger.exception`; `:173` `SCHEDULER_JOB_RUNS{job_name, outcome}`; details stored in `scheduled_job_runs` (`finish_job_run`).
- `:164` precedent `except Exception as error:  # noqa: BLE001` at a job boundary; `docs/CODEBASE_GUIDE.md:121-123` "A broad catch is appropriate at a worker/job boundary that records failure and supports retry"; `.claude/scripts/repo-checks.sh` `no-broad-except` regex matches `except Exception:` only.
- Reference per-row job: `services/scheduler/jobs/sweep_stuck_tools.py:28` `MAX_ROWS_PER_RUN = 200`, bounded find then one unit of work per row (:45-58).
- Metrics: `services/scheduler/metrics.py:67-71` `SCHEDULER_RETENTION_ROWS_DELETED` (`table` label). No failure counter exists; metrics.py not owned by T13.

## Storage
- `shared/storage/base.py:43-60` `StorageProvider.delete_object(key) -> None` "Deleting a missing object is not an error"; `:26-27` `InvalidStorageKeyError(ValueError)`; `:68-89` `validate_storage_key` (must start `tenants/<id>/`, no `..`/empty segments, no backslash/leading slash).
- `shared/storage/local_provider.py:57-59,66-68` `unlink(missing_ok=True)`; `:32-43` path must stay under root.
- `shared/storage/minio_provider.py:92-95` `remove_object` in a thread (S3 delete of a missing key succeeds); `shared/storage/gcs_provider.py:93-100` swallows NotFound.
- `shared/storage/factory.py:20-38` `create_storage_provider(settings)` (`local|minio|gcs`, else `ValueError`); minio/gcs imported lazily.
- Settings `shared/config.py:107-109` `storage_provider="local"`, `storage_local_root="/tmp/voice-agent-storage"`, `storage_bucket`. Compose common env sets `STORAGE_PROVIDER: minio`, `MINIO_ENDPOINT` for every python service incl. scheduler (`docker-compose.yml:18-29`, scheduler `:188-204`) → no compose change needed.

## call_artifacts
- `db/migrations/011_storage_artifacts.sql:19-31` columns `id, tenant_id, call_id, kind ('transcript'|'recording'), storage_key (CHECK LIKE 'tenants/%'), content_type, size_bytes, created_at`; `UNIQUE (call_id, kind)`; index `(tenant_id, created_at)` `:35` (fits the per-tenant expiry query).
- Writer: `services/post_call_processor/repository.py:165-179` `INSERT ... ON CONFLICT (call_id, kind) DO NOTHING` → `storage_key` / `created_at` of a row never change after insert. Key shape `tenants/<t>/calls/<id>/transcript.json|recording.wav` (`docs/CONTRACTS.md` Post-call A7).
- Tenants: `db/migrations/002_multi_tenancy.sql:18-31` `artifact_retention_days INT NOT NULL DEFAULT 90`.

## CONTRACTS.md anchors (append-only)
- "Scheduler jobs" table `docs/CONTRACTS.md:234-246` (`retention_cleanup` row :244) and the paragraph after it :248.
- Golden rule 3 (`:36`) tenant in every query; rule 8 (`:38`) no secrets/raw phone/email in logs.

## Tests to model on
- `tests/test_scheduler_registry.py:16-42` registry/interval contract (retention 3600) — unchanged.
- `tests/test_storage_local.py` (LocalStorageProvider on a tmp folder).
- Postgres rows: rolled-back outer transaction + `SavepointDatabase` (specs/03 Test plan intro, specs/01) — commit nothing to the shared dev DB.
