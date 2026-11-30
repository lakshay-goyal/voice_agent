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
