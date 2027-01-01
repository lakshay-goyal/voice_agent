# Api service

Accept tenant API requests, provider webhooks, and synchronous voice-tool calls.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [dependencies.py](dependencies.py) | FastAPI dependencies - small functions that routes ask for with Depends(...). |
| [main.py](main.py) | API service - the only HTTP entry point of the system. |
| [admin/](admin/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [agent_configs/](agent_configs/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [alerts/](alerts/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [artifacts/](artifacts/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [auth/](auth/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [billing/](billing/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [call_jobs/](call_jobs/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [calls/](calls/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [campaigns/](campaigns/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [commerce_webhooks/](commerce_webhooks/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [customers/](customers/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [dashboard/](dashboard/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [email_webhooks/](email_webhooks/) | Signed inbound e-mail, matched to a customer and stored as context |
| [health/](health/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [knowledge/](knowledge/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [mcp_server/](mcp_server/) | `POST /mcp`: the live tools for the Eve context agent, one short-lived token per call |
| [payments/](payments/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [tenants/](tenants/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [tool_permissions/](tool_permissions/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [tools/](tools/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [transfers/](transfers/) | Feature endpoints, input/output schemas, business operations, and SQL |
| [webhooks/](webhooks/) | Feature endpoints, input/output schemas, business operations, and SQL |

## Run and verify

From the repository root: `python -m services.api_service.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

The read-only `ask_shopify_store` voice tool uses Shopify Ask MCP. Register the
store's `*.myshopify.com` hostname as a `shopify_ask` row in `tenant_integrations`,
set `SHOPIFY_ASK_PROFILE_URL` to a public UCP agent profile that declares
`dev.ucp.common.ask`, then grant the tool to the tenant and its active assistant.
Shopify's example profile is suitable for a local smoke test. Host your own
profile for a deployed integration. This capability covers public store questions.

Start with [test_admin_dead_letter_replay.py](../../tests/test_admin_dead_letter_replay.py), [test_agent_config_cache.py](../../tests/test_agent_config_cache.py), [test_agent_configuration_updates.py](../../tests/test_agent_configuration_updates.py), [test_alertmanager_webhook.py](../../tests/test_alertmanager_webhook.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
