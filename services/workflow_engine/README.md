# Workflow engine

React to commerce, campaign, payment, and call outcomes with follow-up work.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [billing_workflows.py](billing_workflows.py) | Billing workflow: `payment.failed` -> e-mail to the tenant's billing contact. |
| [campaign_workflows.py](campaign_workflows.py) | Campaign workflow: `campaign.created` -> one call job per audience customer. |
| [commerce_workflows.py](commerce_workflows.py) | Commerce workflows: commerce events -> proactive calls or SMS. |
| [consumer.py](consumer.py) | WorkflowEngineConsumer - the "Event Processing / workflow handlers" box. |
| [dispatch_table.py](dispatch_table.py) | The workflow DISPATCH TABLE: which handler runs for which event type. |
| [main.py](main.py) | Start the workflow engine:  python -m services.workflow_engine.main |
| [metrics.py](metrics.py) | Prometheus metrics for the workflow engine (served on its METRICS_PORT, 9109). |
| [payload_parsing.py](payload_parsing.py) | Small helpers to read ids out of event payloads safely. |
| [redial_workflows.py](redial_workflows.py) | No-answer redial workflow: call.finalized -> maybe a new call job a bit later. |
| [repository.py](repository.py) | SQL used by the workflow engine (nothing else lives here). |
| [workflow_context.py](workflow_context.py) | WorkflowContext - the small bag of things every workflow handler needs. |

## Run and verify

From the repository root: `python -m services.workflow_engine.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_post_call_callbacks.py](../../tests/test_post_call_callbacks.py), [test_redial_policy.py](../../tests/test_redial_policy.py), [test_workflow_handlers.py](../../tests/test_workflow_handlers.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
