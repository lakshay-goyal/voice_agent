# Notes — Spec 09 two-phase notification delivery (T09)

Facts from `feat/workflow-alignment` @ e71dc9b, plus spec 04's Contracts (T04 merged before wave 2).

## Notification consumer today
- `services/notification_service/consumer.py:58-62` `NotificationConsumer(BaseEventConsumer)`, `consumer_name="notification-service"`,
  interested `{notification.requested, alert.raised}`. Constructor :64-76 takes optional `channel_router` (tests pass fakes).
- `handle_event` :78-95: no tenant → warn + return :79-81; alert → `_build_alert_request` :83-84 (DB read of
  `tenants.alert_email` via the transaction connection :100, fallback `settings.support_team_email` :101, None →
  `NOTIFICATION_ALERTS{severity,"skipped"}` :104); else `request_from_notification_payload` :86; None → warn + return :88-93.
- `_send_and_record` :107-148: `create_pending_notification` :110-121 (inside the consumer transaction), None → "already
  handled" :122-124; `deliver_with_retries` INSIDE the transaction :126-134 (span `notification.deliver`, attributes
  channel/template/attempts); retries metric :136-137; `_record_success` / `_record_failure` :139-144; alert metric :146-148.
- `_record_success` :150-176: `mark_notification_sent` + follow-up `notification.sent {notification_id, channel, recipient}` +
  `NOTIFICATIONS_SENT{channel,"sent"}`; recipient masked in logs (`mask_pii_text`) :172.
- `_record_failure` :178-214: error text masked `mask_pii_text(f"{type}: {error}")` :188; `notification.failed {notification_id,
  channel, recipient, error}` :192-202; `NOTIFICATIONS_SENT{channel,"failed"}` :203.
- Module docstring :17-23 accepts "a rare duplicate" on crash after send — P6 removes that.

## Repository / delivery / metrics
- `repository.py:11-13` `get_tenant_alert_email(connection, tenant_id)` = `SELECT alert_email FROM tenants WHERE id = $1`.
- `repository.py:16-53` `create_pending_notification(... ) -> str|None` INSERT `status 'pending'` `ON CONFLICT (source_event_id) DO NOTHING RETURNING id`.
- `repository.py:56-68` `mark_notification_sent` / `:71-84` `mark_notification_failed`: `WHERE tenant_id=$1 AND id=$2` (no status guard).
- `delivery.py:18-20` `MAX_SEND_ATTEMPTS=3`, `FIRST_BACKOFF_SECONDS=0.5`, `SEND_TIMEOUT_SECONDS=20.0`; `deliver_with_retries` :52-75
  never raises, per-attempt `asyncio.wait_for(..., timeout)` :67, back-off 0.5 s, 1 s :73. Worst case today 3×20+1.5 = 61.5 s.
  Docstring :8-9 says the timeout protects "the database transaction".
- `metrics.py:5-21` `NOTIFICATIONS_SENT{channel,status}`, `NOTIFICATION_ALERTS{severity,status}`, `NOTIFICATION_SEND_RETRIES{channel}`.
- `channel_router.py:30-38` `send(channel, recipient, subject, body)`; unsupported channel → `UnsupportedChannelError` (permanent).
- `notification_request.py:29-56` pure builders; `main.py:7-8` `run_worker(lambda ...: NotificationConsumer(...))`, no `http_router`.
- No consumer / repository tests exist; tests touching the service: `tests/test_alert_templates.py`, `test_smtp_sender.py`,
  `test_notification_sender_factory.py`, `test_sms_*`, `test_twilio_sms_sender.py` (`tests/README.md:20`).

## notifications table
- `db/migrations/001_initial_schema.sql:241-258`: id, `source_event_id UUID NOT NULL UNIQUE` (global, not per tenant),
  call_id (no FK), channel, recipient, subject, body, `status TEXT NOT NULL DEFAULT 'pending'` (**no CHECK constraint**),
  attempts, error_message, created_at, sent_at. Comment "status: pending -> sent | failed" :242.
- `002_multi_tenancy.sql:105-119` adds `tenant_id NOT NULL` + `idx_notifications_tenant`; `011_storage_artifacts.sql:42-44`
  adds `template`, `source_event_type`, index `(tenant_id, created_at DESC)`.
- Reader: `services/api_service/admin/repository.py:32-45` `SELECT * FROM notifications WHERE tenant_id=$1 AND ($2 IS NULL OR status=$2)`
  (`GET /notifications?status=`) — new values and column flow through unchanged.
- Migration runner applies each file once (`shared/database/migrate.py`, table `schema_migrations`).
- Status CHECKs exist on other tables (`008_billing.sql:63,119`, `009_transfers.sql:53`).

## Base consumer seam (spec 04 Contracts, treated as existing)
- `prepare(event)` runs with no transaction, only when `processed_events` has no `(consumer_name, event_id)` row; raising →
  retry → dead letter. `handle_prepared(event, connection, prepared)` runs inside the consumer transaction after the claim;
  a lost claim race discards `prepared` ("duplicate"). `handle_event` stays abstract. Spec 04 Q7: every `prepare` override
  must pass a provider timeout.
- Today's `_handle_once` `shared/events/base_consumer.py:244-284`; pre-check uses `self.database.fetchval` (spec 04 Contracts).
- Redelivery to another worker only after `CRASHED_WORKER_IDLE_SECONDS = 60.0` idle (`shared/events/retry_policy.py:32,58-64`).

## Sweep + scheduler references
- Job reference `services/scheduler/jobs/sweep_stuck_tools.py:45-83`: candidates query (cross-tenant scan returning tenant_id,
  `services/scheduler/repository.py:88-102`), then per row a transaction with a re-checking UPDATE
  (`repository.py:105-122`, `WHERE tenant_id AND id AND status='requested'`) + event; `MAX_ROWS_PER_RUN = 200` :28.
- Alert event reference `services/scheduler/jobs/dead_letter_alerts.py:84-101`: `alert.raised {alert_name, severity, message, details}`
  saved with `save_event_to_outbox` in its own transaction.
- Registry `services/scheduler/jobs/registry.py:26-74`: `HttpTriggerJob(name, interval_seconds, url, description)` entries,
  URLs from settings via `_join_url` :22-23. `HttpTriggerJob.run` `http_job.py:40-55` posts with `X-Internal-Token`,
  timeout `HTTP_TIMEOUT_SECONDS = 30.0` :18; status ≥ 400 → `HttpJobFailedError`.
- `tests/test_scheduler_registry.py:15-28` `EXPECTED_INTERVALS` and `:41-55` `expected_urls` compare the WHOLE registry
  (`list(registry) == list(EXPECTED_INTERVALS)`), so a new job breaks them unless the test is updated.
- Worker routes: `shared/worker_runner.py:104` serves `getattr(worker, "http_router", None)` on `http_port` 8080;
  composition reference `services/billing/main.py:14-21` (`consumer.http_router = build_jobs_router(...)`), router reference
  `services/billing/routes.py:23-40` (`APIRouter(prefix="/jobs", dependencies=[Depends(require_internal_token)])`);
  composition test reference `tests/test_billing_worker_composition.py`.
- `shared/security/internal_auth.py:23-36` `require_internal_token` → 401 "Invalid internal token" (reads `get_settings()`).

## Settings / compose
- `shared/config.py:72-76` internal URLs `call_dispatcher_url="http://localhost:8121"`, `billing_url="http://localhost:8122"`;
  no notification URL exists. `shared/config.py:48-55` notification settings.
- `docker-compose.yml:25-26` common-env sets `CALL_DISPATCHER_URL: http://call-dispatcher:8080`, `BILLING_URL: http://billing:8080`;
  `docker-compose.yml:327-333` service `notification` (no host port; worker HTTP on 8080 inside the network).
  docker-compose.yml is NOT in T09's ownership. `.env.example:22` already uses a compose host (`PUBLIC_WEBHOOK_URL=http://api:8010`).

## CONTRACTS.md today
- `docs/CONTRACTS.md:98` `notification.sent` / `notification.failed` payload `{notification_id, channel, recipient, error?}`.
- `:126` notification-service consumes `notification.requested`, `alert.raised`; emits sent/failed.
- `:112` (`alert.raised` row) producers scheduler / dispatcher / api.
- `:234-246` Scheduler jobs table; `:51-69` Migrations table (019 reserved by contracts.md for T09).
- Golden rule 4 `:37` (amended by T04's appended section), rule 5 `:38` (worker `http_router`, internal token).

## Test infrastructure
- Wave-1 specs run Postgres tests on one pooled connection inside an outer transaction rolled back at the end, with a
  `SavepointDatabase` (nested `connection.transaction()` for `transaction()`; `fetch*`/`execute` delegate) — decisions.md
  "Wave-1 Postgres tests commit nothing". Demo tenants acme `...0001`, globex `...0002` exist (`shared/tenancy.py`).
- Prometheus samples read with `REGISTRY.get_sample_value` (spec 04 TP05).
