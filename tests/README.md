# Test navigation

Tests stay in one pytest tree. File names describe the behavior under test;
the module docstring explains whether Docker is needed. Async tests normally
use `asyncio.run(...)`, and HTTP tests can run in-process with FastAPI.

This index lists direct imports by service to help find examples. It is a
navigation aid, not a claim that every function or failure is covered.

| Service | Related test files |
| --- | --- |
| [api_service](../services/api_service/README.md) | [test_admin_dead_letter_replay](test_admin_dead_letter_replay.py), [test_agent_config_cache](test_agent_config_cache.py), [test_agent_configuration_updates](test_agent_configuration_updates.py), [test_alertmanager_webhook](test_alertmanager_webhook.py), [test_api_auth](test_api_auth.py), [test_auth_roles](test_auth_roles.py), [test_call_envelope](test_call_envelope.py), [test_commerce_normalizer](test_commerce_normalizer.py), [test_commerce_provider](test_commerce_provider.py), [test_customer_call_artifact_api](test_customer_call_artifact_api.py), [test_dashboard_api](test_dashboard_api.py), [test_jwt_tokens](test_jwt_tokens.py), [test_knowledge_reindex](test_knowledge_reindex.py), [test_passwords](test_passwords.py), [test_reconcile_calls_query](test_reconcile_calls_query.py), [test_remaining_api_services](test_remaining_api_services.py), [test_shared](test_shared.py), [test_tenant_isolation](test_tenant_isolation.py), [test_tenant_resolver](test_tenant_resolver.py), [test_text_chunking](test_text_chunking.py), [test_tool_authorization](test_tool_authorization.py), [test_user_login](test_user_login.py), [test_voice_tool_catalog](test_voice_tool_catalog.py), [test_webhook_classifier](test_webhook_classifier.py) |
| [audit_writer](../services/audit_writer/README.md) | [test_audit_terminal](test_audit_terminal.py) |
| [billing](../services/billing/README.md) | [test_stripe_mock](integration/test_stripe_mock.py), [test_billing_payment_charger](test_billing_payment_charger.py), [test_billing_periods](test_billing_periods.py), [test_billing_usage_accrued](test_billing_usage_accrued.py), [test_billing_worker_composition](test_billing_worker_composition.py), [test_fake_payment_provider](test_fake_payment_provider.py), [test_invoice_totals](test_invoice_totals.py), [test_stripe_payment_provider](test_stripe_payment_provider.py) |
| [call_dispatcher](../services/call_dispatcher/README.md) | [test_choose_scenario](test_choose_scenario.py), [test_dispatch_eligibility](test_dispatch_eligibility.py), [test_dispatch_flow](test_dispatch_flow.py), [test_dispatch_repository](test_dispatch_repository.py), [test_reconcile_calls_query](test_reconcile_calls_query.py) |
| [call_lifecycle](../services/call_lifecycle/README.md) | [test_call_outcome](test_call_outcome.py), [test_call_status](test_call_status.py) |
| [commerce_mock](../services/commerce_mock/README.md) | [test_commerce_provider](test_commerce_provider.py), [test_crm_provider](test_crm_provider.py), [test_post_call_follow_ups](test_post_call_follow_ups.py) |
| [embedding_service](../services/embedding_service/README.md) | [test_embedding_service_api](test_embedding_service_api.py) |
| [event_telemetry](../services/event_telemetry/README.md) | [test_event_telemetry](test_event_telemetry.py) |
| [notification_service](../services/notification_service/README.md) | [test_alert_templates](test_alert_templates.py), [test_notification_sender_factory](test_notification_sender_factory.py), [test_sms_gateway_mock](test_sms_gateway_mock.py), [test_sms_sender_factory](test_sms_sender_factory.py), [test_smtp_sender](test_smtp_sender.py), [test_twilio_sms_sender](test_twilio_sms_sender.py) |
| [outbox_relay](../services/outbox_relay/README.md) | [test_outbox_quarantine](test_outbox_quarantine.py) |
| [post_call_processor](../services/post_call_processor/README.md) | [test_post_call_analysis](test_post_call_analysis.py), [test_post_call_artifacts](test_post_call_artifacts.py), [test_post_call_callbacks](test_post_call_callbacks.py), [test_post_call_context](test_post_call_context.py), [test_crm_provider](test_crm_provider.py), [test_post_call_follow_ups](test_post_call_follow_ups.py), [test_post_call_handoff](test_post_call_handoff.py), [test_post_call_notification_templates](test_post_call_notification_templates.py), [test_post_call_notifications](test_post_call_notifications.py), [test_post_call_processor](test_post_call_processor.py), [test_post_call_recordings](test_post_call_recordings.py) |
| [scheduler](../services/scheduler/README.md) | [test_scheduler_registry](test_scheduler_registry.py) |
| [sms_gateway_mock](../services/sms_gateway_mock/README.md) | [test_sms_gateway_mock](test_sms_gateway_mock.py) |
| [task_queue](../services/task_queue/README.md) | [test_task_queue](test_task_queue.py) |
| [usage_metering](../services/usage_metering/README.md) | [test_pricing](test_pricing.py), [test_rate_card](test_rate_card.py), [test_usage_metering_no_double_count](test_usage_metering_no_double_count.py) |
| [voice_simulator](../services/voice_simulator/README.md) | [test_choose_scenario](test_choose_scenario.py), [test_post_call_recordings](test_post_call_recordings.py), [test_simulator_idempotency](test_simulator_idempotency.py) |
| [workflow_engine](../services/workflow_engine/README.md) | [test_post_call_callbacks](test_post_call_callbacks.py), [test_redial_policy](test_redial_policy.py), [test_workflow_handlers](test_workflow_handlers.py) |

Infrastructure examples: [event bus](test_redis_stream_event_bus.py),
[repository boundaries](test_repository_structure.py), [retry rules](test_consumer_retry_policy.py),
[tenant isolation](test_tenant_isolation.py), and [provider contracts](test_commerce_provider.py).

Context agent and memory: [MCP server](test_mcp_server.py), [Eve client](test_eve_agent.py),
[live context tool](test_get_company_context.py), [prompt context](test_company_context.py),
[memory recall](test_customer_memory_recall.py), [inbound e-mail](test_email_webhook.py). The Eve
project has its own tests: `npm test` in [`context_agent/`](../context_agent/README.md).

Run all available tests with `python -m pytest tests -q -rs`, or use
`python scripts/verify_repository.py --coverage` for the complete code checks.
Tests requiring a missing service are reported as skipped. Some Postgres tests
live at this root; `--ignore=tests/integration` alone does not make every test offline.

`integration/` covers Redis, Stripe mock, and optional Google emulators.
Start the appropriate Compose dependencies first. Use the owning module
docstring for prerequisites and the pytest skip summary to see what did not run.
