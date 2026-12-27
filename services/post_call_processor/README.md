# Post call processor

`call.finalized` locks the call and queues independent artifact and analysis events.
`post_call.artifacts_requested` uploads outside a transaction, then records new references.
`post_call.analysis_requested` analyzes outside a transaction, then commits conclusions,
callbacks, notifications and a CRM request under a short call lock.
`post_call.crm_update_requested` writes through `shared.crm` outside a transaction,
then marks `crm_synced_at` only on success. CRM outages retry this event alone.
Live `call.transfer_requested` heads-up behavior is unchanged.

Duplicate event IDs skip preparation; step-specific done markers absorb new-ID replays.
Storage/download failures are logged and counted without blocking the other artifact.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [call_context.py](call_context.py) | Turns database rows into the small, plain objects the post-call steps work with. |
| [call_memory.py](call_memory.py) | One PII-masked memory per real conversation of a known customer. |
| [callbacks.py](callbacks.py) | Automatic callback for an unresolved call (after-call step A14). |
| [consumer.py](consumer.py) | PostCallProcessorConsumer - consumer group "post-call-processor". |
| [handoff.py](handoff.py) | Live human-handoff heads-up: call.transfer_requested -> e-mail to the tenant's support team. |
| [main.py](main.py) | Start the post-call processor worker:  python -m services.post_call_processor.main |
| [metrics.py](metrics.py) | Prometheus metrics of the post-call processor (scraped on METRICS_PORT 9112). |
| [notification_templates.py](notification_templates.py) | Text of the notifications that the post-call processor asks to send. |
| [notifications.py](notifications.py) | Which notifications to ask for after a call (after-call step A11). |
| [processor.py](processor.py) | PostCallProcessor - analysis preparation and transactional conclusions. |
| [repository.py](repository.py) | All SQL used by the post-call processor. |
| [analysis/](analysis/) | Focused analysis implementations and contracts |
| [artifacts/](artifacts/) | Focused artifacts implementations and contracts |
| [finalized.py](finalized.py) | Database-only fan-out to archive and analysis events. |
| [follow_ups.py](follow_ups.py) | Follow-up payload builders. |
| [artifacts/archive_step.py](artifacts/archive_step.py) | Upload preparation and transactional artifact registration. |
| [crm_update.py](crm_update.py) | Shared CRM provider write and sync completion marker. |

## Run and verify

From the repository root: `python -m services.post_call_processor.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_post_call_analysis.py](../../tests/test_post_call_analysis.py), [test_post_call_artifacts.py](../../tests/test_post_call_artifacts.py), [test_post_call_callbacks.py](../../tests/test_post_call_callbacks.py), [test_post_call_context.py](../../tests/test_post_call_context.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
