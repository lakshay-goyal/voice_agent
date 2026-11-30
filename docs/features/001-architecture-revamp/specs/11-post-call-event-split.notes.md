# Notes — T11 post-call event split

Facts from `feat/workflow-alignment` @ e71dc9b, plus the Contracts sections of specs 04, 05, 06 (treated as base code).

## Consumer today
- `services/post_call_processor/consumer.py:33-37` `PostCallProcessorConsumer`, `consumer_name = "post-call-processor"`, interested `{CALL_FINALIZED, CALL_TRANSFER_REQUESTED}`.
- `consumer.py:39-59` constructor takes `storage`, `analyzer`, `crm_updater` (tests inject); builds `CallArtifactArchiver(storage, service_name, RecordingDownloader(settings))` and `PostCallProcessor(settings, archiver, analyzer or create_call_analyzer(settings), crm_updater or create_crm_updater(settings))`.
- `consumer.py:61-71` `handle_event`: missing `call_id`/`tenant_id` → warning + return; `if event.event_type == CALL_TRANSFER_REQUESTED` → `send_handoff_heads_up` (an `if` branch, not a table); else `processor.process`.
- `main.py:7-8` `run_worker(lambda database, event_bus, settings: PostCallProcessorConsumer(database, event_bus, settings))` — unchanged by T11.

## Processor today (all inside ONE consumer transaction, call row locked)
- `processor.py:93-104` `lock_finished_call` (FOR UPDATE); unknown call → `ValueError` (retry → dead letter); `post_processed_at` set → skip.
- `processor.py:106-108` reads `call_messages`, `tool_invocations`; `build_finished_call(call_row, event.payload)` (`call_context.py:55-81`, reads payload `outcome`, `ended_reason`).
- `processor.py:114` `store_artifacts` (:170-187): transcript only when messages or transcript; recording via downloader — storage + HTTP download inside the lock.
- `processor.py:116-117` `analyzer.analyze(build_call_facts(...))` (`call_context.py:113-127`).
- `processor.py:119-132` callback (`callbacks.py:52-70` decide, `:111-134` `schedule_call_job`, key `callback:<call_id>`), `save_post_call_conclusions` (`repository.py:118-147`, summary `COALESCE(NULLIF(summary,''), $5)`, sets `post_processed_at`).
- `processor.py:134-136` / `:211-240` `update_crm`: skip no customer/phone (`skipped_no_customer`), no store (`skipped_no_store`, `find_store_id_for_tenant`, `shared/commerce/store_lookup.py:22-36`, takes Database or Connection); `crm_updater.record_call_outcome(str(tenant), store_id, record)`; `CrmUnavailableError` not caught → retry/dead letter of the WHOLE workflow.
- `processor.py:137-139` / `:242-262` notifications (outbox only, `notifications.py:119-138`); `:141-149` / `:264-287` `call.post_processed {intent, resolution_status, summary, crm_updated, notification_requested, callback_call_job_id}`.
- `processor.py:153` metric `POST_CALL_PROCESSED.labels(resolution_status)`.

## Repository / archiver
- `repository.py:14-52` `lock_finished_call` SELECT joins customers, call_reports, call_jobs; COALESCE calls.* with call_reports.* for ended_reason, summary, transcript, recording_url; `FOR UPDATE OF calls`.
- `repository.py:55-84` `list_call_messages`, `list_tool_uses`; `:113-115` `get_tenant_alert_email` (no tenant filter needed: by tenant id).
- `repository.py:150-179` `insert_call_artifact ... ON CONFLICT (call_id, kind) DO NOTHING RETURNING id`; `:182-192` `call_artifact_exists`.
- Every repository function takes `connection`; `Database` (`shared/database/connection.py:67-78`) has the same `fetch/fetchrow/fetchval/execute` shortcuts on the pool, so the same functions run outside a transaction when passed `self.database`.
- `artifacts/archiver.py:85-115` `archive_transcript` (build doc, `put_object`, storage error → metric `storage_error` + log, return), `:117-160` `archive_recording` (skip if no URL / no downloader / row exists; `RecordingDownloadError` → metric + log), `:162-207` `_record_artifact` (insert row, `artifact.stored` only when new). Keys deterministic `tenants/<t>/calls/<id>/{transcript.json,recording.wav}` (:61-68).
- `artifacts/recording_downloader.py:38-40` timeouts 3 s connect / 15 s total.
- `call_artifacts` UNIQUE `(call_id, kind)`, CHECK kind in transcript|recording (`db/migrations/011_storage_artifacts.sql:19-31`).

## Call data sources
- `call_messages` are written only by call-lifecycle from the end-of-call report (`services/call_lifecycle/repository.py:157`); `calls.transcript/summary/recording_url` only by `save_call_report` (`call_lifecycle/repository.py:103-140`) and post-call's summary fill. So a call without a report has no messages, no transcript, no recording URL.
- `call_reports` UNIQUE `(tenant_id, call_id)` — one report per call (`db/migrations/015_post_call_processing.sql:14-27`).

## CRM today vs T06
- `crm/base.py:14-38` `CrmUnavailableError`, `CallOutcomeRecord`, `CrmUpdater.record_call_outcome(tenant_id: str, ...)`; `crm/factory.py:21-31`; `crm/mock_http_updater.py:28,37-39` 5 s, `Idempotency-Key: crm:<call_id>`.
- T06 (`specs/06-crm-provider.md` Contracts): `shared/crm` `CrmProvider.record_call_outcome(tenant_id: UUID, store_id, record) -> bool`, `CallOutcomeRecord` same fields, `CrmUnavailableError`, `create_crm_provider(settings)` (`mock_http|memory|disabled`), `InMemoryCrmProvider.add_contact`, `.unavailable`, `.records_by_store`; unknown (store, phone) → False. T06 Out of scope: "deleting the old package and its CONTRACTS.md row — T11".
- Importers of `post_call_processor.crm`: only `processor.py`, `consumer.py`, `tests/test_post_call_crm.py`, `tests/test_post_call_processor.py`. T06 `tests/test_crm_provider.py` covers the same HTTP mapping cases.

## Base consumer (T04 contract)
- `shared/events/base_consumer.py:244-283` `_handle_once` today: one transaction, `processed_events` claim with `(SELECT id FROM tenants WHERE id = $3)`, `handle_event`.
- T04: `prepare(event)` (no tx, before claim, only if no `processed_events` row; overriding it turns on a pool pre-check for EVERY event the consumer gets), `handle_prepared(event, connection, prepared)`; `prepare` raising → retry → dead letter after `1 + consumer_max_retries` (`shared/config.py:62` = 3). Q7: no base deadline; overrides must pass provider timeouts.

## Events / contracts
- contracts.md events table: `post_call.artifacts_requested {recording_url|null, has_transcript}` (producers: finalized, `call.report.enriched`), `post_call.analysis_requested {outcome, ended_reason, provider_summary|null}`, `post_call.crm_update_requested {customer_id, intent, resolution_status, summary}` (CRM key `crm:<call_id>`), `call.post_processed` `crm_updated` → `crm_update_requested: bool`. Migration 020 `calls.crm_synced_at TIMESTAMPTZ NULL`.
- `call.post_processed` readers: only `services/event_telemetry/consumer.py:107-109` (reads `resolution_status`); nobody reads `crm_updated`.
- `shared/events/event_types.py:34,40` CALL_FINALIZED / CALL_POST_PROCESSED; file is append-only this wave.
- `docs/CONTRACTS.md`: migrations table :51-69; events :71-111 (`call.post_processed` row :96); "Who consumes what" :116-125 (post-call row :125); CRM updater interface row :154; post-call section :269-285 ("ONE transaction with the call row lock" :271-272, A10 row :280).
- `services/call_lifecycle` T05: `call.report.enriched {call_report_id, previous_status, summary_present, recording_present}`; late report copies report values only into EMPTY call columns.

## Tests today
- `tests/test_post_call_processor.py:28-120` FakeConnection matching SQL substrings; 7 scenarios :122-245 (callback + CRM + summary, failed alert, tool-booked callback, already processed, CRM outage raises, redial no alert, last redial alerts).
- `tests/test_post_call_crm.py` tests the `crm/` package (factory, in-memory, disabled, HTTP mapping).
- `tests/test_post_call_handoff.py:95-97` asserts interested event types on the consumer class.
- Postgres test pattern: specs 01/05 — one pooled connection, outer transaction rolled back, `SavepointDatabase` (transaction() = nested savepoint; fetch*/execute delegate). `tenant_integrations` UNIQUE `(provider, external_account_id)` (`002_multi_tenancy.sql:86-93`) → throwaway store ids. `processed_events` insert needs an existing tenant.
- Dev DB needs 020 applied: `python -m shared.database.migrate` (IF NOT EXISTS), as spec 05 Verification does.

## Repo checks relevant
- `.claude/scripts/repo-checks.sh`: no `elif event.event_type ==`, no `except Exception:` (bare form), no f-string SQL, migrations never edited.
- `.claude/rules/python-services.md`: dispatch table, timeouts on network calls, PII never logged.
