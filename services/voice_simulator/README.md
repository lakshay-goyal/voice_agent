# Voice simulator

Simulate inbound and outbound conversations and send provider-shaped webhooks.

The `crm_lookup` scenario calls `lookup_crm_contact` once, reads the returned
contact aloud, and includes the provider call id in its final summary so the
demo can verify exactly one delivered summary email. A reason containing `crm`
selects it after no-answer, transfer and complaint rules, before order lookup.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [call_registry.py](call_registry.py) | CallRegistry - the simulator's in-memory list of calls it has started. |
| [call_runner.py](call_runner.py) | Runs fake calls in the background. |
| [call_session.py](call_session.py) | CallSession = everything the simulator remembers about ONE fake call. |
| [main.py](main.py) | Voice simulator service (port 8100). |
| [metrics.py](metrics.py) | Prometheus metrics for the voice simulator. |
| [phone_lines.py](phone_lines.py) | The fake "Vapi phone numbers" the simulator knows about. |
| [recordings.py](recordings.py) | Fake call recordings - the simulator's stand-in for Vapi's recording storage. |
| [routes.py](routes.py) | HTTP endpoints of the simulator. They mimic the parts of the Vapi API we use (docs/CONTRACTS.md). |
| [webhook_client.py](webhook_client.py) | Sends Vapi-shaped webhooks to our api service (POST /webhooks/vapi). |
| [scenarios/](scenarios/) | Focused scenarios implementations and contracts |
| [scenarios/policy_question.py](scenarios/policy_question.py) | Refund policy question answered through `get_company_context`. |
| [scenarios/crm_lookup.py](scenarios/crm_lookup.py) | Contact lookup conversation and graceful CRM-unavailable sentence. |

## Run and verify

From the repository root: `python -m services.voice_simulator.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_choose_scenario.py](../../tests/test_choose_scenario.py), [test_post_call_recordings.py](../../tests/test_post_call_recordings.py), [test_simulator_idempotency.py](../../tests/test_simulator_idempotency.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
