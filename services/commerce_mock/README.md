# Commerce mock

Provide local customer, order, product, and CRM APIs and signed test webhooks.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [main.py](main.py) | Commerce mock service (port 8130) - the diagram box "Commerce / CRM APIs". |
| [metrics.py](metrics.py) | Prometheus metrics for the commerce mock (the fake store). |
| [routes.py](routes.py) | HTTP endpoints of the fake store (see docs/CONTRACTS.md, "Commerce mock API"). |
| [store_data.py](store_data.py) | The fake store's data, kept in memory. |
| [webhook_sender.py](webhook_sender.py) | Builds, signs and sends commerce webhooks to the API (POST /webhooks/commerce). |

## Run and verify

From the repository root: `python -m services.commerce_mock.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_commerce_provider.py](../../tests/test_commerce_provider.py), [test_post_call_crm.py](../../tests/test_post_call_crm.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
