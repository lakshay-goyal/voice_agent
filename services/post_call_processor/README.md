# Post call processor

Archive and analyze completed calls, update CRM, and plan notifications or callbacks.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [call_context.py](call_context.py) | Turns database rows into the small, plain objects the post-call steps work with. |
| [callbacks.py](callbacks.py) | Automatic callback for an unresolved call (after-call step A14). |
| [consumer.py](consumer.py) | PostCallProcessorConsumer - consumer group "post-call-processor". |
| [handoff.py](handoff.py) | Live human-handoff heads-up: call.transfer_requested -> e-mail to the tenant's support team. |
| [main.py](main.py) | Start the post-call processor worker:  python -m services.post_call_processor.main |
| [metrics.py](metrics.py) | Prometheus metrics of the post-call processor (scraped on METRICS_PORT 9112). |
| [notification_templates.py](notification_templates.py) | Text of the notifications that the post-call processor asks to send. |
| [notifications.py](notifications.py) | Which notifications to ask for after a call (after-call step A11). |
| [processor.py](processor.py) | PostCallProcessor - runs the post-call workflow for ONE finalized call. |
| [repository.py](repository.py) | All SQL used by the post-call processor. |
| [analysis/](analysis/) | Focused analysis implementations and contracts |
| [artifacts/](artifacts/) | Focused artifacts implementations and contracts |
| [crm/](crm/) | Focused crm implementations and contracts |

## Run and verify

From the repository root: `python -m services.post_call_processor.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_post_call_analysis.py](../../tests/test_post_call_analysis.py), [test_post_call_artifacts.py](../../tests/test_post_call_artifacts.py), [test_post_call_callbacks.py](../../tests/test_post_call_callbacks.py), [test_post_call_context.py](../../tests/test_post_call_context.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
