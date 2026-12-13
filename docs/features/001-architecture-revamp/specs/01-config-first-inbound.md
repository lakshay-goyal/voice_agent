# Spec 01 — Config-first inbound

Feature: 001-architecture-revamp · Task: T01 · Tier: deep · P: P1 · Depends: —

## Problem
On `assistant-request` the call row and `call.received` are committed first (`services/api_service/webhooks/handlers.py:149-160`) and the config is loaded afterwards (`:163`). The row's `agent_config_id` comes from a direct DB read (`webhooks/call_resolver.py:54-55`), while the assistant sent to Vapi comes from the TTL cache (`webhooks/live_lookup.py:42-56`), so for up to `config_cache_seconds` the tool authorizer (which reads the row's config, `tools/repository.py:104-127`) and the assistant can disagree (G2). When this task is done the config is loaded once before the write transaction (and re-read after the commit only when a concurrent request stored a different id), its id is stored on the new call row (NULL for the built-in fallback), and the answer always follows the call row's stored value.

## Requirements
- **R1** (P1) When an `assistant-request` arrives, the webhook handler shall resolve the tenant and load the agent config before it opens the transaction that writes the inbox row, the `calls` row and `call.received`.
- **R2** (P1) When the handler creates a new call from an `assistant-request`, `get_or_create_call` shall store the id of the config loaded in R1 as `calls.agent_config_id`, and NULL when that config is the built-in fallback; it shall not read the DB default a second time.
- **R3** (P1) The webhook handler shall build the assistant it returns from the call row's stored value: a stored id → that config read by `(tenant_id, id)`; a stored NULL → the tenant's default chain (cache → DB when no cache → fallback), which is how the authorizer reads NULL (`tools/repository.py:104-127`).
- **R4** (P1) While the call row already exists when the tenant is resolved (duplicate `assistant-request`), the handler shall keep the stored `agent_config_id` unchanged and choose the config from that row before the transaction (R3), with no second read after the commit.
- **R5** (P1) When the insert of a new call loses to a concurrent request (the row returned by `get_or_create_call` holds a value different from the config loaded in R1, NULL included), the handler shall re-choose the config from that row after the commit by the R3 rule.
- **R6** (P1) If the tenant cannot be resolved, then the handler shall raise `UnknownTenantError` (route answers 403) without calling any agent-config read and without writing an inbox row, a `calls` row or an event.
- **R7** (P1) If loading the agent config before the transaction raises (default read or by-id read), then the handler shall let the error propagate and shall write no inbox row, no `calls` row and no `call.received` event.
- **R8** (P1) If the post-commit re-read of R5 raises, then the handler shall let the error propagate (the committed rows stay), and a retried `assistant-request` shall take the R4 path and answer from the stored config without writing a second `calls` row or `call.received`.
- **R9** (P1) While no `AgentConfigCache` is wired (`agent_config_cache=None`), the handler shall read configs from the database (default and by id) and store the DB default's id on a new row.
- **R10** (P1) When another webhook type (`tool-calls`, `transfer-destination-request`, `status-update`, `end-of-call-report`) creates a call, `get_or_create_call` shall keep today's behaviour and store the tenant's DB default config id.
- **R11** (P1) If the stored `agent_config_id` cannot be read for the call's tenant (no row, or the row belongs to another tenant), then the handler shall answer from the tenant's default chain (as the authorizer does for an id with no row, `tools/repository.py:111-127`), leave the call row unchanged, and log one warning whose extra fields are exactly `tenant_id` and `agent_config_id`.
- **R12** (P1) The handler shall read every agent config with the tenant id resolved from trusted data, so a call of one tenant never stores another tenant's config id and is never answered with another tenant's config.

## Decisions
- Resolve the tenant outside the write transaction on `self.database` (read-only queries), then load the config, then open the write transaction — a cache miss borrows a pooled connection, and holding the transaction's connection while borrowing a second can exhaust the pool; `resolve_tenant` only uses `fetchrow`/`fetchval` — source: `tenant_resolver.py:80-111`, `shared/database/connection.py:67-74`, contracts.md "config read once (cache) before the transaction".
- "Cache miss → DB default" is the cache's own miss path (`agent_configs/cache.py:57-58`); a cached "no default" (None) gives the fallback and a NULL id without an extra DB read — keeps the cache's deliberate negative caching — source: `agent_configs/cache.py:14-15`, contracts.md "NULL for the built-in fallback".
- `get_or_create_call` gets an optional `agent_config: dict | None = None`; None keeps the DB default lookup so the other three webhook paths are untouched — source: `handlers.py:130,182,211`, R10.
- A stored value on an existing row is never rewritten; the answer follows the row — source: P1 "the call row's `agent_config_id` is the id of the exact config sent to Vapi", task brief "existing-call path must keep its stored id".
- A stored NULL or unreadable id is answered from the tenant's default chain, mirroring the authorizer (`tools/repository.py:104-127`: NULL / missing id → tenant DB default → all tools when none). For new rows contracts.md's "NULL = built-in fallback" holds exactly; for pre-existing NULL rows and R11 rows the answer can be a real default — accepted exceptions, recorded as Q1 — source: code.
- Postgres tests run inside a rolled-back transaction (savepoints for the handler's own transactions) and create a throwaway tenant, line and configs instead of relying on demo configs, which come from `scripts/seed_data.py`; only config A is `is_default=true` because of `idx_agent_configs_one_default_per_tenant` (`003_agent_configs_campaigns.sql:62-63`) — source: those files.

## Contracts
HTTP — unchanged shapes, new order (Vapi / voice-simulator → api):
```
POST /webhooks/vapi   {"message": {"type": "assistant-request", "call": {...}}}
200 {"assistant": build_assistant(<config chosen from calls.agent_config_id by the R3 rule>)}
403 {"detail": "Unknown phone number"}      # unknown line: no config read, nothing written
Order: 4 resolve tenant (read-only) → 5 load config → 6 inbox + calls row → 7 call.received (same tx) → 8 answer
```
Call resolver (caller: `handlers.py`, all four webhook paths):
```python
# services/api_service/webhooks/call_resolver.py
async def get_or_create_call(
    connection: asyncpg.Connection,
    resolution: TenantResolution,
    call_info: ProviderCallInfo,
    source_service: str,
    agent_config: dict | None = None,   # NEW
) -> dict
# existing row          -> returned as today (provider id linked when empty); agent_config ignored
# new row, agent_config -> calls.agent_config_id = agent_config.get("id")   (None for FALLBACK_AGENT_CONFIG)
# new row, None         -> calls.agent_config_id = DB default id (today's behaviour)
```
Live lookup (caller: `handlers.py`; reads `AgentConfigCache.get_default_config` / `.get_config`, `agent_configs.repository.get_default_agent_config` / `.get_agent_config`):
```python
# services/api_service/webhooks/live_lookup.py
class LiveLookupHandler:
    async def load_default_config(self, connection, tenant_id: UUID) -> dict              # unchanged
    async def load_config_by_id(self, connection, tenant_id: UUID,
                                agent_config_id: UUID) -> dict | None                  # NEW: cache.get_config, else repository.get_agent_config; None = not this tenant's
    async def load_config_for_call(self, connection, tenant_id: UUID,
                                   call: dict | None) -> dict                          # NEW: R3 rule; no call / NULL id -> load_default_config;
                                                                                       #      id -> load_config_by_id, None -> warning (R11) + load_default_config
```
Handler flow (`handlers.py` `_handle_assistant_request`):
```python
resolution = await self._resolve_tenant(self.database, call_info, "assistant-request")
if resolution is None:
    raise UnknownTenantError("Unknown phone number")
agent_config = await self.live_lookup.load_config_for_call(self.database, resolution.tenant_id, resolution.existing_call)
async with self.database.transaction() as conn:
    await self._save_to_inbox(conn, normalizer.build_dedupe_key(message), "assistant-request", body, resolution)
    call = await get_or_create_call(conn, resolution, call_info, self.settings.service_name, agent_config=agent_config)
    customer_name = await self.live_lookup.find_customer_name(conn, resolution.tenant_id, call, call_info)
if resolution.existing_call is None and _as_text(call.get("agent_config_id")) != _as_text(agent_config.get("id")):
    agent_config = await self.live_lookup.load_config_for_call(self.database, resolution.tenant_id, call)   # R5 (race loser)
return {"assistant": build_assistant(agent_config, ...)}
```
`docs/CONTRACTS.md` — appended block (append-only; it states that it supersedes the `assistant-request` row at `docs/CONTRACTS.md:182`):
```
### assistant-request order (001 T01) — supersedes the assistant-request row of "Vapi webhook format"
Tenant resolved (read-only) → config loaded once (cache; DB when no cache; built-in fallback) → one transaction: inbox + calls row
(new row: `agent_config_id` = id of that config, NULL for the fallback) + `call.received` → `{"assistant": ...}` built from the
call row's stored value: an id → that config; NULL or an id this tenant cannot read → the tenant's default chain (as the tool
authorizer reads it). Existing rows keep their stored value. Unknown line → 403, nothing read or written.
```

## Changes
1. `docs/CONTRACTS.md` — append the block "assistant-request order (001 T01)" from Contracts at the end of the file (no migration to reserve).
2. `services/api_service/webhooks/live_lookup.py` — add `load_config_by_id` and `load_config_for_call` (R3, R11, R12) next to `load_default_config`; warning with `extra={"tenant_id", "agent_config_id"}` only; update the `__init__` comment (:34) to say the cache must offer `get_default_config(tenant_id)` and `get_config(tenant_id, agent_config_id)`; module docstring states the new order. Reference: `load_default_config` :42-56.
3. `services/api_service/webhooks/call_resolver.py` — add `agent_config: dict | None = None` to `get_or_create_call` and pass it to `_create_call`; `_create_call` uses `agent_config.get("id")` when given, else today's `get_default_agent_config` read (R2, R10). Docstring updated.
4. `services/api_service/webhooks/handlers.py` — rewrite `_handle_assistant_request` to the flow in Contracts with a small `_as_text(value) -> str | None` helper (R1, R3-R9); module docstring lines 13-15 updated to "resolve tenant, load config, then inbox + call row". Other three paths unchanged.
5. `tests/test_webhook_live_lookup.py` (new) — TP01-TP07, no Docker.
6. `tests/test_webhook_assistant_request.py` (new) — TP08-TP21, Postgres (rolled back, nothing committed), skips when unreachable.

## Edge cases
- **E1** Duplicate `assistant-request` after the cached default changed → same row, stored id kept, answer from the stored config (R4).
- **E2** Two concurrent requests for one new call that loaded different configs (B vs A, or fallback vs B) → one row; the loser re-chooses from the winner's row (R5).
- **E3** Cache holds "no default" (None) → fallback assistant, `agent_config_id` NULL (R2).
- **E4** Config read raises before the transaction (DB unreachable on a cache miss) → error propagates, nothing written (R7).
- **E5** Post-commit re-read raises → 500, rows kept, Vapi's retry is answered from the stored config (R8).
- **E6** Unknown line → 403, no config read, no rows (R6).
- **E7** Existing row whose stored id belongs to another tenant or no longer exists → tenant's default chain, row untouched, one warning (R11, R12).
- **E8** Existing row with stored NULL → tenant's default chain (R3; see Q1).
- **E9** No cache wired (tests, scripts) → DB reads (R9).
- **E10** Call created first by `tool-calls` / `status-update` → DB default id, as today (R10).

## Test plan
TDD order: pure logic first, then the handler with Postgres. One row = one test. Postgres tests skip when Postgres is unreachable and commit nothing: each builds `Database(get_settings().database_url)`, takes one connection with `database.pool.acquire()` (so `jsonb` codecs are set), opens an outer transaction that is rolled back at the end, and passes the handler a `SavepointDatabase` (small class in the test: `transaction()` = nested `connection.transaction()`, `fetch`/`fetchrow`/`fetchval`/`execute` delegate to the connection). No outbox row is ever relayed, so live consumers create nothing to clean up. Inside that transaction each test inserts a throwaway tenant (unique `slug`), its own line (`+1999` + 7 random digits, provider id `t01-line-<uuid>`), `tenant_tool_permissions` rows allowing `get_call_history` and `search_knowledge_base`, and two configs: A (`is_default=true`, `enabled_tools=["get_call_history","search_knowledge_base"]`) and B (`is_default=false`, `enabled_tools=["get_call_history"]`); provider call ids are `t01-<uuid>`. `FakeConfigCache` is a small class in the test answering `get_default_config` / `get_config` from per-tenant dicts, with switches to raise, and an optional `on_read` coroutine run inside a read. Races are made deterministic with `on_read`: during the request's pre-transaction config read it inserts the "winner" `calls` row for the same provider call id on the test connection, so the request resolves as new and then loses the insert. Inbox rows are found by `raw_payload->'message'->'call'->>'id'` (T03 changes the key format). Rows marked *regression guard* pass on today's code and protect behaviour that must not change.
- **TP01** (R9) `LiveLookupHandler` without cache, fake database returning A for the tenant → `load_config_for_call(db, tenant, None)` returns A · `tests/test_webhook_live_lookup.py`
- **TP02** (R2, E3) cache answers None for the default → `load_config_for_call(..., None)` returns the fallback config with `id` None · `tests/test_webhook_live_lookup.py`
- **TP03** (R3, R4) call with stored id B while the cached default is A → returns B · `tests/test_webhook_live_lookup.py`
- **TP04** (R11, R12, E7) call `{"agent_config_id": <other tenant's id>, "customer_phone": "+15551234567"}` and `get_config` answering None for this tenant → returns A; exactly one WARNING record (caplog) whose `tenant_id` and `agent_config_id` attributes are set and whose message and attributes do not contain `+15551234567` · `tests/test_webhook_live_lookup.py`
- **TP05** (R3, E8) call with stored id None → returns the default chain result A · `tests/test_webhook_live_lookup.py`
- **TP06** (R7) cache `get_default_config` raises `RuntimeError` → `load_config_for_call(..., None)` raises it · `tests/test_webhook_live_lookup.py`
- **TP07** (R7) cache `get_config` raises `RuntimeError` for a call with stored id B → `load_config_for_call` raises it · `tests/test_webhook_live_lookup.py`
- **TP08** (R1, R2, R3) cache default B, DB default A → response `assistant.name` == B's name and tool names == `["get_call_history"]`; `calls.agent_config_id` == B; `ToolAuthorizer(database).authorize(tenant, row.agent_config_id, "search_knowledge_base")` is denied with `not_enabled_for_agent` and `"get_call_history"` is allowed · `tests/test_webhook_assistant_request.py`
- **TP09** (R2, E3) cache answers None → `assistant.name` == "Default Support Agent" and `calls.agent_config_id IS NULL` · `tests/test_webhook_assistant_request.py`
- **TP10** (R4, E1) first request with cache default B, then default switched to A and the same webhook sent again → one `calls` row, `agent_config_id` still B, second `assistant.name` == B's name · `tests/test_webhook_assistant_request.py`
- **TP11** (R5, E2) cache default B whose `on_read` inserts the winner row with `agent_config_id` = A → `calls` has one row for the provider call id holding A, and the response `assistant.name` == A's name (loser re-chose from the row) · `tests/test_webhook_assistant_request.py`
- **TP12** (R5, E2) cache default B whose `on_read` inserts the winner row with `agent_config_id` NULL → one row holding NULL; the response name equals the tenant's default-chain result after `on_read` (`on_read` runs on the first read only; later default reads answer A, so the answer is A) · `tests/test_webhook_assistant_request.py`
- **TP13** (R6, E6) `assistant-request` on an unregistered `+1999…` line with a `FakeConfigCache` whose methods raise `AssertionError` → `handle()` raises `UnknownTenantError` (not `AssertionError`); no `inbox_events` and no `calls` row for that provider call id · `tests/test_webhook_assistant_request.py`
- **TP14** (R7, E4) cache `get_default_config` raising `RuntimeError` → `handle()` raises; no `inbox_events` row, no `calls` row, no `call.received` outbox row for that provider call id · `tests/test_webhook_assistant_request.py`
- **TP15** (R7, E4) existing call with stored id B and `get_config` raising → `handle()` raises; the call's inbox row count for `assistant-request` and its `call.received` count are unchanged · `tests/test_webhook_assistant_request.py`
- **TP16** (R8, E5) TP11's setup with `get_config` raising → `handle()` raises after the winner row and the loser's inbox row exist; then the same webhook is sent again with `get_config` working → answer name == A's name, still one `calls` row and no `call.received` outbox row written by the retry · `tests/test_webhook_assistant_request.py`
- **TP17** (R9, E9) *regression guard* handler with `agent_config_cache=None` → `calls.agent_config_id` == A, `assistant.name` == A's name · `tests/test_webhook_assistant_request.py`
- **TP18** (R10, E10) *regression guard* `status-update` `ringing` for a new provider call id on the tenant line, cache default B → new row's `agent_config_id` == A · `tests/test_webhook_assistant_request.py`
- **TP19** (R11, R12, E7) a second throwaway tenant's existing call whose `agent_config_id` is the first tenant's B, then an `assistant-request` for it on the second tenant's line → `assistant.name` != B's name, row's `agent_config_id` unchanged, one WARNING record with that `agent_config_id` (caplog) · `tests/test_webhook_assistant_request.py`
- **TP20** (R12) requests on both throwaway tenants' lines with each tenant's own cached default → each new row's `agent_config_id` belongs to a config with the row's `tenant_id` · `tests/test_webhook_assistant_request.py`
- **TP21** (R1, R2) *regression guard* a new inbound row from a cached config gets exactly one `call.received` outbox row (count by `call_id`) · `tests/test_webhook_assistant_request.py`

- **TP22** (R3, R9) no cache, existing call with nondefault B and DB default A → answer B, stored id unchanged · `tests/test_webhook_assistant_request.py`
- **TP23** (R5) cached fallback preloaded, interleaved winner stores B → answer B, one call row, no loser-created `call.received` · `tests/test_webhook_assistant_request.py`
- **TP24** (R9, R11, R12) no cache, foreign stored config id → tenant default, stored id unchanged, one warning · `tests/test_webhook_assistant_request.py`

## Out of scope
- The authorizer's own reading of NULL (`tools/repository.py:104-127`) — file owned by T03 in wave 1; see Q1.
- Dedupe key format for `assistant-request` — T03 (`normalizer.py`).
- Live-path demo proof of config-first inbound — T17 (`scripts/demo_call.py`).
- `docs/ARCHITECTURE_REVIEW.md` G2 status and `docs/architecture_insights.html` step 5 — T17.
- Outbound calls: the dispatcher builds the assistant itself (`call_dispatcher/eligibility_repository.py:93-100`); unchanged.

## Open questions
- **Q1** What does a stored NULL mean when answering? contracts.md: "NULL for the built-in fallback"; the authorizer reads NULL as the tenant's DB default (`tools/repository.py:104-127`). — default: new rows store NULL only when the fallback was sent (contracts.md holds); answering an existing NULL row (or an unreadable id, R11) uses the tenant's default chain so the answer matches the authorizer; residual mismatch only while the cache is stale about a tenant's first default; T17 lists it in `ARCHITECTURE_REVIEW.md` — blocks: R3, R11.
- **Q2** Fill an existing row's NULL id when a real default is available? — default: no; the existing-call path never writes `agent_config_id` (new SQL would go in `webhooks/repository.py`, not owned by T01) — blocks: nothing.
- **Q3** Answer the fallback assistant instead of an error when the config read fails, so the caller hears something? — default: propagate (today a failed load at `handlers.py:163` also errors) — blocks: R7, R8.
- **Q4** `docs/CONTRACTS.md:182` (assistant-request row) becomes inaccurate; editing it breaks the append-only rule for this wave. — default: append-only block that says it supersedes that row; a later docs pass may fold it in — blocks: nothing.

## Verification
Run from the worktree root `.claude/worktrees/001-architecture-revamp-01` with the main checkout's venv.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-01
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_webhook_live_lookup.py tests/test_webhook_assistant_request.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-01 e71dc9bd72e7a9bc3449143923c7fff99fe753f6
# after merge, from the main checkout (live path changed):
docker compose up -d --build api && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
