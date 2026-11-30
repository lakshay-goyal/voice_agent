# Service ownership map

Each folder is one process. Start with its README, then `main.py`. The
[contracts](../docs/CONTRACTS.md) specify Compose names, ports, events, and routes.

| Service | What it owns |
| --- | --- |
| [api_service](api_service/README.md) | Accept tenant API requests, provider webhooks, and synchronous voice-tool calls. |
| [audit_writer](audit_writer/README.md) | Store a redacted business audit trail without emitting another event. |
| [billing](billing/README.md) | Accrue rated usage into invoices, close billing periods, and execute payments. |
| [call_dispatcher](call_dispatcher/README.md) | Check call eligibility and place one recoverable, idempotent provider dial. |
| [call_lifecycle](call_lifecycle/README.md) | Update conversation state and finalize each call once. |
| [commerce_mock](commerce_mock/README.md) | Provide local customer, order, product, and CRM APIs and signed test webhooks. |
| [embedding_service](embedding_service/README.md) | Expose the local embedding model through an OpenAI-compatible HTTP API. |
| [event_telemetry](event_telemetry/README.md) | Translate domain events into operational metrics, separate from the audit ledger. |
| [notification_service](notification_service/README.md) | Deliver requested email, SMS, and operational alerts through channel adapters. |
| [outbox_relay](outbox_relay/README.md) | Publish committed outbox events and quarantine persistently failing rows. |
| [post_call_processor](post_call_processor/README.md) | Prepare artifacts, analysis and shared CRM updates in independent events; enrich late reports without repeating follow-ups. |
| [scheduler](scheduler/README.md) | Run registered maintenance jobs on timers or authenticated internal HTTP requests. |
| [sms_gateway_mock](sms_gateway_mock/README.md) | Provide an observable local Twilio-compatible SMS delivery endpoint. |
| [task_queue](task_queue/README.md) | Queue delayed dial commands and deliver them to the dispatcher with retries. |
| [usage_metering](usage_metering/README.md) | Rate unique billable voice and tool usage using the tenant's effective prices. |
| [voice_simulator](voice_simulator/README.md) | Simulate inbound and outbound conversations and send provider-shaped webhooks. |
| [workflow_engine](workflow_engine/README.md) | React to commerce, campaign, payment, and call outcomes with follow-up work. |

The API groups its endpoints by feature. Workers react to events or delayed
commands; they share the outbox and consumer lifecycle rather than calling each
other's internals. See [shared code](../shared/README.md) before adding infrastructure.

For a new feature, follow the [layer and naming guide](../docs/CODEBASE_GUIDE.md).
The architectural checker scans every service; CI runs the same verification command as local development.
