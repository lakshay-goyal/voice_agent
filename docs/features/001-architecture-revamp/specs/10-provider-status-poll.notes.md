# Notes — Spec 10 provider status poll (T10)

Facts from `feat/workflow-alignment` @ e71dc9b, plus spec 05's Contracts (T05 merged before wave 2; treated as existing).

## Reconcile today (+ T05)
- `services/call_dispatcher/reconciliation.py:169-209` `reconcile_calls()`: ONE transaction :180 around
  `repository.fail_calls_missing_webhooks(connection, waiting_minutes=missed_webhook_minutes, in_progress_minutes=max(60, missed),
  reason="missed_webhook_timeout", limit=ROWS_PER_RUN)` :181-189 and the `call.failed` events :190-208. Docstring :176-177
  "A provider status check per call could be added here".
- Constants :34-37 (`IN_PROGRESS_TIMEOUT_MINUTES = 60`, `MISSED_WEBHOOK_REASON`, `ROWS_PER_RUN = 100`).
- Spec 05 adds in the same transaction `repository.mark_reports_missing(connection, settings.report_grace_minutes, ROWS_PER_RUN)`
  → one `call.report.missing` per row (payload `{reason: "report_timeout", ended_at, started_at, ended_reason, call_job_id}`),
  `REPAIRS{reconcile_calls, report_missing}`, returns failed + marked. Constant `REPORT_TIMEOUT_REASON = "report_timeout"`.
- Spec 05 SQL `call_repository.py`: `fail_calls_missing_webhooks` branch B gains `forwarding`, branch C (`ended`) removed;
  `mark_reports_missing(connection, grace_minutes, limit)` = `UPDATE calls SET report_missing_at = now() WHERE id IN (SELECT ...
  status='ended' AND report_missing_at IS NULL AND updated_at < now()-grace AND NOT EXISTS call_reports LIMIT $2 FOR UPDATE OF calls
  SKIP LOCKED) RETURNING id, tenant_id, call_job_id, started_at, ended_at, ended_reason`.
- Today's SQL `services/call_dispatcher/call_repository.py:37-82`: `UPDATE ... WHERE id IN (SELECT ... LIMIT $4 FOR UPDATE OF calls
  SKIP LOCKED) RETURNING id, tenant_id, call_job_id, provider_call_id`; markers joined tenant-scoped with `provider = 'vapi'` and
  key `'call-event:' || calls.id::text || ':call.ended'` :45-52; guard "provider id or job not pending/claimed/dialing" :66-67;
  NOT EXISTS call_reports :68-71.
- Facade `services/call_dispatcher/repository.py:196-206` (and T05's `mark_reports_missing`). `repository.py` is NOT owned by
  T10 in wave 2 (workflow.md W2), and no W2 task owns it. CLAUDE.md: "New queries are module functions in the owning repository."
- Reference for "I/O outside the transaction, then re-check under lock": `reconcile_one_dial` :76-123 (provider asked :83 before
  `database.transaction()` :85; `lock_job_if_dialing` re-check :86-88). Per-job `except Exception` :72 (old code).
- `REPAIRS` counter `services/call_dispatcher/metrics.py:50-54` labels `job, action` (metrics.py NOT owned by T10).
- Route `services/call_dispatcher/routes.py:71-73` returns `RepairResult(repaired=int)` (not owned; return type stays int).
- Scheduler calls it every 60 s with `HTTP_TIMEOUT_SECONDS = 30.0` (`services/scheduler/jobs/http_job.py:18`, registry.py:44-49).

## Voice providers
- `voice_providers/base.py:37-43` `ProviderCall(provider_call_id, status, metadata)`; `VoiceProvider` ABC :46-57 with
  `start_outbound_call`, `find_call_by_idempotency_key`; no status lookup.
- Simulator `simulator_provider.py:16` `REQUEST_TIMEOUT_SECONDS = 10`; builds `httpx.AsyncClient(timeout=...)` per call :36,:42
  (no transport injection); `raise_for_status` :38,:46.
- Vapi `vapi_provider.py:18` timeout 10; `headers()` Bearer :33-34; `POST {base}/call` :46, `GET {base}/call` list :54.
- Factory `voice_providers/factory.py:13-24` (simulator | vapi).
- Only test double: `tests/test_dispatch_flow.py:160` `FakeVoiceProvider` (duck-typed, not a subclass) — adding an abstract
  method does not break it; it never calls `reconcile_calls`.

## Simulator
- `services/voice_simulator/call_registry.py:16-45` `CallRegistry` (`get(provider_call_id)` :38-39); `describe_call` :48-54
  returns `{id, status, metadata}` for `GET /calls?dial_idempotency_key=`.
- `routes.py:92-96` `GET /calls` (query required); no `GET /calls/{id}`; `GET /recordings/{id}.wav` :117-126 uses `registry.get`.
- `call_session.py:39-40` status values queued, ringing, in-progress, forwarding, ended; `started_at` = creation time :46;
  no `ended_reason` / `ended_at` fields. Status set by `webhook_client.send_status` (`webhook_client.py:95-97`); ended reason is
  only sent in the webhook (`scenarios/base.py:75`). call_session.py / webhook_client.py / scenarios are NOT owned by T10.
- App state `services/voice_simulator/main.py:37` `app.state.call_registry = CallRegistry()`; route test pattern
  `tests/test_simulator_idempotency.py:14-27` (FastAPI + router + registry, `start_call_in_background` monkeypatched).

## call.ended and its marker
- API emits `call.ended` once: `services/api_service/webhooks/call_envelope.py:184-209` `_save_event_once` inserts inbox marker
  `build_call_event_key(call.id, "call.ended")` via `save_to_inbox(connection, key, event_type, message, tenant_id)` and saves the
  event only when the marker is new. Payload `build_call_ended_payload` :83-89 `{provider_call_id, ended_reason, ended_at}`;
  envelope `_call_event` :257-266 (`tenant_id`, `call_id`, `correlation_id = call id`).
- `inbox_events` `db/migrations/001_initial_schema.sql:153-161`: `UNIQUE (provider, provider_event_key)` (global),
  columns provider, provider_event_key, message_type, raw_payload JSONB NOT NULL, received_at; `tenant_id` nullable
  (`002_multi_tenancy.sql:124`). Insert SQL `services/api_service/webhooks/repository.py:160-181` `ON CONFLICT (provider,
  provider_event_key) DO NOTHING RETURNING id`. `VAPI_PROVIDER = "vapi"` (`webhooks/inbox.py:19`).
- Key format `call-event:{call_id}:{event_type}` (`webhooks/normalizer.py:91-100`); `tests/test_reconcile_calls_query.py:62`
  asserts the dispatcher SQL uses the same key.
- Lifecycle `handle_call_ended` `services/call_lifecycle/consumer.py:123-140` → `_can_move_call(ENDED)` (forward only) →
  `mark_call_ended` (`repository.py:79-100`, `COALESCE(ended_at, $3, now())`, `COALESCE(ended_reason, $4)`). It does not
  finalize; T05's `call.report.missing` path finalizes after `report_grace_minutes`.
- `DispatchEvents.new_event(event_type, tenant_id, call_id, correlation_id, payload)` `job_events.py:33-43`
  (`source_service = settings.service_name`, compose `call-dispatcher`).

## Tables / settings
- `calls` `001_initial_schema.sql:81-99` (`provider_call_id TEXT UNIQUE`, status, started_at, ended_at, updated_at).
- `shared/config.py:42-46` voice provider settings; `missed_webhook_minutes = 10` :165. Spec 05 appends `report_grace_minutes`.
- JSONB codec on pool connections `shared/database/connection.py:22-29`.

## CONTRACTS.md today
- `docs/CONTRACTS.md:81` `call.ended` producer "api"; `:146` Voice interface row; `:205-210` Voice simulator API;
  `:240` `reconcile_calls` job row; `:134` markers paragraph.

## Tests (wave 1 outputs)
- Spec 05 created `tests/test_call_repository.py` (Postgres, rolled back, `limit=100000`) and
  `tests/test_dispatch_reconciliation.py` (fake repository + fake database recording outbox inserts, TP13-TP15, Settings default).
  With `provider_status_poll_enabled` default True those fake-repository rows would enter the new path, so they must run with the
  flag False.
