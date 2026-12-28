# Shared building blocks

Use these existing contracts before writing another infrastructure wrapper.
This package never imports a `services/` implementation. Business rules that
belong to one service stay with that service.

| Path | What to reuse |
| --- | --- |
| `config.py` | Validated settings, read once through `get_settings()` |
| `database/` | Connection pool, JSON codecs, transactions, migration runner |
| `events/base.py` | Event bus interface and received-message/health data |
| `events/factory.py` | Redis or optional Pub/Sub selection |
| `events/redis_stream_event_bus.py` | Redis transport, pending delivery, and safe trimming |
| `events/event_bus.py` | Compatibility exports for older imports; no implementation |
| `events/base_consumer.py` | Deduplication, per-event transaction, retries, dead letters |
| `events/domain_event.py`, `event_types.py`, `outbox.py` | Event envelope, event names, transactional publication |
| `scheduling/` | Single operation to schedule a call job and its event |
| `commerce/`, `embeddings/`, `storage/`, `task_queue/` | Provider interfaces, factories, local implementations |
| `context_agent/` | Ask the Eve agent one question under a deadline; disabled and fake implementations |
| `company_context/` | Policies and caller memory as a system prompt block, read at call start |
| `customer_memory/` | Save and recall what we know about a customer (pgvector) |
| `crm/` | CrmProvider contact reads and idempotent outcome writes; HTTP, memory and disabled implementations |
| `llm/` | Structured LLM client; Anthropic adapter and deterministic fake selected by factory |
| `security/secret_guard.py` | Refuse change-me defaults at API/worker startup outside local/test |
| `security/context_tokens.py` | Short-lived tokens for the context agent and the MCP server |
| `security/` | API key hashing, signatures, internal authentication, redaction |
| `telemetry/` | Structured logs, traces, and common metrics |
| `voice/tool_catalog.py` | Advertised tool names, descriptions, and argument schemas |
| `voice/assistant_builder.py` | Build the assistant payload from configuration and the tool catalog |
| `voice/permitted_tools.py` | Offer an assistant only the tools its tenant may use |
| `worker_runner.py` | Process startup/shutdown, shared dependency wiring, health endpoints |
| `tenancy.py` | Fixed local demo tenant identifiers |

A provider folder uses `base.py` for its interface, descriptive implementation
files, and `factory.py` for `create_<provider>(settings)`. Pass dependencies to
business code explicitly. Optional cloud packages stay lazily imported so
local development does not require a cloud account.

The scheduling operation and event persistence helpers are shared application
or infrastructure boundaries, so they own their SQL. Services reuse them
rather than copying their outbox and idempotency behavior. Tests live in
[`tests/`](../tests/README.md); run `python scripts/verify_repository.py` from
the repository root.
