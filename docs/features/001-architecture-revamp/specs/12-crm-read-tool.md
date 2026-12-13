# Spec 12 — In-call CRM read tool

Feature: 001-architecture-revamp · Task: T12 · Tier: deep · P: P7 · Depends: T06, T03 (wave 1; `016_tenant_scoped_tool_call_ids.sql` and the `gateway.py` / `tools/repository.py` lines are as on the integration branch after wave 1 merged)

## Problem
During a live call the agent can read the store account (`services/api_service/tools/lookup_commerce_customer.py:24-62`)
but not the CRM record: no tool reads a CRM contact, and the only CRM code writes after the call (gap G7). T06 adds
`shared/crm` `CrmProvider.find_contact` with no caller. When this task is done, a tenth live tool `lookup_crm_contact`
returns the caller's CRM contact (masked e-mail, tags, last outcome) through the Secure Tool Gateway. Phone and store
come only from trusted rows. It is seeded on for the two demo tenants, fails closed for every other tenant, and turns
a CRM outage into a fast `tool.failed` well inside the gateway's 8 s budget.

## Requirements
- **R1** (P7) The shared tool catalog shall advertise `lookup_crm_contact` as its last entry, with the exact description and empty-object parameters in Contracts, so `ALL_TOOL_NAMES` ends with `lookup_crm_contact`.
- **R2** (P7) The tool registry shall include `LookupCrmContactTool` in `TOOL_CLASSES`, and `create_tool_registry()` shall build without a drift error and list the tool names in catalog order.
- **R3** (P7) When `lookup_crm_contact` runs for a call whose customer (the `customer_id` of our calls row) has a phone number in the call's tenant, the tenant has a commerce store in `tenant_integrations`, and the CRM knows that phone in that store, the tool shall call `find_contact(context.tenant_id, store_id, phone)` and return `{"found": true, "contact": {name, email_masked, tags, last_outcome}}` as in Contracts.
- **R4** (P7) The tool shall ignore every argument it receives: a `phone`, `store_id` or any other key in `arguments` shall never change which store or phone is looked up.
- **R5** (P7) If the call has no customer, the customer has no phone in the call's tenant, the tenant has no commerce store, or the CRM answers "no contact" (`None`), then the tool shall return `{"found": false, "contact": null}`. In the first three cases it shall not ask the CRM.
- **R6** (P7) The tool shall build `email_masked` with `shared/security/redaction.py` (`mask_pii_text`) only when the e-mail, after trimming surrounding whitespace, fully matches `EMAIL_PATTERN`. A missing, blank or non-matching e-mail shall become `null` (never passed through unmasked). `tags` shall be a JSON list, and `name` and `last_outcome` shall be passed through unchanged.
- **R7** (P7) If the CRM raises `CrmUnavailableError` or does not answer within `deadline_seconds` (default `CRM_LOOKUP_DEADLINE_SECONDS = 6.0`, below the gateway's `TOOL_TIMEOUT_SECONDS = 8.0`), then the tool shall raise `CrmLookupUnavailableError` (a `ValueError`) whose message is `CRM_UNAVAILABLE_MESSAGE`. The unchanged gateway then shall record the invocation `failed` with that message, save `tool.failed {tool_name, error: CRM_UNAVAILABLE_MESSAGE, duration_ms}`, and answer `{"toolCallId", "error": CRM_UNAVAILABLE_MESSAGE}`, never `timed_out`.
- **R8** (P7) The tool's log records and its `tool.lookup_crm_contact` span shall never contain the caller's phone, e-mail or name. The one WARNING on the R7 path shall carry `tenant_id` and `error_type` only.
- **R9** (P7) The tool shall use the `CrmProvider` passed to its constructor; when none is passed, it shall create one with `create_crm_provider(context.settings)` on first use and reuse it for later calls.
- **R10** (P7) When migration `021_crm_tool_permission.sql` runs, it shall insert `tenant_tool_permissions (tenant_id, 'lookup_crm_contact', allowed=true)` for each of the two demo tenants that exists, and for no other tenant. Because it uses `ON CONFLICT (tenant_id, tool_name) DO NOTHING`, an existing row (for example `allowed=false`) shall be kept, and running it again shall change nothing.
- **R11** (P7) If the call's tenant has no `tenant_tool_permissions` row for `lookup_crm_contact`, then the gateway shall deny it: response `{"toolCallId", "error": "not_authorized"}`, invocation `failed` with `not_authorized`, `tool.failed {error: "not_authorized"}`, and the CRM never asked (fail closed).
- **R12** (P7) While a call belongs to tenant B, the tool shall look up only tenant B's customer phone and tenant B's store. A contact known only in tenant A's store shall answer `{"found": false, "contact": null}`.
- **R13** (P7) When the gateway receives the same provider tool-call id again for the same tenant after the first call finished, the second answer shall carry the stored first result (same data, even if the CRM changed in between), and only one `tool_invocations` row shall exist. A retry that arrives while the first call is still running gets the existing "This tool call is still being processed" answer (`gateway.py:165-166`, unchanged).
- **R14** (P7) If `create_crm_provider(context.settings)` raises (for example an unknown `crm_provider`), then the tool shall raise `CrmLookupUnavailableError(CRM_UNAVAILABLE_MESSAGE)` and log one WARNING with `tenant_id` and `error_type` only, so no configuration text reaches the agent, `tool_invocations` or `tool.failed`.

## Decisions
- Phone = `customers.phone_number` of the calls row's `customer_id`, read with `shared/commerce/store_lookup.py:39-47` `find_customer_phone(db, tenant_id, customer_id)` (`tenant_id` in the WHERE). This is the same trusted source as `lookup_commerce_customer.py:33`. `ToolContext` carries no `customer_phone` (`base_tool.py:18-31`), and a new `calls.customer_phone` query would go in `tools/repository.py`, which T12 does not own (Q3) — source: task brief, golden rule 3 (`docs/CONTRACTS.md:36`).
- Store id = `find_store_id_for_tenant(context.database, context.tenant_id)` (`shared/commerce/store_lookup.py:22-36`), never from arguments. The store id is the CRM's tenant boundary (T06 decision) — source: `commerce_tool_support.py:5-7`.
- A CRM outage becomes `tool.failed`, not `found: false`. `None` means "no such contact" and must not be reported for a broken CRM (T06 decision, specs/06 Decisions). The gateway is unchanged: it already turns a `ValueError` into a `failed` outcome with a message safe for the agent (`gateway.py:202-204`). So `CrmLookupUnavailableError(ValueError)` carries a fixed message with no PII. Letting `CrmUnavailableError` escape would log a stack trace as "internal error" (`gateway.py:205-210`) — source: task brief; Q4.
- Total deadline of 6.0 s around `find_contact` (`asyncio.timeout`). T06 reads are two sequential GETs, each with 3 s per httpx phase, and no total deadline (T06 Q4: "T12 may wrap the call"). Without the wrapper the gateway's 8 s `wait_for` (`gateway.py:193-201`) could fire first and record `timed_out`. 6 s leaves 2 s for the two DB reads. The value is a constant with a constructor override (tests use 0.05 s), with no new Setting.
- The tool is a `Tool` subclass in its own file, not a `CommerceTool`. It needs a `CrmProvider`, not a `CommerceProvider`. It copies the two-line lazy-provider pattern of `commerce_tool_support.py:26-33` instead of adding a shared base module (T12 owns only `lookup_crm_contact.py` and `registry.py`).
- `name` is returned raw (the agent greets the caller by name), the same as `lookup_commerce_customer.py:59`. Only the e-mail is masked, per contracts.md. `external_id` is not exposed (not in the contracts.md result shape).
- Effect of the tenth catalog name on agent configs. Configs created without an explicit list include the tool (`agent_configs/schemas.py:19` `list(ALL_TOOL_NAMES)`). The built-in fallback config advertises it (`agent_configs/fallback.py:20`). A tenant with no config at all passes the agent check (`authorization.py:90-91`). Every stored config keeps its own JSONB list, so the demo configs seeded with `ALL_NINE_TOOLS` (`scripts/seed_data.py:36-46,65,131`) neither advertise nor allow it (`not_enabled_for_agent`) until edited. The permission API now lists the tool (`tool_permissions/service.py:34-47`). T12 does not rewrite stored configs: a migration doing so would bypass `agent_config_versions` (Q1).
- Migration 021 copies the seed shape of `db/migrations/004_rag_tools.sql:60-75` (`SELECT ... FROM tenants WHERE id IN (demo ids)`), so a database without the demo tenants inserts nothing and cannot fail on the foreign key — source: contracts.md DB table.
- The gateway (`gateway.py`), authorizer and `tools/repository.py` are unchanged. Every requirement on them (R7, R11, R13) is existing behaviour, proven for the new tool by tests.

## Contracts
`docs/CONTRACTS.md` (append-only, Changes 1). Migrations table row:
`| 021_crm_tool_permission.sql | tool gateway (001-architecture-revamp T12) | seed tenant_tool_permissions (demo tenants, 'lookup_crm_contact', true), ON CONFLICT DO NOTHING; every other tenant stays fail-closed |`.

`shared/voice/tool_catalog.py` — new last entry of `TOOL_DEFINITIONS` (read by `build_tool_list`, the registry check, agent-config defaults and the permission API):
```python
"lookup_crm_contact": {
    "description": "Look up the caller's CRM contact (name, masked e-mail, tags, last call outcome) using the phone number they are calling from.",
    "parameters": {"type": "object", "properties": {}},
},
```

`services/api_service/tools/lookup_crm_contact.py` (new) — called by `ToolGateway._execute` (`gateway.py:193-210`) through the registry:
```python
CRM_LOOKUP_DEADLINE_SECONDS = 6.0           # must stay below gateway.TOOL_TIMEOUT_SECONDS (8.0)
CRM_UNAVAILABLE_MESSAGE = (
    "I can't reach the customer records right now. Continue without them, or offer a callback."
)
NOT_FOUND_RESULT = {"found": False, "contact": None}   # returned as a fresh dict each time

class CrmLookupUnavailableError(ValueError):
    """CRM down or too slow; a ValueError so the gateway reports the message to the agent (gateway.py:202-204)."""

def mask_contact_email(email: str | None) -> str | None
    # EMAIL_PATTERN.fullmatch(email.strip()) -> mask_pii_text(email.strip()); else None

def build_contact_view(contact: CrmContact) -> dict
    # {"name": contact.name, "email_masked": mask_contact_email(contact.email),
    #  "tags": list(contact.tags), "last_outcome": contact.last_outcome}

class LookupCrmContactTool(Tool):
    name = "lookup_crm_contact"
    def __init__(self, crm_provider: CrmProvider | None = None,
                 deadline_seconds: float = CRM_LOOKUP_DEADLINE_SECONDS)
    def crm_provider(self, context: ToolContext) -> CrmProvider        # lazy create_crm_provider(context.settings), cached in self._crm_provider;
                                                                        # its ValueError becomes CrmLookupUnavailableError (R14)
    async def run(self, context: ToolContext, arguments: dict) -> dict  # arguments ignored
```
Result (JSON string in the Vapi `result`, `gateway.py:67-69`; also stored in `tool_invocations.result` and `tool.succeeded`):
```json
{"found": true,  "contact": {"name": "Alice Johnson", "email_masked": "a***@example.com", "tags": ["loyalty:gold"], "last_outcome": null}}
{"found": false, "contact": null}
```
Errors (gateway, unchanged): CRM down or slow → `{"toolCallId": id, "error": CRM_UNAVAILABLE_MESSAGE}` + `tool.failed {tool_name: "lookup_crm_contact", error: CRM_UNAVAILABLE_MESSAGE, duration_ms}`. Denied → `{"toolCallId": id, "error": "not_authorized"}` + `tool.failed {error: "not_authorized"}`.

Seam with T06 (`shared/crm`, merged): `CrmProvider.find_contact(tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None`, raises `CrmUnavailableError`. `CrmContact(external_id, name, email, tags: tuple[str, ...], last_outcome)`. `create_crm_provider(settings)`. `InMemoryCrmProvider.add_contact(store_id, phone, contact)`, `.unavailable`.

Log record on the R7 path: `logger.warning("CRM lookup unavailable", extra={"tenant_id": str, "error_type": "CrmUnavailableError" | "TimeoutError" | "ValueError"})`. Span `tool.lookup_crm_contact`, attributes `tenant_id` and `crm.found` (bool, set when an answer arrives).

`db/migrations/021_crm_tool_permission.sql` (new):
```sql
-- 021 - lookup_crm_contact permission (001-architecture-revamp T12, gap G7).
-- Fail closed: only the two demo tenants get the new live CRM tool; every other tenant
-- has no row and is denied until an admin allows it (PUT /api/tool-permissions).
INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
SELECT tenant.id, 'lookup_crm_contact', true
FROM tenants tenant
WHERE tenant.id IN ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002')
ON CONFLICT (tenant_id, tool_name) DO NOTHING;
```

## Changes
1. `docs/CONTRACTS.md` — append only. Add the 021 row (Contracts) at the end of "Migrations (reserved numbers)". Below the "Tool names" line (`:168`), add `- Tool added by 001-architecture-revamp T12: lookup_crm_contact (arguments {}; phone = the call's customer phone in its tenant, store = tenant_integrations; result {found, contact: {name, email_masked, tags, last_outcome} | null}; CRM down or > 6 s -> tool.failed with a fixed message).` Existing lines stay untouched. Other tasks add migration rows at the same place: on merge keep every task's row, in number order (as `specs/03-webhook-keys-and-tool-ids.md` does).
2. `db/migrations/021_crm_tool_permission.sql` (new) — exactly as in Contracts, modelled on `db/migrations/004_rag_tools.sql:60-75`.
3. `shared/voice/tool_catalog.py` — append the `lookup_crm_contact` entry after `lookup_commerce_customer` (`:83-86`). `ALL_TOOL_NAMES` follows automatically.
4. `services/api_service/tools/lookup_crm_contact.py` (new) — module docstring (why: live CRM read, trusted phone/store, outage → fast `tool.failed`). Constants, error class, the two pure helpers and the tool, as in Contracts. Flow: no customer → not found; phone via `find_customer_phone`; empty → not found; store via `find_store_id_for_tenant`; empty → not found; then `asyncio.timeout(self.deadline_seconds)` around `find_contact` inside span `tool.lookup_crm_contact`; `(CrmUnavailableError, TimeoutError)` → warning log + `raise CrmLookupUnavailableError(CRM_UNAVAILABLE_MESSAGE) from None`; `None` → not found; else `{"found": True, "contact": build_contact_view(contact)}`. Modelled on `services/api_service/tools/lookup_commerce_customer.py` and `commerce_tool_support.py:26-36`.
5. `services/api_service/tools/registry.py` — import `LookupCrmContactTool` and append it to `TOOL_CLASSES` after `LookupCommerceCustomerTool` (`:32`), so the order matches the catalog.
6. `tests/test_voice_tool_catalog.py` — add the new entry to `EXPECTED_TOOL_DEFINITIONS` (`:20-94`) and the TP01/TP02 assertions (Q5).
7. `tests/test_lookup_crm_contact.py` (new) — unit rows with a `FakeDatabase` copied from `tests/test_commerce_provider.py:143-170`, `InMemoryCrmProvider`, a `SlowCrmProvider(CrmProvider)` that sleeps, `FakeOutageCrmProvider(CrmProvider)` whose `find_contact` always raises `CrmUnavailableError` whatever the input (proves "the CRM was not asked"), and `MockHttpCrmProvider("http://commerce-mock", transport=httpx.ASGITransport(app=app))` with the commerce-mock app built as in `tests/test_commerce_provider.py:103-107`. Gateway rows use Postgres and commit nothing (pattern of specs/03 and specs/01). See the Test plan intro.
8. `tests/test_crm_tool_permission_migration.py` (new) — Postgres (skip when unreachable). Each test opens one connection and an outer transaction, runs the file's SQL, asserts, and rolls back, so the shared dev DB is never changed.

## Edge cases
- **E1** Unknown caller (no `customer_id` on the call) → `{"found": false, "contact": null}`, CRM not asked (R5).
- **E2** `customer_id` belongs to another tenant → `find_customer_phone` returns `None` (tenant in WHERE) → not found, CRM not asked (R5, R12).
- **E3** Tenant without a commerce store → not found, CRM not asked (R5).
- **E4** CRM has no contact for the phone, or `crm_provider=disabled` → not found (R5).
- **E5** CRM down (connection refused, 5xx, malformed body) → `tool.failed` with `CRM_UNAVAILABLE_MESSAGE` (R7).
- **E6** CRM slow (two reads near 3 s each) → deadline 6 s → `failed`, not `timed_out` (R7).
- **E7** E-mail `None`, blank, `"not-an-email"`, or text with an e-mail inside other words → `email_masked: null` (R6).
- **E8** The LLM sends `{"phone": "<other tenant's caller>", "store_id": "globex-store"}` → ignored (R4).
- **E9** Vapi retries the same tool call → stored answer, one invocation row, even if the CRM changed meanwhile (R13).
- **E10** A tenant that is not a demo tenant (no permission row) → `not_authorized` (R11).
- **E11** A demo tenant whose stored agent config lacks the tool (seed `ALL_NINE_TOOLS`) → `not_enabled_for_agent` → `not_authorized` (existing gateway rule, Q1).
- **E12** A demo tenant already has a `lookup_crm_contact` row with `allowed=false` before 021 runs → stays `false` (R10).
- **E14** Vapi retries while the first call is still running (up to 6 s) → existing "This tool call is still being processed" answer (`gateway.py:165-166`) (R13).
- **E15** `CRM_PROVIDER` misconfigured → `tool.failed` with `CRM_UNAVAILABLE_MESSAGE`, never the config error text (R14).
- **E13** Stale data: an outcome recorded by post-call after the read is not in this answer; the next call reads it (R3).

## Test plan
TDD order: catalog and registry, then pure helpers, then the tool, then the gateway path and the migration. Async via `asyncio.run`. Unit rows need no Docker.

Postgres rows (TP15-TP22) skip when Postgres is unreachable and commit nothing. Each builds `Database(get_settings().database_url)`, runs `await database.connect()` (a connection error skips the test) and `await database.close()` in a `finally`, and takes one connection with `database.pool.acquire()` (so the `jsonb` codecs are set). It opens an outer transaction that is rolled back at the end, runs `SET LOCAL lock_timeout = '3s'`, then executes the SQL of `db/migrations/016_tenant_scoped_tool_call_ids.sql` (T03, idempotent) and `021_crm_tool_permission.sql`. A `LockNotAvailableError` skips the test with the reason "dev database busy". Inside that transaction each test inserts throwaway tenants (unique `slug`), their own commerce store id (`t12-store-<uuid>`), customer (`+1999` + 7 random digits), a non-default agent config with `enabled_tools=["lookup_crm_contact"]`, a permission row when the row needs one, and a `calls` row pointing at that customer and config. Gateway rows pass `ToolGateway(SavepointDatabase(connection), ToolRegistry([LookupCrmContactTool(...)]), Settings())`. `SavepointDatabase` is a small class in the test file: `transaction()` is a nested `connection.transaction()`, and `fetch`/`fetchrow`/`fetchval`/`execute` delegate to the connection. No outbox row is ever relayed, so no live consumer reacts. The in-memory CRM contact is registered under the test store id and phone.
- **TP01** (R1) the catalog equals the snapshot with the new `lookup_crm_contact` entry (exact description and `{"type": "object", "properties": {}}`), and `ALL_TOOL_NAMES[-1] == "lookup_crm_contact"` · `tests/test_voice_tool_catalog.py`
- **TP02** (R2) `create_tool_registry().names() == list(TOOL_DEFINITIONS)` and `get("lookup_crm_contact")` is a `LookupCrmContactTool` · `tests/test_voice_tool_catalog.py`
- **TP03** (R3, R6) `InMemoryCrmProvider` with Alice in `acme-store` (`+15550000001`, `alice@example.com`, tags `("loyalty:gold",)`, last outcome `"resolved"`) and an acme context whose customer has that phone → result `{"found": True, "contact": {"name": "Alice Johnson", "email_masked": "a***@example.com", "tags": ["loyalty:gold"], "last_outcome": "resolved"}}` · `tests/test_lookup_crm_contact.py`
- **TP04** (R3, R6) `MockHttpCrmProvider` over `httpx.ASGITransport` to the in-process commerce-mock, same acme context → `contact == {"name": "Alice Johnson", "email_masked": "a***@example.com", "tags": ["loyalty:gold"], "last_outcome": None}` and `json.dumps(result)` succeeds · `tests/test_lookup_crm_contact.py`
- **TP05** (R4, E8) the TP03 setup with Grace (`+15550200001`) also added to `globex-store`, run with arguments `{"phone": "+15550200001", "store_id": "globex-store"}` → still Alice's contact · `tests/test_lookup_crm_contact.py`
- **TP06** (R5, E1) context with `customer_id=None` and `FakeOutageCrmProvider` → `{"found": False, "contact": None}` and no exception (the CRM was not asked) · `tests/test_lookup_crm_contact.py`
- **TP07** (R5, E3) tenant with no store in the fake database and `FakeOutageCrmProvider` → `{"found": False, "contact": None}`, no exception · `tests/test_lookup_crm_contact.py`
- **TP08** (R5, E4) known customer and store, but the CRM has no contact for the phone → `{"found": False, "contact": None}`; the same with `crm_provider="disabled"` via settings → same result · `tests/test_lookup_crm_contact.py`
- **TP09** (R6, E7) parametrized `mask_contact_email`: `None` → `None`; `""` / `"   "` → `None`; `"not-an-email"` → `None`; `"call alice@example.com now"` → `None`; `" bob.smith+x@shop.co.uk "` → `"b***@shop.co.uk"`; and `build_contact_view` of a contact with `name=None`, `tags=()` → `name None`, `tags []` · `tests/test_lookup_crm_contact.py`
- **TP10** (R7, E5) CRM with `unavailable=True` and a known customer and store → raises `CrmLookupUnavailableError`, which is a `ValueError`, with `str(error) == CRM_UNAVAILABLE_MESSAGE` · `tests/test_lookup_crm_contact.py`
- **TP11** (R7, E6) `SlowCrmProvider` (sleeps 30 s) with `deadline_seconds=0.05` → raises `CrmLookupUnavailableError` in under 1 s of wall time; and `CRM_LOOKUP_DEADLINE_SECONDS < gateway.TOOL_TIMEOUT_SECONDS` · `tests/test_lookup_crm_contact.py`
- **TP12** (R8) with `caplog` at DEBUG, three runs for Alice — `InMemoryCrmProvider` success, `InMemoryCrmProvider(unavailable=True)`, `SlowCrmProvider` with `deadline_seconds=0.05` — leave no record (any logger) whose message or `__dict__` values contain `5550000001`, `alice@example.com` or `Alice Johnson`; records from logger `services.api_service.tools.lookup_crm_contact` are exactly two WARNINGs, each with `tenant_id` and `error_type` (`CrmUnavailableError`, `TimeoutError`) · `tests/test_lookup_crm_contact.py`
- **TP13** (R9) tool built with no provider, context settings `crm_provider="memory"` → `tool.crm_provider(context)` is an `InMemoryCrmProvider` and the same object on a second call · `tests/test_lookup_crm_contact.py`
- **TP14** (R12) Alice's contact only in `acme-store`; a globex context (store `globex-store`, its own customer with phone `+15550000001`) → `{"found": False, "contact": None}`; the acme context with the same provider → found · `tests/test_lookup_crm_contact.py`
- **TP15** (R3) Postgres gateway: `ToolGateway(database, ToolRegistry([LookupCrmContactTool(in_memory_crm)]), settings).run_tool_call(call_row, ToolCallRequest(id, "lookup_crm_contact", {}))` for a permitted test tenant → `json.loads(response["result"])["contact"]["email_masked"] == "a***@example.com"`; the `tool_invocations` row is `succeeded`; `outbox_events` holds `tool.succeeded` for that invocation · `tests/test_lookup_crm_contact.py`
- **TP16** (R7, E5) Postgres gateway with `unavailable=True` → response `{"toolCallId": id, "error": CRM_UNAVAILABLE_MESSAGE}`; row `failed` with `error_message == CRM_UNAVAILABLE_MESSAGE`; `tool.failed` payload `error == CRM_UNAVAILABLE_MESSAGE` · `tests/test_lookup_crm_contact.py`
- **TP17** (R7, E6) Postgres gateway with `SlowCrmProvider` and `deadline_seconds=0.05` → same answer, row and event as TP16 (not "Tool timed out"), and the call returns in under 2 s · `tests/test_lookup_crm_contact.py`
- **TP18** (R11, E10) Postgres gateway for a fresh tenant with no permission row and `FakeOutageCrmProvider` → response `{"toolCallId": id, "error": "not_authorized"}`; row `failed` with `not_authorized`; `tool.failed` payload `error == "not_authorized"` · `tests/test_lookup_crm_contact.py`
- **TP19** (R13, E9) Postgres gateway: the same provider tool-call id run twice for one tenant, with the in-memory contact's tags changed between runs → `second["toolCallId"] == first["toolCallId"]`, `json.loads(second["result"]) == json.loads(first["result"])` (JSONB reorders keys, so the strings may differ), the second result still has the old tags, and exactly one `tool_invocations` row for that id · `tests/test_lookup_crm_contact.py`
- **TP20** (R12) Postgres gateway, wrong tenant: tenant B's call, whose customer has the phone that tenant A's store knows in the CRM → `json.loads(response["result"]) == {"found": False, "contact": None}` · `tests/test_lookup_crm_contact.py`
- **TP21** (R10) inside a rolled-back transaction: create a fresh tenant, delete the `lookup_crm_contact` rows of the two demo ids, run the 021 SQL → among the two demo ids and the fresh tenant, exactly the two demo ids have a `lookup_crm_contact` row, both `allowed = true`; the fresh tenant has none (rows of other dev tenants are not counted) · `tests/test_crm_tool_permission_migration.py`
- **TP22** (R10, E12) inside a rolled-back transaction: delete globex's `lookup_crm_contact` row, upsert acme's to `allowed=false`, run the 021 SQL twice → no error, acme stays `false`, globex `true`, one row per tenant · `tests/test_crm_tool_permission_migration.py`

- **TP23** (R5, R12, E2) the fake database holds Alice's customer id only under globex, the context is acme with that `customer_id`, and the CRM is `FakeOutageCrmProvider` → `{"found": False, "contact": None}`, no exception · `tests/test_lookup_crm_contact.py`
- **TP24** (R14, E15) tool built with no provider and `Settings(crm_provider="bogus")`, known customer and store → raises `CrmLookupUnavailableError` with `str(error) == CRM_UNAVAILABLE_MESSAGE` (does not contain `bogus`), and the tool's WARNING has `error_type == "ValueError"` · `tests/test_lookup_crm_contact.py`
- **TP25** (R8) a local OpenTelemetry `TracerProvider` + `SimpleSpanProcessor(InMemorySpanExporter())` tracer put on `services.api_service.tools.lookup_crm_contact.tracer` via `monkeypatch.setattr` (no global change), as in specs/06 TP24: a found run and a not-found run for Alice produce `tool.lookup_crm_contact` spans with `tenant_id`, `crm.found` True / False, and no attribute value containing `5550000001`, `alice@example.com` or `Alice Johnson` · `tests/test_lookup_crm_contact.py`

- **TP26** (R8) CRM outage chained from PII-bearing error, local span exporter → fixed caller error; no phone/e-mail/name in span attributes, events or status · `tests/test_lookup_crm_contact.py`
- **TP27** (R13, E14) preexisting requested invocation, duplicate id and outage CRM → still-processing answer, one requested row, no new outbox events · `tests/test_lookup_crm_contact.py`
- **TP28** (R13) failed CRM invocation, provider recovers, duplicate id → original fixed error and one row · `tests/test_lookup_crm_contact.py`
- **TP29** (R3, E13) same tool reads before and after record_call_outcome → second read sees new last_outcome · `tests/test_lookup_crm_contact.py`
- **TP30** (R5) trusted phone None, empty or whitespace and outage CRM → not found without exception · `tests/test_lookup_crm_contact.py`

## Out of scope
- Enabling the tool in the stored demo agent configs or `scripts/seed_data.py`, and the simulator `crm_lookup` scenario, demo and integration checks — T17 (Q1).
- `CRM_BASE_URL` for the `api` container in `docker-compose.yml` — T17 (Q2).
- Looking up callers who have no `customers` row (by `calls.customer_phone`) — needs a query in `tools/repository.py` (Q3).
- The CRM provider itself and its HTTP mapping — T06. The post-call CRM write — T11.
- Moving gap G7 in `docs/ARCHITECTURE_REVIEW.md`, README tool lists, and bringing the nine-tool "Tool names" line of `docs/CONTRACTS.md:168` up to date in place (append-only this wave) — T17.
- Stripping `?phone=` from automatic httpx spans — T06 Q5, `shared/telemetry`.

## Open questions
- **Q1** The demo tenants' stored agent configs list nine tools (`scripts/seed_data.py:36-46`), so the seeded permission alone does not make the tool usable in the demo (`not_enabled_for_agent`). Who enables it? — default: T12 changes no stored config and not `scripts/seed_data.py` (unowned, versioned rows). T17 enables it for its demo through `PATCH /api/agent-configs/{id}` or a seed change — blocks: nothing in T12.
- **Q2** The compose `api` service has no `CRM_BASE_URL` (`docker-compose.yml:168-173`, only post-call sets it at `:307`), so the live tool reaches `localhost:8130` inside the container and reports CRM unavailable — default: T12 leaves `docker-compose.yml` alone (unowned). T17 adds `CRM_BASE_URL: http://commerce-mock:8130` to the `api` env — blocks: the live demo, not T12's tests.
- **Q3** Callers with no `customers` row could be looked up by `calls.customer_phone` — default: no; answer `found: false` like `lookup_commerce_customer`. A new tenant-scoped query belongs in `tools/repository.py`, not owned in wave 2 — blocks: nothing.
- **Q4** Report a CRM outage as `tool.failed` (chosen) or as `found: false` + message, like the commerce tools (`lookup_commerce_customer.py:47-48`)? — default: `tool.failed` through a `ValueError` subclass, with no gateway change — blocks: R7.
- **Q5** `tests/test_voice_tool_catalog.py` (existing, not in T12's file list) snapshots the catalog and fails once a tool is added — default: T12 appends the new entry to its snapshot; no other wave-2 task edits that file — blocks: R1, R2.
- **Q7** contracts.md says the phone "comes from the call row"; this spec reads `customers.phone_number` of the call row's `customer_id` (Q3 rejects `calls.customer_phone`) — default: the spec's reading; the feature lead rewords contracts.md to "phone = our customers row of the call's customer, in the call's tenant" — blocks: nothing.
- **Q6** The contact `name` is returned raw and so stored in `tool_invocations.result` and the `tool.succeeded` payload — default: accept, the same as `lookup_commerce_customer` today; masking tool results at rest is a separate change — blocks: nothing.

## Verification
Run from the worktree root with the main checkout's venv (`.claude/CLAUDE.md` § Verify, § Worktree setup). The worktree never runs `docker compose`. Migration 021 is applied, and the api container rebuilt, from the main checkout after merge (`docker compose run --rm migrate`, `docker compose up -d --build api`, `docker compose ps` healthy). `scripts/demo_call.py` for the CRM tool is T17's.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-12
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_lookup_crm_contact.py tests/test_crm_tool_permission_migration.py tests/test_voice_tool_catalog.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-12 <base-sha of the wave-2 integration branch (BASE: in decisions.md)>
```
