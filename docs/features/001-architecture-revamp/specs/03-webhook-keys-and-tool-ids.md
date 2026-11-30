# Spec 03 — Webhook keys and per-tenant tool ids

Feature: 001-architecture-revamp · Task: T03 · Tier: deep · P: P13, P16 · Depends: —

## Problem
The normalizer maps every call type that is not `inboundPhoneCall` (web calls, missing or unknown types) to `outbound` (`services/api_service/webhooks/normalizer.py:69`), and the inbox dedupe key embeds the raw provider timestamp (`:85-88`): a retry with a new timestamp passes the inbox, and messages without a timestamp collapse into one `…:None` key (F28). Separately, `tool_invocations.provider_tool_call_id` and `call_transfers.provider_tool_call_id` are unique across all tenants (`db/migrations/001_initial_schema.sql:124`, `009_transfers.sql:52`), so a second tenant reusing a provider tool-call id gets "still being processed" forever (`tools/gateway.py:107-112`) or a `RuntimeError` on transfer (`transfers/service.py:117-126`). When this task is done, only `outboundPhoneCall` means outbound, the dedupe key is built from message identity without the timestamp, and tool-call ids are unique per tenant.

## Requirements
- **R1** (P13) When `message.call.type` is `inboundPhoneCall` or `webCall`, the normalizer shall set `direction` to `inbound`; when it is `outboundPhoneCall`, it shall set `outbound`; a new call row then stores that direction and an inbound row gets `call.received`.
- **R2** (P13) If `message.call.type` is missing or not one of the three known types, then the normalizer shall set `direction` to `inbound` and log a warning with the raw type and the provider call id (no phone number); the warning repeats for every webhook of such a call because every webhook is normalized (`handlers.py:70`).
- **R3** (P13) When a `status-update` carries a non-empty string `status`, the normalizer shall build the dedupe key `"{call.id}:status-update:{status}"`, so the same status sent twice with different timestamps is one inbox row.
- **R4** (P13) When the message type is `assistant-request` or `end-of-call-report`, the normalizer shall build the dedupe key `"{call.id}:{type}"` (one per call).
- **R5** (P13) When the message is any other type (including `transfer-destination-request`), or a `status-update` whose `status` is missing, None or empty, the normalizer shall build the dedupe key `"{call.id}:{type}:sha256:{h}"`, where `h` is the first 32 hex characters of the SHA-256 of the message without its `timestamp` field, serialised as JSON with sorted keys, so distinct messages get distinct keys and a retry that only changes the timestamp gets the same key.
- **R6** (P13) The dedupe key shall never contain the provider `timestamp` value, and a message without `timestamp` shall get the same key as the same message with one.
- **R7** (P16) The database shall enforce `provider_tool_call_id` uniqueness per tenant on `tool_invocations` and `call_transfers` (`UNIQUE (tenant_id, provider_tool_call_id)`), with no remaining global uniqueness on that column.
- **R8** (P16) When two tenants send tool calls with the same provider tool-call id, the tool gateway shall store and run both, and each tenant shall receive its own result.
- **R9** (P16) If the same tenant sends the same provider tool-call id again, then `insert_tool_invocation` shall return None and the gateway shall answer with that tenant's stored result, without a second row.
- **R10** (P16) When two tenants request a transfer with the same provider tool-call id, `request_transfer` shall create one transfer per tenant; if the same tenant repeats it, then it shall return that tenant's existing transfer (`is_new=False`).
- **R11** (P16) Migration 016 shall be safe to apply to a database with existing rows: it destroys no data and its statements use `IF EXISTS` / `IF NOT EXISTS`, so applying its SQL twice is a no-op.

## Decisions
- Direction: `webCall` → `inbound`; missing/unknown → `inbound` with a warning. A stored call keeps its direction because the existing-call path never writes it (`call_resolver.py:29-36`). This deliberately widens the decisions.md OPEN default ("`inbound` when creating from `assistant-request`") to a new row created from any message type: a row is only created when the tenant came from the dialled tenant line (`tenant_resolver.py:80-111` step 3), i.e. a call into our assistant, so such a row also gets `call.received` (`call_resolver.py:78`) — source: decisions.md OPEN "Map of non-phone call types", P13; recorded in decisions.md.
- Dedupe key by message identity: `assistant-request` and `end-of-call-report` once per call; status-update adds a non-empty `status`; everything else hashes the message without `timestamp`. Vapi messages carry no message id (`docs/CONTRACTS.md:176-189`) and the simulator retries the identical body (`voice_simulator/webhook_client.py:43-51`) — source: F28 (`docs/ARCHITECTURE_REVIEW.md:393-395`), P13.
- `transfer-destination-request` uses the hash key, not once per call: a later request with different content after a failed or finished transfer still reaches `request_transfer` and can open a new transfer (`transfers/repository.py:77-83` only matches `requested`) — keeps today's behaviour for distinct requests — source: code; alternative in Q3.
- Migration 016 creates the tenant-scoped unique indexes first, then drops the global constraints (Postgres default names `tool_invocations_provider_tool_call_id_key`, `call_transfers_provider_tool_call_id_key` for the column `UNIQUE` in `001:124` / `009:52`); precedent `002_multi_tenancy.sql:135-139` — source: contracts.md DB row 016, `.claude/rules/migrations.md`.
- `insert_tool_invocation` uses `ON CONFLICT (tenant_id, provider_tool_call_id) DO NOTHING` — source: contracts.md DB row 016.
- `insert_transfer` keeps its target-less `ON CONFLICT DO NOTHING` (`transfers/repository.py:106`): a target would stop catching `idx_call_transfers_one_open` and turn the parallel-request race (`transfers/service.py:96-98`) into an exception — source: code; contracts.md row 016 says otherwise, Q1.
- The old non-unique index `idx_tool_invocations_tenant_provider_id` (`004_rag_tools.sql:85-86`) stays — source: `.claude/rules/migrations.md` (minimal migration).
- Postgres tests never commit: they share one pooled connection (JSON codecs from `Database`, `shared/database/connection.py:22-47`) inside an outer transaction that is rolled back; `SavepointDatabase` (a small class in each test file) hands the code under test that connection and turns `transaction()` into a savepoint. No outbox row is ever relayed, so live consumers create nothing to clean up, and 016 can be applied inside the test without touching the shared database — source: reviewer finding, `tools/gateway.py:89,162` (gateway reads through `self.database`).
- Test files are named after the module under test; the two entry-point files name the webhook path (`test_webhook_tool_calls.py`, `test_webhook_inbox_keys.py`) because `handlers.py` belongs to T01 this wave and one shared `test_webhook_handlers.py` would conflict at merge — source: `.claude/rules/tests.md`, workflow.md File ownership.

## Contracts
Dedupe key (caller: `webhooks/handlers.py:154,180,201` → `save_to_inbox`; table `inbox_events UNIQUE (provider, provider_event_key)`):
```python
# services/api_service/webhooks/normalizer.py
INBOUND_CALL_TYPE = "inboundPhoneCall"            # kept
ONCE_PER_CALL_TYPES = ("assistant-request", "end-of-call-report")
CALL_TYPE_DIRECTIONS = {"inboundPhoneCall": "inbound", "webCall": "inbound", "outboundPhoneCall": "outbound"}
# read_call_info(message).direction = CALL_TYPE_DIRECTIONS.get(type, "inbound")  (+ warning when type not in the map)
def build_dedupe_key(message: dict) -> str:
    # status-update, status a non-empty str -> f"{call_id}:status-update:{status}"
    # ONCE_PER_CALL_TYPES                   -> f"{call_id}:{type}"
    # anything else                         -> f"{call_id}:{type}:sha256:{digest[:32]}"
    #   digest = sha256(json.dumps({k: v for k, v in message.items() if k != "timestamp"},
    #                              sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
```
Tool keys `f"{call.id}:tool:{toolCall.id}"` and `call-event:{calls.id}:{event_type}` are unchanged.

DB — `db/migrations/016_tenant_scoped_tool_call_ids.sql` (new):
```sql
-- 016 - provider tool-call ids are unique per tenant, not across all tenants (P16)
CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_invocations_tenant_provider_tool_call_id
    ON tool_invocations (tenant_id, provider_tool_call_id);
ALTER TABLE tool_invocations DROP CONSTRAINT IF EXISTS tool_invocations_provider_tool_call_id_key;

CREATE UNIQUE INDEX IF NOT EXISTS uq_call_transfers_tenant_provider_tool_call_id
    ON call_transfers (tenant_id, provider_tool_call_id);      -- NULLs stay allowed (destination-request transfers)
ALTER TABLE call_transfers DROP CONSTRAINT IF EXISTS call_transfers_provider_tool_call_id_key;
```
Repository (callers: `tools/gateway.py` `_save_requested`, `transfers/service.py` `request_transfer`):
```python
# services/api_service/tools/repository.py — signature unchanged
async def insert_tool_invocation(connection, tenant_id, call_id, provider_tool_call_id, tool_name, arguments) -> Record | None
#   INSERT ... ON CONFLICT (tenant_id, provider_tool_call_id) DO NOTHING RETURNING id      (None = this tenant's duplicate)
# services/api_service/transfers/repository.py — SQL unchanged: ON CONFLICT DO NOTHING (tool-call key per tenant OR one open transfer per call)
```
`docs/CONTRACTS.md`:
```
Migrations table, new row after 015:
| 016_tenant_scoped_tool_call_ids.sql | 001 T03 | `tool_invocations` / `call_transfers`: `UNIQUE (tenant_id, provider_tool_call_id)` replaces the global UNIQUE |
Appended block "### Vapi webhook keys and call direction (001 T03)" — supersedes the `message.call.type` list (line 178) and
the "Dedupe key" line (line 189) of "Vapi webhook format":
  call.type inboundPhoneCall|webCall -> inbound; outboundPhoneCall -> outbound; missing/unknown -> inbound (logged).
  Dedupe key: status-update with a non-empty status `{call.id}:status-update:{status}`; assistant-request / end-of-call-report
  `{call.id}:{type}`; others (incl. transfer-destination-request) `{call.id}:{type}:sha256:<32 hex of the message without timestamp>`.
  Tool keys and call-event markers unchanged. provider_tool_call_id is unique per tenant.
```

## Changes
1. `docs/CONTRACTS.md` — add the 016 row to "Migrations (reserved numbers)" after the 015 row (on merge keep every task's row, in number order) and append the block "Vapi webhook keys and call direction (001 T03)" at the end of the file (Q4).
2. `db/migrations/016_tenant_scoped_tool_call_ids.sql` (new) — SQL from Contracts, header comment like `db/migrations/015_post_call_processing.sql`.
3. `services/api_service/tools/repository.py` — `insert_tool_invocation` conflict target `(tenant_id, provider_tool_call_id)`; docstring "duplicate for this tenant".
4. `services/api_service/transfers/repository.py` — `insert_transfer` docstring names the per-tenant tool-call key; SQL unchanged.
5. `services/api_service/webhooks/normalizer.py` — keep `INBOUND_CALL_TYPE`; add `CALL_TYPE_DIRECTIONS` and a warning via `get_logger(__name__)` for unknown/missing types (R1, R2); new `build_dedupe_key` with `hashlib` + `json` (R3-R6); `build_call_event_key` docstring no longer says the webhook key contains the timestamp.
6. `tests/test_webhook_normalizer.py` (new) — TP01-TP10, no Docker.
7. `tests/test_tool_repository.py` (new) — TP11-TP14, Postgres.
8. `tests/test_transfer_service.py` (new) — TP15-TP16, Postgres.
9. `tests/test_webhook_tool_calls.py` (new) — TP17, Postgres, through `VapiWebhookHandler`.
10. `tests/test_webhook_inbox_keys.py` (new) — TP18-TP20, Postgres, through `VapiWebhookHandler`.

## Edge cases
- **E1** `webCall` → `inbound`, stored on a new row with `call.received` (R1).
- **E2** Missing `call.type` or a new Vapi type → `inbound`, warning with raw type on each webhook (R2).
- **E3** Same status twice with different timestamps → one inbox row (R3).
- **E4** Messages without `timestamp` → keys differ by status / content, never `…:None` (R5, R6).
- **E5** Two transcript messages with different text → two inbox rows; the same transcript retried → one (R5).
- **E6** Two tenants, same provider tool-call id → both run, each gets its own result (R8).
- **E7** Same tenant, same id twice → stored answer, one row (R9).
- **E8** Transfer with the same tool-call id in two tenants → two transfers; repeat in one tenant → existing transfer (R10).
- **E9** Deploy window: a retry of a webhook first stored under the old key format is accepted once more. `call.started` / `call.ended` stay single (`call-event` markers), the report stays single (`call_reports UNIQUE (tenant_id, call_id)`), `ringing` is an idempotent UPDATE, `forwarding` is a no-op without an open transfer (`call_envelope.py:156-200`); a retried `transfer-destination-request` reuses the open transfer (`idx_call_transfers_one_open`), and only if that transfer already closed does it open a second transfer with `call.transfer_requested` (R3, R4, R5).
- **E10** Applying 016 to a populated database: no row lost; second application no error (R11).
- **E11** `status: ""` or `null` → hash key, not `"{id}:status-update:"` (R3, R5).
- **E12** Two different transfers in one call share the `forwarding` status key; after a forward the assistant has left the call, so a second forward is not expected (Q5).

## Test plan
TDD order: pure normalizer first, then repository/service, then the webhook entry point. Every Postgres test skips when Postgres is unreachable and commits nothing: it builds `Database(get_settings().database_url)`, takes one connection with `database.pool.acquire()` (so `jsonb` codecs are set), opens an outer transaction, runs `SET LOCAL lock_timeout = '3s'`, executes the SQL of `db/migrations/016_tenant_scoped_tool_call_ids.sql` (idempotent, R11; a `LockNotAvailableError` skips the test with the reason "dev database busy"), inserts its own rows, runs the code under test, and rolls back. Entry-point tests wrap that connection in `SavepointDatabase` (`transaction()` = nested `connection.transaction()`, `fetch`/`fetchrow`/`fetchval`/`execute` delegate) and pass it to `VapiWebhookHandler` and `ToolGateway(database, create_tool_registry(), settings)`. Rows marked *regression guard* pass on today's code and protect behaviour that must not change.
- **TP01** (R1, E1) `read_call_info` for `webCall` → `direction == "inbound"` · `tests/test_webhook_normalizer.py`
- **TP02** (R1) *regression guard* `inboundPhoneCall` → `inbound`; `outboundPhoneCall` → `outbound` · `tests/test_webhook_normalizer.py`
- **TP03** (R2, E2) missing `type` and `type: "someFutureCall"` → `inbound`, and a WARNING record (caplog) carries the raw type and provider call id and not the customer number `+15551234567` present in the message · `tests/test_webhook_normalizer.py`
- **TP04** (R3, E3) two `status-update` `in-progress` messages for one call with timestamps 1000 and 2000 → same key `"<id>:status-update:in-progress"` · `tests/test_webhook_normalizer.py`
- **TP05** (R3) *regression guard* `ringing` vs `ended` for one call → different keys; one status for two call ids → different keys · `tests/test_webhook_normalizer.py`
- **TP06** (R4) `assistant-request` and `end-of-call-report` each with two different timestamps → one key per type, equal to `"<id>:<type>"`; two `transfer-destination-request`s differing only in timestamp → same hash key, differing in another field → different keys · `tests/test_webhook_normalizer.py`
- **TP07** (R5, E5) two `transcript` messages with different `transcript` text → different keys; the same message with a different `timestamp` → same key; the same message with its dict keys in another order → same key · `tests/test_webhook_normalizer.py`
- **TP08** (R3, R5, R6, E4, E11) `status-update` messages without `timestamp` whose `status` is missing, `None` or `""` and whose `endedReason` differs → different keys, none contains `None` or ends with `"status-update:"` · `tests/test_webhook_normalizer.py`
- **TP09** (R6) for every message type above, the key does not contain `str(message["timestamp"])` (timestamp `1732000000123`) · `tests/test_webhook_normalizer.py`
- **TP10** (R6, E4) the same `transcript` message with and without a `timestamp` field → same key · `tests/test_webhook_normalizer.py`
- **TP11** (R7, R11, E10) after executing the 016 SQL twice: `pg_indexes` shows a unique index on `(tenant_id, provider_tool_call_id)` for both tables, no unique index or constraint covers `provider_tool_call_id` alone, and `count(*)` of both tables equals the count before · `tests/test_tool_repository.py`
- **TP12** (R7, R8, E6) `insert_tool_invocation` for demo tenants acme and globex with the same `provider_tool_call_id` (call_id None) → both return a row with different ids · `tests/test_tool_repository.py`
- **TP13** (R9, E7) `insert_tool_invocation` twice for acme with the same id → second returns None; exactly one acme row for that id · `tests/test_tool_repository.py`
- **TP14** (R8) wrong tenant: after acme's row is marked succeeded with result `{"tenant": "acme"}`, `get_tool_invocation_by_provider_id(SavepointDatabase, globex, id)` returns globex's own row (status `requested`, `result` None) · `tests/test_tool_repository.py`
- **TP15** (R10, E8) `request_transfer` for an acme call and a globex call (rows inserted in the transaction) with the same `provider_tool_call_id` → both `is_new=True`, two `call_transfers` rows with different `tenant_id`, each `destination_number` equal to `transfers.repository.get_default_destination(conn, tenant)["phone_number"]` · `tests/test_transfer_service.py`
- **TP16** (R10, E8) *regression guard* the same acme `request_transfer` repeated → `is_new=False`, same transfer id, still one acme row for that id · `tests/test_transfer_service.py`
- **TP17** (R8, R9, E6, E7) two throwaway tenants (own line, default config with `get_call_history` enabled, permission row allowed — inserted in the transaction) each send a `tool-calls` webhook through `VapiWebhookHandler.handle` with the same `toolCall.id` → both `results[0]` have `result` (no `error`), two `tool_invocations` rows each with its own tenant's `call_id`; repeating tenant A's webhook → `results[0]` equals A's first answer and A still has one row · `tests/test_webhook_tool_calls.py`
- **TP18** (R3, E3) two `status-update` `ringing` webhooks for one new call on a throwaway tenant line, timestamps 1000 and 2000 → one `inbox_events` row with `message_type='status-update'` for that provider call id (`raw_payload->'message'->'call'->>'id'`) · `tests/test_webhook_inbox_keys.py`
- **TP19** (R5, R6, E4, E5) two `transcript` webhooks without `timestamp` and with different `transcript` text for the same call → two `inbox_events` rows; a third identical to the first → still two · `tests/test_webhook_inbox_keys.py`
- **TP20** (R1, E1) a `status-update` `ringing` with `call.type: "webCall"` for a new call on a throwaway tenant line → the new `calls` row has `direction = 'inbound'` and exactly one `call.received` outbox row for it · `tests/test_webhook_inbox_keys.py`

- **TP21** (R3, R5) non-string statuses 1, True, [] use hash keys; content distinguishes messages and timestamp changes do not · `tests/test_webhook_normalizer.py`
- **TP22** (R2) non-string call types [], {} map inbound and warn without crashing · `tests/test_webhook_normalizer.py`
- **TP23** (R7) two same-tenant calls allow NULL transfer tool ids, while a second open transfer on one call is rejected · `tests/test_transfer_service.py`

## Out of scope
- `services/voice_simulator/webhook_client.py:5` docstring ("de-dupes by call id + type + timestamp") — not owned in wave 1; T17 owns simulator docs/scenarios.
- `services/api_service/transfers/service.py:74` docstring wording — not owned by T03; still true per tenant.
- `calls.provider_call_id` global uniqueness (`webhooks/repository.py:125`) — provider call ids are globally unique and resolve the tenant (`webhooks/repository.py:23-25`).
- The authorizer's NULL-config behaviour raised by spec 01 Q1.
- `docs/ARCHITECTURE_REVIEW.md` F28 status — T17.

## Open questions
- **Q1** contracts.md row 016 says the repository `ON CONFLICT` targets change to `(tenant_id, provider_tool_call_id)` for both tables; for `call_transfers` a target would stop catching the one-open-transfer index. — default: explicit target for `tool_invocations` only; `call_transfers` keeps target-less `ON CONFLICT DO NOTHING`; the feature lead amends contracts.md row 016 (this spec may not edit it) — blocks: nothing.
- **Q2** Code and migration must ship together in both directions: old code (`ON CONFLICT (provider_tool_call_id)`) fails once 016 is applied, and new code (`ON CONFLICT (tenant_id, provider_tool_call_id)`) fails on a database without 016 (`004_rag_tools.sql:85-86` is non-unique) — so an api or `demo_call.py` run from the worktree against the unmigrated dev database breaks tool calls. — default: keep the explicit target; tests apply 016 only inside rolled-back transactions; after merge `docker compose up -d --build api` runs the `migrate` service first (`docker-compose.yml:155-177`), so both land together. Alternative with no ordering risk: target-less `ON CONFLICT DO NOTHING` for `tool_invocations` too — blocks: nothing.
- **Q3** Should `transfer-destination-request` be once per call instead of hash-keyed? — default: hash key (keeps a later, different request able to open a new transfer after a failed one) — blocks: R5.
- **Q4** `docs/CONTRACTS.md:178` and `:189` stay stale under the append-only rule; who folds the superseding block in? — default: append-only block now; the feature lead names an owner for an in-place cleanup after wave 3 (T17 owns no CONTRACTS.md edits) — blocks: nothing.
- **Q5** Should the `forwarding` status key include the destination so two forwards in one call stay distinct? — default: no (E12) — blocks: nothing.
- **Q6** Hash length 32 hex chars (128 bits) — default: 32 — blocks: nothing.

## Verification
Run from the worktree root `.claude/worktrees/001-architecture-revamp-03` with the main checkout's venv.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-03
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_webhook_normalizer.py tests/test_tool_repository.py tests/test_transfer_service.py tests/test_webhook_tool_calls.py tests/test_webhook_inbox_keys.py tests/test_tenant_resolver.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-03 e71dc9bd72e7a9bc3449143923c7fff99fe753f6
# after merge, from the main checkout (compose runs the migrate service before api):
docker compose up -d --build api && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
