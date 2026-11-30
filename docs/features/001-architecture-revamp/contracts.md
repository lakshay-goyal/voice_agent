# Contracts — 001-architecture-revamp

Every seam this feature crosses, today vs after, both sides named. Exact shapes are final in each spec's Contracts
section; names below are fixed so parallel specs agree. Task ids refer to `workflow.md`.

## HTTP / RPC

- **Vapi `assistant-request` → `POST /webhooks/vapi`** (T01). Auth: shared webhook secret. Request/response unchanged
  (`{"assistant": {...}}`). Today the call row is committed before the config is read. After: config read once (cache)
  before the transaction; `calls.agent_config_id` = id of the config in the response (NULL for the built-in fallback).
  Errors unchanged: unknown line → 403.
- **Voice simulator `GET /calls/{provider_call_id}`** (T10, new). Caller: `SimulatorVoiceProvider.get_call_status`.
  Response `200 {id, status, endedReason|null, startedAt|null, endedAt|null, metadata}`; unknown id → `404`.
  Status values: `queued|ringing|in-progress|forwarding|ended`.
- **Vapi `GET /call/{id}`** (T10, existing Vapi API). Caller: `VapiVoiceProvider.get_call_status`, timeout ≤ 10 s.
- **Notification worker `POST /jobs/sweep-stuck-notifications`** (T09, new, `require_internal_token`). Caller: scheduler
  `HttpTriggerJob` registered in `services/scheduler/jobs/registry.py`. Response `{"repaired": int}`.
- **Commerce-mock CRM routes** (T06, existing, unchanged): `GET /stores/{store_id}/customers?phone=` (404 = no contact),
  `GET /stores/{store_id}/call-outcomes?phone=` (fills `CrmContact.last_outcome`, skipped after a 404),
  `PUT /stores/{store_id}/call-outcomes/{call_id}` with `Idempotency-Key`.
- **Live tool `lookup_crm_contact`** (T12, new) via the existing `tool-calls` webhook. Arguments `{}` (phone = the call's
  customer's phone in the same tenant, never from arguments; no customer → `found: false`). Result `{"found": bool, "contact": {name, email_masked, tags, last_outcome}|null}`.
  Denied → existing `tool.failed not_authorized` path. CRM outage / 6 s deadline → `tool.failed` with a fixed message.

## Events (outbox → Redis stream `domain-events`)

| Event | Producer | Consumers | Payload (beyond envelope) | Idempotency | Task |
|---|---|---|---|---|---|
| `call.report.missing` (new) | call-dispatcher `reconcile_calls` | call-lifecycle | `{reason: "report_timeout", ended_at, started_at, ended_reason, call_job_id}` | once per call (marker, see DB) | T05 |
| `call.report.enriched` (new) | call-lifecycle (report after final status) | post-call-processor (T15) | `{call_report_id, previous_status, summary_present: bool, recording_present: bool}` | once per `call_reports` row | T05 / T15 |
| `call.failed` (existing) | call-dispatcher reconcile | call-lifecycle | unchanged; now also for `forwarding` calls | unchanged | T05 |
| `call.ended` (existing) | api; call-dispatcher when the provider poll says ended (T10) | call-lifecycle | unchanged shape; `source_service` tells who; simulator gives null reason/time | dispatcher inserts the same marker `call-event:<id>:call.ended` in `inbox_events` in the same transaction | T10 |
| `call.failed` (existing) | call-dispatcher `recover_stuck_jobs` at the reset cap, only when `fail_undialed_call` changed a queued/ringing call | call-lifecycle | unchanged | `RETURNING` guard | T16 |
| `call_job.failed` (existing) | call-dispatcher recovery | task-queue | adds `resets: int`; `will_retry: false` once the cap is hit | unchanged | T16 |
| `post_call.artifacts_requested` (new) | post-call-processor (`call.finalized`, `call.report.enriched`; only when something is left to archive) | post-call-processor | `{recording_url|null, has_transcript: bool}` | artifacts unique `(call_id, kind)` | T11 / T15 |
| `post_call.analysis_requested` (new) | post-call-processor (`call.finalized`) | post-call-processor | `{outcome, ended_reason, provider_summary|null}` | `calls.post_processed_at` | T11 |
| `post_call.crm_update_requested` (new) | post-call-processor (analysis handler) | post-call-processor | `{customer_id, intent, resolution_status, summary}` | CRM `Idempotency-Key: crm:<call_id>` | T11 |
| `call.post_processed` (existing) | post-call-processor | — | `crm_updated` replaced by `crm_update_requested: bool` | unchanged | T11 |

Every new event has `tenant_id` and `call_id`; follow-ups use `event.create_follow_up(...)`. Constants go in
`shared/events/event_types.py`; rows in `docs/CONTRACTS.md` "Domain events" and "Who consumes what".

## Shared consumer interface (T04)

```python
class BaseEventConsumer:
    async def prepare(self, event: DomainEvent) -> Any:          # NEW. Default: return None.
        """Runs with NO open transaction and NO row lock, before the processed_events claim.
        Only called when processed_events has no row for (consumer_name, event_id).
        Must be idempotent (it may run again on redelivery). May do network I/O.
        Raising follows the normal retry -> dead-letter path."""
    async def handle_prepared(self, event, connection, prepared: Any) -> None:  # NEW. Default: await self.handle_event(event, connection)
    async def handle_event(self, event, connection) -> None       # unchanged
```
Importers after: `notification_service/consumer.py` (T09), `post_call_processor/consumer.py` (T11, T14, T15).
Dead letters (T04): `dead_letter_events.envelope` has its `payload` (and raw fallback) passed through `redact_secrets` + `mask_pii`
in `base_consumer._dead_letter` and `outbox_relay` `insert_dead_letter`; envelope header fields (`event_id`, `tenant_id`, `call_id`,
`correlation_id`, ...) and hyphenated UUIDs stay raw so replay keeps ids (plain `mask_pii` corrupts UUIDs). Replay republishes masked payloads (T04 Q1).

## Shared provider interfaces

- **`shared/crm/`** (T06, new; replaces `post_call_processor/crm/` in T11):
  ```python
  class CrmUnavailableError(Exception): ...
  @dataclass(frozen=True) class CrmContact: external_id: str; name: str|None; email: str|None; tags: tuple[str, ...]; last_outcome: str|None
  @dataclass(frozen=True) class CallOutcomeRecord: call_id: str; customer_phone: str; intent: str; resolution_status: str; summary: str
  class CrmProvider(ABC):
      async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None
      async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool
  def create_crm_provider(settings) -> CrmProvider   # crm_provider: mock_http | memory | disabled
  ```
- **`shared/llm/`** (T07, new):
  ```python
  class LlmUnavailableError(Exception): ...
  class LlmResponseError(Exception): ...          # reply not valid against the requested schema
  class LlmClient(ABC):
      async def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict
  def create_llm_client(settings) -> LlmClient    # llm_provider: fake | anthropic  (default fake)
  ```
  Settings: `llm_provider="fake"`, `llm_model="claude-haiku-5-5"`, `llm_api_key=""`, `llm_base_url="https://api.anthropic.com"`, `llm_timeout_seconds=15.0`.
- **`VoiceProvider.get_call_status(provider_call_id) -> ProviderCallStatus | None`** (T10, new abstract method;
  `ProviderCallStatus(provider_call_id, status, ended_reason, started_at, ended_at)`; `None` = provider does not know the call;
  raises `VoiceProviderUnavailableError` on timeout/5xx).
- **`CallAnalyzer`** (T14): new `LlmCallAnalyzer(llm_client, fallback=None)` (None = keyword rules); `call_analyzer_provider`
  accepts `keyword | llm`.
- **`build_assistant`** (T08): signature unchanged; reads `agent_config["llm_provider"]` (default `openai`) and
  `agent_config["voice_provider"]` (default `vapi`).
- **Secret guard** (T02, new `shared/security/secret_guard.py`): `find_insecure_secrets(settings) -> list[str]` (field names
  only, never values) and `ensure_secure_settings(settings)` raising `InsecureSettingsError` when `app_env` is not `local` or `test`.
  Settings: `app_env: str = "local"`. Called by `run_worker` and `api_service` start-up.

## DB (new files only; numbers reserved in `docs/CONTRACTS.md` "Migrations" by each task)

| Migration | Task | Content |
|---|---|---|
| `016_tenant_scoped_tool_call_ids.sql` | T03 | `tool_invocations`: drop global UNIQUE on `provider_tool_call_id`, add `UNIQUE (tenant_id, provider_tool_call_id)`; same for `call_transfers.provider_tool_call_id`. `insert_tool_invocation` `ON CONFLICT` target becomes `(tenant_id, provider_tool_call_id)`; the `call_transfers` insert keeps a target-less `ON CONFLICT DO NOTHING` because it must also catch the one-open-transfer-per-call index (`transfers/service.py:96-98`) |
| `017_report_timeouts.sql` | T05 | `calls.report_missing_at TIMESTAMPTZ NULL` (dispatcher's once-per-call marker for `call.report.missing`); partial index `(tenant_id, status, updated_at) WHERE status IN ('ended','forwarding')` |
| `018_agent_config_providers.sql` | T08 | `agent_configs.llm_provider TEXT NOT NULL DEFAULT 'openai'`, `voice_provider TEXT NOT NULL DEFAULT 'vapi'`; same nullable columns on `agent_config_versions` |
| `019_notification_delivery_state.sql` | T09 | `notifications.status` gains `sending` and `unknown`; `notifications.sending_started_at TIMESTAMPTZ NULL`; CHECK on `status IN ('pending','sending','sent','failed','unknown')`; index `(tenant_id, status, sending_started_at)` |
| `020_post_call_progress.sql` | T11 | `calls.crm_synced_at TIMESTAMPTZ NULL` (CRM handler's done marker) |
| `021_crm_tool_permission.sql` | T12 | seed `tenant_tool_permissions (tenant, 'lookup_crm_contact', true)` for the two demo tenants, `ON CONFLICT DO NOTHING` |
| `022_call_job_recovery_resets.sql` | T16 | `call_jobs.recovery_resets INT NOT NULL DEFAULT 0 CHECK (recovery_resets >= 0)`; incremented by the recovery path, never cleared |

## Settings (`shared/config.py`, each task appends its own commented block)

- T02 `app_env`. T05 `report_grace_minutes: int = 10` (replaces the use of `missed_webhook_minutes` for `ended` calls).
- T07 `llm_*` (above). T09 `notification_sending_timeout_minutes: int = 10`. T10 `provider_status_poll_enabled: bool = True`.
- T16 `max_stuck_job_resets: int = 3`. T09 `notification_service_url: str = "http://notification:8080"` (scheduler trigger target). T06 reuses `crm_provider`, `crm_base_url`.
