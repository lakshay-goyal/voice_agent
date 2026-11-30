# Spec 09 — Two-phase notification delivery

Feature: 001-architecture-revamp · Task: T09 · Tier: deep · P: P6 · Depends: T04

## Problem
`NotificationConsumer._send_and_record` (`services/notification_service/consumer.py:107-148`) inserts the `pending` row,
sends the e-mail / SMS and records the result all inside the consumer transaction, so a slow SMTP server holds a pooled
connection and the `processed_events` claim for up to 61.5 s (`delivery.py:18-20`), and a crash after the send but before
the commit sends the message again on redelivery (accepted today in the docstring, `consumer.py:17-23`) — gap G6, F24.
When this task is done the consumer, inside T04's `prepare` step, commits a `sending` claim row in one short transaction,
sends with no transaction open, and records `sent` / `failed` plus its event in a second short transaction; it never
sends twice for one source event; and a scheduler-triggered sweep turns rows stuck in `sending` into `unknown` with
`notification.failed {error: "delivery_unknown"}` and an alert, without resending.

## Requirements
- **R1** (P6) When `prepare` receives a `notification.requested` or `alert.raised` event with a valid tenant and a
  recipient, the notification consumer shall, in one short transaction of its own (the claim), insert the notification
  row as `pending` (`ON CONFLICT (source_event_id) DO NOTHING`) and move it from `pending` to `sending` with
  `sending_started_at = now()`, commit, and only then send it with `deliver_with_retries` while no transaction is open.
- **R2** (P6) If the claim finds the source event's row of the event's tenant in any status other than `pending`
  (`sending`, `sent`, `failed`, `unknown`), or finds the row owned by another tenant, then the notification consumer shall
  not send, count `notification_delivery_skips_total{reason=<status> | "missing"}`, log a warning (masked recipient) for
  `missing`, and return `None` from `prepare`.
- **R3** (P6) When the send succeeded, the notification consumer shall, in a second short transaction of its own (the
  record), set the row `sent` (`sent_at = now()`, `attempts`) only if it is still `sending` and save the follow-up
  `notification.sent {notification_id, channel, recipient}` of the source event; after that transaction commits it counts
  `notifications_sent_total{channel, "sent"}` and, for `alert.raised`, `notification_alerts_total{severity, "sent"}`.
- **R4** (P6) When the send failed, the record transaction shall set the row `failed` (`attempts`, masked
  `error_message`) only if it is still `sending` and save `notification.failed {notification_id, channel, recipient,
  error}` with the masked error; after commit it counts `notifications_sent_total{channel, "failed"}` and, for
  `alert.raised`, `notification_alerts_total{severity, "failed"}`; a send failure is never raised (no event retry).
- **R5** (P6) If the record transaction finds the row no longer `sending` (the sweep already marked it `unknown`), then
  the notification consumer shall leave the row unchanged, save no event, log a warning and count
  `notification_delivery_skips_total{reason="late_result"}`.
- **R6** (P6) If the event has no `tenant_id` or a `tenant_id` that is not a UUID, then `prepare` shall return `None`
  without reading or writing any row and without sending (the event is acknowledged); a well-formed but unknown tenant id
  makes the claim INSERT fail its foreign key, so `prepare` raises and the event takes T04's retry → dead-letter path with
  nothing sent.
- **R7** (P6) If the request has no recipient (`notification.requested` without `recipient`, or `alert.raised` with no
  tenant `alert_email` and an empty `support_team_email`), then `prepare` shall return `None` without writing a row or
  sending, and for `alert.raised` count `notification_alerts_total{severity, "skipped"}`.
- **R8** (P6) When `prepare` builds a request, the notification consumer shall pick the builder from a dispatch table keyed
  by event type; the `alert.raised` builder reads the tenant's `alert_email` with a plain pool read (no transaction) and
  falls back to `settings.support_team_email`.
- **R9** (P6) When the same event is delivered again after its `processed_events` row was committed, the notification
  consumer shall not call `prepare` and shall not send (T04 pre-check), so one source event is sent once.
- **R10** (P6) If the process stops or the record transaction raises after the send, then on redelivery `prepare` shall
  find the row `sending`, not send again, and the consumer transaction shall commit `processed_events` with no
  notification event, leaving the row `sending` for the sweep.
- **R11** (P6) If another delivery of the same event commits its `processed_events` row while the first delivery is
  between its send and its record (batch reads can make a message look idle for 60 s and let a second worker reclaim it),
  then the first delivery's record transaction shall still set `sent` / `failed` and save its event, and the second
  delivery shall send nothing; only the row claim guarantees "sent once".
- **R12** (P6) The `deliver_with_retries` default per-attempt timeout shall be 15 s (whole delivery ≤ 46.5 s), shortening
  the window in which R11 can happen.
- **R13** (P6) When `StuckNotificationSweeper.sweep()` runs, the notification service shall select at most
  `MAX_ROWS_PER_RUN` (200) rows with status `sending` and `sending_started_at` older than
  `notification_sending_timeout_minutes`, group them by tenant (tenants in the order of their oldest row), and per
  tenant, in one transaction, set each still-matching row (re-checked by tenant, id, status and age) to `unknown` with
  `error_message = 'delivery_unknown'`, save one `notification.failed {notification_id, channel, recipient, error:
  "delivery_unknown"}` per marked row, never send anything, count `notifications_sent_total{channel, "unknown"}` per
  marked row after commit, and return the number of rows marked.
- **R14** (P6) When a sweep transaction marked at least one row whose `source_event_type` is not `alert.raised`, the
  notification service shall save in that same transaction exactly one `alert.raised` for that tenant
  (`alert_name = "notification_delivery_unknown"`, `severity = "warning"`) whose `details.count` and
  `details.notification_ids` cover only those non-alert rows and which contains no recipient.
- **R15** (P6) If every row a sweep transaction marked came from an `alert.raised` event, then the notification service
  shall save no `alert.raised` (no alert loop).
- **R16** (P6) If a tenant's sweep transaction raises, then the sweeper shall let the error propagate (that tenant's
  transaction rolls back; tenants already committed stay committed), so the route answers 500 and `HttpTriggerJob`
  records a failed run; the next run re-checks.
- **R17** (P6) When `POST /jobs/sweep-stuck-notifications` is called on the notification worker with a valid
  `X-Internal-Token`, the worker shall run one sweep and answer `200 {"repaired": <int>}`; without a valid token it shall
  answer `401` and run no sweep.
- **R18** (P6) The scheduler registry shall contain the HTTP job `sweep_stuck_notifications` (every 60 s) posting to
  `<notification_service_url>/jobs/sweep-stuck-notifications`.
- **R19** (P6) Migration `019_notification_delivery_state.sql` shall add `notifications.sending_started_at TIMESTAMPTZ`,
  the index `(tenant_id, status, sending_started_at)`, and a CHECK that `status` is one of `pending`, `sending`, `sent`,
  `failed`, `unknown`.
- **R20** (P6) The notification consumer shall perform no provider call inside any database transaction: the overridden
  `handle_prepared` and the required `handle_event` write nothing (the base class commits `processed_events`).
- **R21** (P6) If two deliveries of one event both run `prepare` before either records, then only the first claim shall
  move the row to `sending` and send; the second `prepare` returns `None` (R2).

## Decisions
- The committed claim is the `sending` row; `pending` only exists inside the claim transaction (and is still claimable if
  a committed `pending` row ever exists). This satisfies "commit the row before the send" while making "someone owns this
  send" a single committed fact — source: P6; task brief "pending → sending, sending_started_at".
- The result is recorded in `prepare`'s own second short transaction right after the send, not in `handle_prepared`
  (the brief's first sketch): a delivery that loses the `processed_events` race after sending (spec 04 R4 discards
  `prepared`) or whose consumer transaction fails would otherwise lose a known result and the sweep would later report a
  delivered message as `unknown` with an alert. Recording before the claim makes the result independent of
  `processed_events`; the consumer transaction only marks the event processed — source: PRD P6 "records the result in a
  second short transaction"; spec-review finding (batch reads, `redis_stream_event_bus.py:67-71` `count=10`).
- No resend ever: any row not `pending` at claim time means some delivery already owns (or finished) the send — source:
  decisions.md OPEN "Notification row stuck in `sending`".
- Result writes are guarded `AND status = 'sending'`, so a late result never overwrites the sweep's `unknown` (R5) —
  model `services/scheduler/repository.py:105-122` (re-checking UPDATE).
- Metrics are incremented after the transaction that saved the matching row / event commits, so a rolled-back attempt is
  not counted.
- Per-attempt timeout 20 s → 15 s (equal to the SMTP sender's per-step timeout, `senders/smtp_sender.py:28`): it narrows
  the R11 window; it is not a guarantee (`shared/events/retry_policy.py:32` is per message, and batch reads add queueing
  time) — source: spec 04 Q7 "every override passes a provider timeout".
- Sweep is one transaction per tenant (rows + their events + one alert) so the alert is atomic with the rows it reports
  and one outage sends one alert e-mail per tenant per run; no network I/O runs in it — source: decisions.md OPEN default
  "raise an alert"; reference `sweep_stuck_tools.py:60-83`.
- The sweep candidate scan reads across tenants (like `services/scheduler/repository.py:88-102`); it only returns ids and
  tenant ids, and every write re-checks with `tenant_id` in its WHERE — deliberate exception to "tenant in every WHERE"
  for repair scans.
- The sweep lives in the notification worker (it owns `notifications`) and is triggered by the scheduler over HTTP —
  source: contracts.md HTTP "Notification worker `POST /jobs/sweep-stuck-notifications`"; golden rule 5.
- Sweep `notification.failed` is a plain `DomainEvent` (the source event is not in memory): `tenant_id`, `call_id` = row
  call id or `None`, `causation_id = source_event_id`, `correlation_id = str(call_id)` only when `call_id` is not NULL
  (otherwise the field is omitted and gets a new id; `DomainEvent.correlation_id` is a non-optional `str`,
  `shared/events/domain_event.py:73`), `source_service = settings.service_name`. Sweep `alert.raised`: `tenant_id`, no
  `call_id`, default correlation, `source_service = settings.service_name`.
- `notification_sending_timeout_minutes` default 10 — source: contracts.md Settings.
- `notification_service_url` (not in contracts.md) defaults to the compose host `http://notification:8080`: the scheduler
  runs inside compose and `docker-compose.yml` is owned by no task, so a `localhost` default (sibling pattern,
  `shared/config.py:73-74`) would make the job fail every minute in the stack — see Q1.
- A CHECK constraint on `notifications.status` is added because none exists (`001_initial_schema.sql:252`) and sibling
  status columns have one (`008_billing.sql:63`, `009_transfers.sql:53`); see Q8.
- The index is built exactly as contracts.md fixes it (`(tenant_id, status, sending_started_at)`) — same trade-off as T05 Q5.
- One counter `notification_delivery_skips_total{reason}` covers claim skips, invalid tenants and late results; sweep
  results reuse `notifications_sent_total{channel, "unknown"}` — source: `services/notification_service/metrics.py:5-9`.

## Contracts
Migration `db/migrations/019_notification_delivery_state.sql` (new; writer `services/notification_service/repository.py`,
reader also `services/api_service/admin/repository.py:32-45` via `SELECT *`):
```sql
-- 019: two-phase notification delivery (001-architecture-revamp T09)
--   status: pending -> sending -> sent | failed | unknown
--   sending_started_at: set when a delivery claims the row; rows 'sending' longer than
--   NOTIFICATION_SENDING_TIMEOUT_MINUTES are marked 'unknown' by the notification worker sweep (never resent).
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS sending_started_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_notifications_tenant_status_sending
    ON notifications (tenant_id, status, sending_started_at);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'notifications_status_check') THEN
        ALTER TABLE notifications ADD CONSTRAINT notifications_status_check
            CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'unknown'));
    END IF;
END $$;
```
Repository (`services/notification_service/repository.py`; callers consumer + sweeper):
```python
async def claim_notification_for_sending(connection, tenant_id, source_event_id, source_event_type, call_id,
                                         channel, recipient, subject, body, template) -> str | None
    # caller holds a transaction:
    # INSERT INTO notifications (tenant_id, source_event_id, source_event_type, call_id, channel, recipient,
    #   subject, body, template, status) VALUES (..., 'pending') ON CONFLICT (source_event_id) DO NOTHING;
    # UPDATE notifications SET status = 'sending', sending_started_at = now()
    #   WHERE tenant_id = $1 AND source_event_id = $2 AND status = 'pending' RETURNING id   -> str(id) | None
async def get_notification_status(connection, tenant_id, source_event_id) -> str | None   # None = no row of this tenant
async def mark_notification_sent(connection, tenant_id, notification_id, attempts) -> bool
    # SET status='sent', sent_at=now(), attempts=$3 WHERE tenant_id=$1 AND id=$2 AND status='sending'; True = 1 row
async def mark_notification_failed(connection, tenant_id, notification_id, attempts, error_message) -> bool
    # SET status='failed', attempts=$3, error_message=$4 WHERE ... AND status='sending'
async def find_stuck_sending_notifications(database, timeout_minutes: int, limit: int) -> list[asyncpg.Record]
    # cross-tenant candidate scan (see Decisions):
    # SELECT id, tenant_id FROM notifications WHERE status='sending'
    #   AND sending_started_at < now() - make_interval(mins => $1) ORDER BY sending_started_at LIMIT $2
async def mark_notification_delivery_unknown(connection, tenant_id, notification_id, timeout_minutes: int,
                                             error_message: str) -> asyncpg.Record | None
    # UPDATE notifications SET status='unknown', error_message=$4
    #   WHERE tenant_id=$1 AND id=$2 AND status='sending' AND sending_started_at < now() - make_interval(mins => $3)
    #   RETURNING id, tenant_id, call_id, channel, recipient, source_event_id, source_event_type, status, error_message
# get_tenant_alert_email unchanged (called with self.database); create_pending_notification removed (only caller consumer.py:110).
```
Delivery (`services/notification_service/delivery.py`):
```python
SEND_TIMEOUT_SECONDS = 15.0          # was 20.0; MAX_SEND_ATTEMPTS = 3 and FIRST_BACKOFF_SECONDS = 0.5 unchanged

@dataclass(frozen=True)
class PreparedDelivery:
    """What prepare did: claimed, sent (or failed) and recorded; returned for logs/tests, not written again."""
    notification_id: str
    request: NotificationRequest
    result: DeliveryResult
    recorded: bool                   # False = record found the row no longer 'sending' (late_result)
```
Consumer (`services/notification_service/consumer.py`):
```python
class NotificationConsumer(BaseEventConsumer):
    # self.request_builders: dict[str, Callable[[DomainEvent], Awaitable[NotificationRequest | None]]]
    #   {NOTIFICATION_REQUESTED: self._build_requested_request, ALERT_RAISED: self._build_alert_request}
    async def prepare(self, event) -> PreparedDelivery | None
        # 1. tenant missing / not a UUID (known_tenant_uuid) -> None, skip reason "invalid_tenant"
        # 2. request = await self.request_builders[event.event_type](event); None -> None
        # 3. async with self.database.transaction(): claim_notification_for_sending(...)
        #      None -> get_notification_status(...) for the skip reason -> None
        # 4. send: deliver_with_retries(...) inside span "notification.deliver" (no transaction open)
        # 5. async with self.database.transaction(): mark_notification_sent/failed + save the follow-up event
        #      False -> late_result (no event)
        # 6. after commit: metrics; return PreparedDelivery(...)
    async def handle_prepared(self, event, connection, prepared) -> None   # writes nothing
    async def handle_event(self, event, connection) -> None                # writes nothing (never called by the base)
```
Sweeper (`services/notification_service/stuck_sweep.py`, new; caller `routes.py`):
```python
DELIVERY_UNKNOWN_ERROR = "delivery_unknown"
DELIVERY_UNKNOWN_ALERT_NAME = "notification_delivery_unknown"
MAX_ROWS_PER_RUN = 200
MAX_IDS_IN_ALERT = 20

def build_delivery_unknown_alert_payload(notification_ids: list[str], timeout_minutes: int) -> dict:
    # {"alert_name": "notification_delivery_unknown", "severity": "warning",
    #  "message": "<n> notification(s) stuck in sending for over <t> min were marked unknown and NOT resent",
    #  "details": {"count": n, "notification_ids": first MAX_IDS_IN_ALERT ids, "timeout_minutes": t}}   # no recipients

class StuckNotificationSweeper:
    def __init__(self, database: Database, settings: Settings): ...
    async def sweep(self) -> int     # R13-R16
```
Route (`services/notification_service/routes.py`, new; caller scheduler `HttpTriggerJob`):
```
POST /jobs/sweep-stuck-notifications   header X-Internal-Token   (served by run_worker on :8080)
  200 {"repaired": int}     401 {"detail": "Invalid internal token"}     500 when the sweep raises
def build_notification_jobs_router(sweeper: StuckNotificationSweeper) -> APIRouter
    # APIRouter(prefix="/jobs", dependencies=[Depends(require_internal_token)]); response model SweepResult{repaired: int}
```
Composition (`services/notification_service/main.py`):
```python
def create_notification_worker(database, event_bus, settings) -> NotificationConsumer:
    consumer = NotificationConsumer(database, event_bus, settings)
    consumer.http_router = build_notification_jobs_router(StuckNotificationSweeper(database, settings))
    return consumer
# __main__: run_worker(create_notification_worker)
```
Events (no new type; producers added):
```
notification.sent / notification.failed (consumer record transaction): unchanged payloads, follow-ups of the source event
notification.failed (sweep): {notification_id, channel, recipient, error: "delivery_unknown"}; envelope per Decisions
alert.raised (sweep, notification-service): payload = build_delivery_unknown_alert_payload(<non-alert row ids>, timeout)
```
Scheduler (`services/scheduler/jobs/registry.py`, appended after `EventStreamHealthJob()`):
```python
HttpTriggerJob(
    name="sweep_stuck_notifications",
    interval_seconds=60,
    url=_join_url(settings.notification_service_url, "/jobs/sweep-stuck-notifications"),
    description="notifications 'sending' > notification_sending_timeout_minutes -> 'unknown' "
                "+ notification.failed delivery_unknown + alert (never resent)",
)
```
Settings (`shared/config.py`, appended block) and `.env.example` (`# Two-phase notification delivery (T09)` +
`NOTIFICATION_SENDING_TIMEOUT_MINUTES=10`):
```python
# --- two-phase notification delivery (001-architecture-revamp T09) ---
# A notification 'sending' for longer than this is marked 'unknown' (never resent) by the notification worker sweep
notification_sending_timeout_minutes: int = 10
# Where the scheduler reaches the notification worker's job routes (compose host; see spec 09 Q1)
notification_service_url: str = "http://notification:8080"
```
Metrics (`services/notification_service/metrics.py`):
```python
NOTIFICATION_DELIVERY_SKIPS = Counter("notification_delivery_skips_total",
    "Deliveries that did not send or record: row already claimed/finished (by status), missing, invalid tenant, late result",
    ["reason"])   # sending | sent | failed | unknown | missing | invalid_tenant | late_result
# notifications_sent_total gains status label value "unknown" (sweep)
```
`docs/CONTRACTS.md`: the 019 row is appended as the last row of the "Migrations" table (number order on merge); everything
else goes into a new appended section "Two-phase notification delivery (001-architecture-revamp T09)" — not into the
existing "Scheduler jobs" table, so it cannot conflict with T13: `notifications.status` `pending -> sending -> sent |
failed | unknown`; the claim → send → record order and the no-resend rule; route `POST /jobs/sweep-stuck-notifications` on
the notification worker (:8080, internal token); job `| sweep_stuck_notifications | 60s | HTTP -> notification
/jobs/sweep-stuck-notifications | sending > NOTIFICATION_SENDING_TIMEOUT_MINUTES -> unknown + notification.failed
delivery_unknown + alert.raised (one per tenant per run; none for alert-sourced rows) |`; producers: `notification.failed`
also from the sweep, `alert.raised` also from notification; settings `NOTIFICATION_SENDING_TIMEOUT_MINUTES`,
`NOTIFICATION_SERVICE_URL`; amends golden rule 4 wording for this consumer (uses T04 `prepare`).

## Changes
1. `docs/CONTRACTS.md` — append row `| 019_notification_delivery_state.sql | notification (001 T09) | notifications.sending_started_at, status CHECK (pending/sending/sent/failed/unknown), index (tenant_id, status, sending_started_at) |` as the last "Migrations" row, and the appended T09 section above.
2. `db/migrations/019_notification_delivery_state.sql` (new) — as in Contracts, modelled on `db/migrations/015_post_call_processing.sql`.
3. `shared/config.py` — append the T09 settings block.
4. `.env.example` — append `# Two-phase notification delivery (T09)` + `NOTIFICATION_SENDING_TIMEOUT_MINUTES=10`.
5. `services/notification_service/repository.py` — replace `create_pending_notification` with `claim_notification_for_sending`; add `get_notification_status`, `find_stuck_sending_notifications`, `mark_notification_delivery_unknown`; guard `mark_notification_sent` / `mark_notification_failed` with `status = 'sending'` and return `bool`; module docstring states the status flow and the cross-tenant scan exception.
6. `services/notification_service/delivery.py` — `SEND_TIMEOUT_SECONDS = 15.0`, `PreparedDelivery`; docstring: no transaction around the send.
7. `services/notification_service/metrics.py` — `NOTIFICATION_DELIVERY_SKIPS`; comment the `unknown` status value.
8. `services/notification_service/consumer.py` — `request_builders` dispatch table, `prepare` (steps in Contracts), `handle_prepared` / `handle_event` writing nothing; record logic moved from `_record_success` / `_record_failure` into the record transaction; module docstring rewritten (claim → send → record, never resend, sweep).
9. `services/notification_service/stuck_sweep.py` (new) — sweeper + pure alert payload builder, modelled on `services/scheduler/jobs/sweep_stuck_tools.py:45-83` and `dead_letter_alerts.py:84-101`.
10. `services/notification_service/routes.py` (new) — internal job router, modelled on `services/billing/routes.py:23-40`.
11. `services/notification_service/main.py` — `create_notification_worker`, modelled on `services/billing/main.py:14-25`.
12. `services/notification_service/README.md` — two-phase flow, sweep route, new files and tests.
13. `services/scheduler/jobs/registry.py` — append the `sweep_stuck_notifications` `HttpTriggerJob` (last in the list).
14. `tests/test_scheduler_registry.py` — add `"sweep_stuck_notifications": 60` (last) to `EXPECTED_INTERVALS` and its URL to `expected_urls`; TP36 (see Q2).
15. `tests/test_notification_delivery.py` (new) — TP01, pure.
16. `tests/test_notification_repository.py` (new) — TP03-TP08, Postgres (skips when unreachable; one pooled connection from `database.pool.acquire()`, outer transaction rolled back; demo tenants).
17. `tests/test_notification_consumer.py` (new) — TP09-TP25, Postgres, same rollback. The consumer gets a `SavepointDatabase` on the test connection: `transaction()` opens a savepoint and keeps an `open_transactions` depth counter, and `fetch` / `fetchrow` / `fetchval` / `execute` delegate to the connection (spec 04's pre-check and the R8 pool read use them). `FakeChannelRouter` records each send with `open_transactions` and the row status read on the test connection at send time, can raise scripted errors, and can run an optional `on_send` coroutine. Full deliveries go through `_handle_once`.
18. `tests/test_notification_stuck_sweep.py` (new) — TP02 (pure) and TP26-TP32, Postgres, same rollback; stuck rows are made by backdating `sending_started_at`; assertions use the test's own row ids and outbox rows (committed stuck rows of the running stack may also be candidates), return values are checked as "at least".
19. `tests/test_notification_routes.py` (new) — TP33-TP35, no Docker (`FastAPI` + router + `FakeSweeper`; token from `get_settings().internal_api_token`).

## Edge cases
- **E1** SMTP slow (fake router sleeps) → claim already committed, no transaction open during the send (R1, R20).
- **E2** Same event delivered twice → second delivery skipped by `processed_events`, one send (R9).
- **E3** Two deliveries race before either records → one claim wins, one send (R21, R2).
- **E4** Crash between send and record / record transaction raises → redelivery finds `sending`, no resend, swept later (R10).
- **E5** DB down at the claim → `prepare` raises → T04 retry path, nothing sent (R1).
- **E6** Send fails permanently (recipients refused / unsupported channel) → `failed` + `notification.failed`, no retry (R4).
- **E7** Result arrives after the sweep marked `unknown` → row stays `unknown`, no event, `late_result` counted (R5).
- **E8** Event without tenant / malformed tenant / without recipient / alert with no support e-mail → nothing written or sent (R6, R7).
- **E9** Wrong tenant: a globex event whose `event_id` equals an acme row's `source_event_id` → no send, acme row
  unchanged, no globex row, warning logged (R2).
- **E10** Sweep re-check: row recorded `sent` between the scan and the UPDATE → not marked, not counted (R13).
- **E11** Sweep of a row that came from `alert.raised` → `unknown`, `notification.failed`, no new alert (R15).
- **E12** Many stuck rows of one tenant, some alert-sourced → one `alert.raised` listing only the non-alert rows (R14).
- **E13** Sweep route without / with a wrong token → 401, no sweep (R17).
- **E14** Second sweep run right after the first → none of the same rows marked again (R13).
- **E15** Row `sending` younger than the timeout → untouched (R13).
- **E16** Second worker reclaims the message while the first is between send and record → first still records `sent`,
  second sends nothing (R11).
- **E17** One tenant's sweep transaction fails → error propagates, earlier tenants stay committed, route 500 (R16).
- **E18** Well-formed unknown tenant id → claim fails on the foreign key → retry / dead letter, nothing sent (R6).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R12) `delivery.SEND_TIMEOUT_SECONDS == 15.0` and `MAX_SEND_ATTEMPTS * SEND_TIMEOUT_SECONDS + FIRST_BACKOFF_SECONDS * (2 ** (MAX_SEND_ATTEMPTS - 1) - 1) == 46.5` (regression guard on the constants only; R11 is proven by TP14) · `tests/test_notification_delivery.py`
- **TP02** (R14, R15) `build_delivery_unknown_alert_payload(["n1", ..., "n25"], 10)` → `alert_name` `notification_delivery_unknown`, `severity` `warning`, `details.count` 25, `details.notification_ids` the first 20, `details.timeout_minutes` 10; the JSON text contains no `@` and no `+1` · `tests/test_notification_stuck_sweep.py`
- **TP03** (R19) After migrations: `notifications.sending_started_at` exists (information_schema), index `idx_notifications_tenant_status_sending` exists (pg_indexes), and inserting an acme row with `status = 'bogus'` inside a savepoint raises `asyncpg.CheckViolationError` · `tests/test_notification_repository.py`
- **TP04** (R1) `claim_notification_for_sending` for a new acme source event → returns an id; the row has status `sending`, `sending_started_at` not NULL, channel / recipient / subject / body / template / source_event_type as given · `tests/test_notification_repository.py`
- **TP05** (R2, R21) Second `claim_notification_for_sending` with the same source event id → `None`, row unchanged (`sending`, same `sending_started_at`); a row inserted as `pending` beforehand is claimed (`sending`) by one call and `None` for the next · `tests/test_notification_repository.py`
- **TP06** (R2, E9) Acme row for source event X; `claim_notification_for_sending(globex, X, ...)` → `None`; `get_notification_status(globex, X)` → `None`; acme row unchanged; no globex row · `tests/test_notification_repository.py`
- **TP07** (R3, R5) `mark_notification_sent` on a `sending` row → True, status `sent`, `sent_at` set; on an `unknown` row → False, unchanged; `mark_notification_failed` on a `sent` row → False; globex tenant on an acme `sending` row → False, unchanged · `tests/test_notification_repository.py`
- **TP08** (R13, E10, E15) Acme `sending` row backdated 11 min and one 2 min old: `find_stuck_sending_notifications(db, 10, 100000)` includes the old one (with `tenant_id`) and not the young one; `mark_notification_delivery_unknown` on it → record with `channel`, `recipient`, `source_event_id`, `status` `unknown`, `error_message` `delivery_unknown`, and a re-read of the row shows the same; again → `None`; on a `sent` row → `None`; with the globex tenant → `None` · `tests/test_notification_repository.py`
- **TP09** (R1, R3, R20, E1) `notification.requested` (acme, e-mail) through `_handle_once`, `FakeChannelRouter` sleeping 0.2 s → at send time `open_transactions` was 0 and the row read on the test connection was `sending` with `sending_started_at` set; afterwards the row is `sent`, attempts 1; exactly one `notification.sent` outbox row for the event with payload `{notification_id, channel: "email", recipient}` and `causation_id` = the event id; outcome `success`; `notifications_sent_total{email, sent}` +1 · `tests/test_notification_consumer.py`
- **TP10** (R9, E2) The TP09 event through `_handle_once` a second time → outcome `duplicate`, send count stays 1, still one `notification.sent` · `tests/test_notification_consumer.py`
- **TP11** (R21, E3) A second consumer's `prepare(event)` runs inside the first one's `on_send` (first is between claim and record) → second returns `None`, `notification_delivery_skips_total{reason="sending"}` +1; send count 1 · `tests/test_notification_consumer.py`
- **TP12** (R10, E4) Crash between send and record: `repository.mark_notification_sent` monkeypatched to raise `asyncpg.PostgresError` once → first `_handle_once` raises after the send (send count 1), no `processed_events` key; second `_handle_once` → outcome `success`, send count still 1, row still `sending`, no `notification.sent` / `notification.failed` outbox row for the event, `processed_events` has the key · `tests/test_notification_consumer.py`
- **TP13** (R1, E5) The `SavepointDatabase.transaction()` raises `OSError("db down")` on its first use (the claim) → `_handle_once` raises, send count 0, no notifications row for the event, no `processed_events` key · `tests/test_notification_consumer.py`
- **TP14** (R11, E16) Consumer A delivers the event; its router's `on_send` runs `consumer_b._handle_once(event)` to completion (B sees `sending`, sends nothing, commits `processed_events`) → afterwards: send count 1, row `sent`, exactly one `notification.sent` outbox row, A's outcome `duplicate`, B's outcome `success` · `tests/test_notification_consumer.py`
- **TP15** (R4, E6) Router raises `smtplib.SMTPRecipientsRefused({"bob@example.com": (550, b"no")})` → row `failed`, attempts 1, `error_message` without `bob@example.com`; one `notification.failed` with that masked error; no exception; `notifications_sent_total{email, failed}` +1 · `tests/test_notification_consumer.py`
- **TP16** (R4) Channel `fax` → `UnsupportedChannelError` → row `failed`, one `notification.failed`, attempts 1 · `tests/test_notification_consumer.py`
- **TP17** (R4) `alert.raised` (severity `critical`) whose send fails permanently → row `failed`, one `notification.failed`, `notification_alerts_total{critical, failed}` +1 · `tests/test_notification_consumer.py`
- **TP18** (R3) Router raises `ConnectionError` on the first call only → row `sent`, attempts 2, `notification_send_retries_total{email}` +1 · `tests/test_notification_consumer.py`
- **TP19** (R5, E7) Router `on_send` backdates the row 11 min and runs `StuckNotificationSweeper(...).sweep()` (row → `unknown`) → after `prepare`: row `unknown`, no `notification.sent` for the event, returned `PreparedDelivery.recorded` False, `notification_delivery_skips_total{reason="late_result"}` +1 · `tests/test_notification_consumer.py`
- **TP20** (R6, E8) Events with `tenant_id=None` and with `tenant_id="not-a-uuid"` through `_handle_once` → outcome `success` (acknowledged path), no notifications row with that `source_event_id`, send count 0, `skips{invalid_tenant}` +2 · `tests/test_notification_consumer.py`
- **TP21** (R6, E18) Event with a random well-formed tenant UUID that has no `tenants` row → `_handle_once` raises `asyncpg.ForeignKeyViolationError`, send count 0, no row · `tests/test_notification_consumer.py`
- **TP22** (R7, E8) `notification.requested` without `recipient` → no row, send count 0; `alert.raised` for a tenant with `alert_email` NULL and the consumer's `support_team_email=""` → no row, `notification_alerts_total{warning, skipped}` +1 · `tests/test_notification_consumer.py`
- **TP23** (R8) `alert.raised` for acme after `UPDATE tenants SET alert_email='ops@acme.test'` (test transaction) → recipient `ops@acme.test` with the subject of `format_alert_email`; with `alert_email` NULL → the consumer's `support_team_email`; `notification_alerts_total{warning, sent}` +1 · `tests/test_notification_consumer.py`
- **TP24** (R2, E9) Acme `sent` row for source event X; a globex `notification.requested` with `event_id` X through `_handle_once` → send count 0, acme row unchanged, no globex row, no notification event, `skips{missing}` +1; an acme event whose own row is already `sent` (processed row deleted, as after retention) → send count 0, `skips{sent}` +1 · `tests/test_notification_consumer.py`
- **TP25** (R20) `handle_event(event, connection)` and `handle_prepared(event, connection, <PreparedDelivery>)` → no row, no outbox event, send count 0 · `tests/test_notification_consumer.py`
- **TP26** (R13, E10, E15) Two acme `sending` rows backdated 11 min, one acme `sending` row 2 min old, one acme `sent` row backdated 11 min → `sweep()` returns ≥ 2; the two are `unknown` / `delivery_unknown`; the young and the `sent` row unchanged; two `notification.failed` outbox rows `{notification_id, channel, recipient, error: "delivery_unknown"}` with `tenant_id` acme, `call_id` the row's call, `causation_id` the row's source event, `correlation_id` the row's call id; `notifications_sent_total{email, unknown}` +≥2 · `tests/test_notification_stuck_sweep.py`
- **TP27** (R14, E12) In TP26's run plus one stuck acme row from `alert.raised` (call_id NULL) → exactly one `alert.raised` outbox row for acme whose `details.notification_ids` contains the two non-alert ids and not the alert-sourced one, `details.count` counts only non-alert rows, `source_service` the consumer's service name; the alert-sourced row's `notification.failed` has `call_id` None and a non-empty `correlation_id` · `tests/test_notification_stuck_sweep.py`
- **TP28** (R13, R14) One stuck acme row and one stuck globex row → each marked; each tenant's `alert.raised` lists only its own row; each `notification.failed` carries its row's tenant · `tests/test_notification_stuck_sweep.py`
- **TP29** (R15, E11) The only test row is alert-sourced → marked `unknown`, one `notification.failed`, no `alert.raised` for that tenant that lists it · `tests/test_notification_stuck_sweep.py`
- **TP30** (R13, E14) `sweep()` twice → the second run marks none of the test's rows again and adds no outbox row for them; `MAX_ROWS_PER_RUN` monkeypatched to 1 with two test rows → at most one of them is marked in that run · `tests/test_notification_stuck_sweep.py`
- **TP31** (R13) Sweeper settings `notification_sending_timeout_minutes=30` → a row backdated 11 min is not marked; `Settings(_env_file=None).notification_sending_timeout_minutes == 10` with the env var removed · `tests/test_notification_stuck_sweep.py`
- **TP32** (R16, E17) Stuck acme row older than a stuck globex row; `repository.mark_notification_delivery_unknown` monkeypatched to raise for globex → `sweep()` raises; acme row `unknown` with its events, globex row still `sending` with no event · `tests/test_notification_stuck_sweep.py`
- **TP33** (R17) `POST /jobs/sweep-stuck-notifications` with the valid `X-Internal-Token` and a `FakeSweeper` holding 3 stuck items → `200 {"repaired": 3}`, the fake's stuck items now 0 · `tests/test_notification_routes.py`
- **TP34** (R17, R16, E13) Without the header and with a wrong token → `401`, the fake's 3 items unchanged; a `FakeSweeper` that raises → `500` (`TestClient(raise_server_exceptions=False)`) · `tests/test_notification_routes.py`
- **TP35** (R17) `main.create_notification_worker(FakeDatabase(), FakeEventBus(), Settings(_env_file=None))` returns a `NotificationConsumer` whose `http_router`, mounted in a `FastAPI` app, answers `401` on `POST /jobs/sweep-stuck-notifications` without a token (route exists, guarded) · `tests/test_notification_routes.py`
- **TP36** (R18) `build_job_registry(Settings(call_dispatcher_url=..., billing_url=..., notification_service_url="http://notification:8080/"))` → `sweep_stuck_notifications` is the last job, `kind == "http"`, interval 60, URL `http://notification:8080/jobs/sweep-stuck-notifications`; `Settings(_env_file=None).notification_service_url == "http://notification:8080"` · `tests/test_scheduler_registry.py`

- **TP37** (R3, R4, R10) Outbox save raises after a successful/failed record UPDATE: transaction rolls back to sending, no result event/counter; redelivery never resends · `tests/test_notification_consumer.py`
- **TP38** (R2) Existing failed/unknown rows return None from prepare, remain unchanged, count exact status skip and never send · `tests/test_notification_consumer.py`
- **TP39** (R13, R14) Candidate changes to sent after scan: sweep emits no failed/alert event, records no unknown metric and repairs none of that row · `tests/test_notification_stuck_sweep.py`
- **TP40** (R13, R14, R16) Aggregate alert save fails after two same-tenant unknown updates: both rows/events roll back, unknown metrics unchanged · `tests/test_notification_stuck_sweep.py`
- **TP41** (R8) Alert-email pool read rejects any open transaction; alert still selects tenant recipient and delivers · `tests/test_notification_consumer.py`

## Out of scope
- Making an SMTP attempt that times out after the server accepted the message safe — see Q6.
- `docker-compose.yml` `NOTIFICATION_SERVICE_URL` override and scheduler `depends_on: notification` — see Q1.
- Admin UI / `GET /notifications` changes (new statuses flow through `SELECT *` unchanged).
- Read batch size of `BaseEventConsumer` (`count=10`, T04's file) — see Q5.
- `ARCHITECTURE_REVIEW.md` G6 / F24 rows, README §7 — T17.

## Open questions
- **Q1** `docker-compose.yml` is owned by no task, yet the scheduler must reach the notification worker — default:
  `notification_service_url` defaults to the compose host `http://notification:8080` (works in compose unchanged; running
  the scheduler outside compose sets `NOTIFICATION_SERVICE_URL`); the feature lead may add the explicit common-env line
  and `depends_on` later — blocks: nothing.
- **Q2** `tests/test_scheduler_registry.py` compares the whole registry, so adding the job requires editing that existing
  file — default: T09 edits only `EXPECTED_INTERVALS` and `expected_urls` and adds TP36; T13 leaves those dicts alone —
  blocks: R18.
- **Q3** One alert per stuck row or per tenant per run? — default: one `alert.raised` per tenant per sweep run, saved with
  the rows, listing only non-alert rows; none when all rows are alert-sourced — blocks: R14, R15.
- **Q4** A send that succeeded but whose record arrives after the sweep marked `unknown` — default: keep `unknown` (the
  sweep already emitted `notification.failed delivery_unknown` and alerted); count `late_result`; never flip — blocks: R5.
- **Q5** Batch reads (`count=10`) let a message look idle for 60 s while it waits in the worker's batch, so a second worker
  may reclaim it — default: accepted; the claim prevents a second send and the record transaction in `prepare` keeps the
  first result (R11); lowering the batch size is T04's file and out of scope — blocks: nothing.
- **Q6** `deliver_with_retries` cancels an attempt with `asyncio.wait_for` but the SMTP thread (`smtp_sender.py:44-47`) keeps
  running, so a row recorded `failed` (or retried within one delivery) may still be delivered; the 15 s cap makes that a
  little more likely than 20 s — default: unchanged in T09; T17 records "recorded failed may still arrive / may arrive
  twice within one delivery" as a known limitation — blocks: nothing.
- **Q7** `handle_event` must exist (abstract) but is never called for a preparing consumer — default: it writes nothing —
  blocks: R20.
- **Q8** contracts.md row 019 does not mention a CHECK constraint — default: add `notifications_status_check`; the feature
  owner may drop it before merge — blocks: R19.
- **Q9** The sweep scan is cross-tenant while the index starts with `tenant_id` — default: build the index as contracts.md
  says (same as T05 Q5) — blocks: nothing.
- **Q10** Recording the result in `prepare` instead of `handle_prepared` deviates from the task brief's sketch — default:
  record in `prepare` (see Decisions; keeps known results that would otherwise be lost and reported as `unknown`) —
  blocks: R3, R4, R11.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-09
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m shared.database.migrate   # applies 019 to the local Postgres
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_notification_delivery.py tests/test_notification_repository.py tests/test_notification_consumer.py tests/test_notification_stuck_sweep.py tests/test_notification_routes.py tests/test_scheduler_registry.py tests/test_base_consumer.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
BASE=$(git -C /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-09 merge-base HEAD "$(grep '^- BASE:' /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/docs/features/001-architecture-revamp/decisions.md | tail -1 | sed 's/^- BASE: \([^ ]*\).*/\1/')")
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-09 "$BASE"
# After merge, from the main checkout only (notification + scheduler runtime changed):
docker compose up -d --build migrate notification scheduler && docker compose ps
set -a; . ./.env; set +a; curl -s -X POST -H "X-Internal-Token: $INTERNAL_API_TOKEN" http://localhost:8120/jobs/sweep_stuck_notifications/run
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
