# Notes — Spec 04 consumer prepare step and masked dead letters (T04)

Facts from `feat/workflow-alignment` @ e71dc9b.

## BaseEventConsumer today (`shared/events/base_consumer.py`)
- Abstract `handle_event(event, connection)` :91-93 — the only hook.
- `_process_message` :200-236: `event is None` → `_dead_letter(None, raw_data, "could not parse event JSON")` + ack :208-211; not interested → ack :213-215; `_handle_once` :218; any exception → `_remember_error` :220, metric `retry` :230, NO ack (stays pending) :231; success → metric outcome, ack after commit :233-236.
- `_handle_once` :244-284: consumer span (continues producer trace) :245-253; `started` :255; ONE transaction :257: `INSERT INTO processed_events ... ON CONFLICT DO NOTHING RETURNING event_id` :258-268; `None` → span `event.duplicate` + return `"duplicate"` :269-271; `handle_event` :273; exception → span error + re-raise :274-277; processing + end-to-end histograms :279-283; return `"success"` :284.
- Retries: `reclaim_pending_messages` :132-146 → `decide_pending_action` (`retry_policy.py`) → `_retry_pending_message` :158-171 (re-runs `_process_message`) or `_dead_letter_pending_message` :173-195 (`_dead_letter(event, raw_data, "failed after N deliveries: <last error>")`; on DB failure leaves pending :182-192; else metric `dead_letter`, ack).
- `_dead_letter` :286-304: INSERT `dead_letter_events (consumer_name, event_id, event_type, envelope, error_message, tenant_id)` with `envelope = event.model_dump(mode="json") if event else {"raw": raw_data}` :299 (RAW); `finally: event_bus.publish_dead_letter(consumer_name, raw_data, error_message)` :303-304 (raw text to the DLQ stream).
- `processed_events` PK `(consumer_name, event_id)` (`db/migrations/001_initial_schema.sql:184-189`); `dead_letter_events` :195-204 (`envelope JSONB NOT NULL`, `event_id UUID`).
- 9 subclasses, none defines `prepare` / `handle_prepared` (grep): audit_writer, billing, call_lifecycle, event_telemetry, notification_service, post_call_processor, task_queue, usage_metering, workflow_engine `consumer.py`.

## Outbox relay dead letters
- `services/outbox_relay/relay.py:122-154` `record_failed_attempt`: on the last attempt `repository.quarantine` + `repository.insert_dead_letter(connection, "outbox-relay", event_id, row["event_type"], row["envelope"], message, row["tenant_id"])` in the relay transaction :139-148.
- `services/outbox_relay/repository.py:68-95` `insert_dead_letter` copies `envelope` raw :92. JSON/JSONB codec decodes to Python objects (`shared/database/connection.py:24-28`, `json.dumps(value, default=str)` / `json.loads`), so `row["envelope"]` is normally a dict; a poison row may hold any JSON.

## Replay (CONTRACTS.md:250-252)
- `services/api_service/admin/service.py:32-80` `replay_dead_letter`: `DomainEvent.from_dict(dead_letter["envelope"])` :46-49 (422 when invalid); consumer `outbox-relay` → `reset_quarantined_outbox_event(event_id column)` + mark replayed, NO publish :52-58 (the raw `outbox_events.envelope` is what gets re-published by the relay); any other consumer → `event_bus.publish(event)` of the PARSED STORED envelope :60-62.
- `DomainEvent.event_id` is reused on republish → consumers that already handled it skip via `processed_events`.
- `services/api_service/admin/*` is NOT in T04 ownership (workflow.md W1).
- Existing replay tests: `tests/test_admin_dead_letter_replay.py:11-66` (fakes, no DB).

## Redaction (`shared/security/redaction.py`)
- `redact_secrets` :47-55 (secret-looking keys → `***`); `mask_pii` :82-97 already calls `redact_secrets` first :84, then masks PII-key names :88-89 and text (cards, e-mails, phones) :95-96. So `mask_pii(redact_secrets(x)) == mask_pii(x)`.
- `CARD_PATTERN` :24 `\b(?:\d[ -]?){12,15}(\d{4})\b` matches digit runs separated by `-`: verified locally that `mask_pii` turns
  `"00000000-0000-0000-0000-000000000001"` (demo tenant id) into `"****-****-****-0000-****-****-****-0001"`,
  `"12345678-1234-1234-1234-123456789012"` into `"****-****-****-1234-****-****-****-9012"` and even
  `"7a1b2c3d-1111-2222-3333-444455556666"` into `"7a1b2c3d-1111-2222-****-****-****-6666"`. `occurred_at` ISO text and the
  W3C `traceparent` stay unchanged. => masking the WHOLE envelope corrupts `event_id` / `tenant_id` / `call_id` and payload ids.
- Audit writer masks the payload only (`services/audit_writer/repository.py:31` `mask_pii(event.payload)`), ids go in columns.

## Tests / fakes
- `tests/integration/test_redis_consumer_retries.py:40-56` FakeConnection (`fetchval` = first time) + FakeDatabase (`transaction`, `execute` records dead-letter args) — it has NO `fetchval` on the database itself.
- `tests/test_usage_metering_no_double_count.py:24-48` fake connection pattern; `tests/test_redis_stream_event_bus.py:133-155` DLQ stream bounded at 10 000 entries.
- Audit writer as the regression consumer: `services/audit_writer/consumer.py:41-53` (`handle_event` → `repository.insert_audit_entry` fetchval; raises `MissingEventTenantError` without tenant).

## Contracts (contracts.md "Shared consumer interface (T04)")
- `prepare(event) -> Any` default `None`; no transaction, no row lock, before the claim; only when `processed_events` has no row; idempotent; may do network I/O; raising → normal retry → dead-letter path.
- `handle_prepared(event, connection, prepared)` default `await self.handle_event(event, connection)`; `handle_event` unchanged.
- Importers later: notification_service (T09), post_call_processor (T11, T14, T15).
- Dead letters: `envelope = mask_pii(redact_secrets(envelope))` in `_dead_letter` and `insert_dead_letter`; `event_id`, `event_type`, `tenant_id` columns raw.

## Repo checks relevant
- `.claude/scripts/repo-checks.sh`: `except Exception:` allowed only in `shared/worker_runner.py` and `shared/events/base_consumer.py`.
