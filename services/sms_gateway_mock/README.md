# Sms gateway mock

Provide an observable local Twilio-compatible SMS delivery endpoint.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [main.py](main.py) | SMS gateway mock (port 8150) - a local twin of Twilio's Messages API. |
| [message_store.py](message_store.py) | MessageStore - the mock's in-memory "outbox" of SMS it accepted. |
| [metrics.py](metrics.py) | Prometheus metrics of the SMS gateway mock (the local Twilio twin). |
| [routes.py](routes.py) | HTTP endpoints of the SMS gateway mock - the parts of Twilio's API we use. |

## Run and verify

From the repository root: `python -m services.sms_gateway_mock.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_sms_gateway_mock.py](../../tests/test_sms_gateway_mock.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
