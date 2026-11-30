# Notification service

Deliver requested email, SMS, and operational alerts through channel adapters.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [channel_router.py](channel_router.py) | NotificationChannelRouter - picks the right sender for a channel. |
| [consumer.py](consumer.py) | NotificationConsumer - the "Notification Module - Summaries / alerts" box. |
| [delivery.py](delivery.py) | Delivery with a small, bounded retry. |
| [main.py](main.py) | Start the notification worker:  python -m services.notification_service.main |
| [metrics.py](metrics.py) | Prometheus metrics for the notification service (shown on the worker's /metrics port). |
| [notification_request.py](notification_request.py) | NotificationRequest - one message to send, whatever event asked for it. |
| [repository.py](repository.py) | SQL for the `notifications` table (and the tenant's alert e-mail). |
| [alerts/](alerts/) | Focused alerts implementations and contracts |
| [senders/](senders/) | Focused senders implementations and contracts |
| [sms/](sms/) | Focused sms implementations and contracts |

## Run and verify

From the repository root: `python -m services.notification_service.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_alert_templates.py](../../tests/test_alert_templates.py), [test_notification_sender_factory.py](../../tests/test_notification_sender_factory.py), [test_sms_gateway_mock.py](../../tests/test_sms_gateway_mock.py), [test_sms_sender_factory.py](../../tests/test_sms_sender_factory.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.

## Delivery and repair

`prepare` commits a `pending → sending` claim, sends with no database transaction
open, then commits `sent` or `failed` and its follow-up event. Only pending rows
can be claimed. Redelivery never resends a sending, sent, failed or unknown row;
a failed record leaves the durable claim for repair. The consumer's base-class
transaction only saves its processed marker. Provider attempts time out at 15 s,
with up to three attempts and short backoff (46.5 s total budget).

[stuck_sweep.py](stuck_sweep.py) marks at most 200 expired sending claims unknown,
never resends, and saves notification.failed with `delivery_unknown`. It saves
one warning alert per tenant for non-alert sources; alert sources cannot create
an alert loop. Status and age are rechecked when writing, so late results cannot
overwrite unknown and completed rows cannot be swept. Metrics follow commit.
Each tenant's rows and events commit together; a failed tenant rolls back.

[routes.py](routes.py) serves `POST /jobs/sweep-stuck-notifications` on worker
port 8080 with `X-Internal-Token`. The scheduler calls it every 60 s using
`NOTIFICATION_SERVICE_URL` (default `http://notification:8080`). Override that
URL when running the scheduler outside Compose. Expiry defaults to 10 minutes
through `NOTIFICATION_SENDING_TIMEOUT_MINUTES`.

Migration 019 adds the sending clock, status CHECK and tenant/status/clock index.
Tests: `test_notification_delivery.py`, `test_notification_repository.py`,
`test_notification_consumer.py`, `test_notification_stuck_sweep.py`,
`test_notification_routes.py` and `test_scheduler_registry.py`. Database tests
use rollback/savepoints; they skip when Postgres is unreachable. SMTP timeout
cancellation does not stop its background thread, so a timed out provider attempt
may still arrive or retry within the same delivery. This workflow prevents a
new event delivery from initiating another send after a durable claim.
