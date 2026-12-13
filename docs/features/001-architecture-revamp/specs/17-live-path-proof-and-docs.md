# Spec 17 — Live-path proof and docs

Feature: 001-architecture-revamp · Task: T17 · Tier: standard · P: P17 (proves P1-P16) · Depends: T01-T13 (base); T14, T15, T16 (confirmed before merge; T17 merges last)

## Problem
The demo proves transfer, campaign, commerce, isolation, recording, redials and billing (`scripts/demo_call.py:167-307`)
but none of the paths the revamp adds: config-first inbound, a hang-up without a report, a stuck `forwarding` call, the
in-call CRM read, two-phase notifications, the post-call follow-up events and the late report. The demo configs cannot
use the new CRM tool (`scripts/seed_data.py:36-46`, `:220-227` never updates an existing config) and the compose `api`
has no `CRM_BASE_URL` (`docker-compose.yml:168-186`). The docs still show 6 partial steps (5, 20, E10, A8, A9, A12; A7 and A10 "match" but describe the lock that G9 removes), 8 open gaps and 6 partly fixed
findings (`docs/ARCHITECTURE_REVIEW.md:579-651`, `:663-717`; `docs/architecture_insights.html:223-457`) and
`docs/CONTRACTS.md` keeps lines that the wave blocks superseded. When this task is done the demo and
`tests/integration/test_revamp_live_paths.py` exercise every new path against the running stack, and the review, the
workflow map, README §7 and CONTRACTS.md describe the code as merged, with the remaining real limits listed.

## Requirements
Simulator scenario
- **R1** (P17) The `scenario_for_reason` function shall return `crm_lookup` for a reason containing `crm` (any case),
  checked after the `no answer`, `transfer`/`human` and `ticket`/`complaint` rules and before the `order`/`delay` rule;
  every reason without `crm` keeps its current result.
- **R2** (P17) The `SCENARIO_CLASSES` table shall map `crm_lookup` to `CrmLookupScenario`, so `create_scenario("crm_lookup")`
  and `choose_scenario_name("crm_lookup", None)` select it.
- **R3** (P17) When `CrmLookupScenario.play` runs, the voice simulator shall send `status-update ringing`, `status-update
  in-progress`, exactly one `tool-calls` webhook for `lookup_crm_contact` with arguments `{}`, and end through
  `end_call(ended_reason="customer-ended-call", summary=...)` where the summary contains the session's `provider_call_id`.
- **R4** (P17) The `describe_crm_contact` function shall turn the tool result into the assistant's sentence: found with a
  name → greets by name (`contact` None or name None → "there") and names `last_outcome` when present; `found` not true
  → "I could not find you in our customer records."; `None` or a result with `error` → "I'm sorry, I could not reach our
  customer records right now." (exact sentences in Contracts).

Seed and compose
- **R5** (P17) The seed shall enable every tool of `shared.voice.tool_catalog.ALL_TOOL_NAMES` (which includes
  `lookup_crm_contact`) in both demo agent configs.
- **R6** (P17) When a tenant's seeded config already exists and its `enabled_tools` lacks any tool of the seed list, the
  seed shall send one `PUT /api/agent-configs/{id}` with `{"enabled_tools": <seed list>}` and continue with the returned
  config; when nothing is missing it shall send no `PUT`.
- **R7** (P17) If the `PUT` answers non-2xx, then the seed shall raise `httpx.HTTPStatusError` (the demo stops).
- **R8** (P17) The compose `api` service shall set `CRM_BASE_URL: http://commerce-mock:8130`.
- **R9** (P17) The compose `common-env` block shall pass `APP_ENV: ${APP_ENV:-local}` and `LLM_PROVIDER: ${LLM_PROVIDER:-fake}`.
- **R10** (P17) The compose `scheduler` service shall depend on `notification` with `condition: service_healthy`.

Demo helpers (pure)
- **R11** (P17) The `build_vapi_webhook_body` function shall return `{"message": {"type", "timestamp", "call": {"id",
  "type": "inboundPhoneCall", "customer": {"number"}, "phoneNumber": {"number"}, "metadata": {}}, **extra}}` exactly as in
  Contracts.
- **R12** (P17) The `missing_events` function shall return the required event types absent from a timeline's event types,
  in the order given; `count_events` shall count one type.
- **R13** (P17) The `voice_usage_rows` function shall return the `usage` rows of a call-details body whose `source_key`
  is `voice:<call id>`.
- **R14** (P17) The `mailpit_message_count` function shall return `messages_count` of a Mailpit search body, else the
  length of its `messages` list, else 0.
- **R15** (P17) The `tool_result_of` function shall return a tool invocation's `result` as a dict whether the API gives a
  dict or a JSON string, and `None` for anything else.

Demo checks (live stack)
- **R16** (P17, P1) When the demo's acme inbound simulator call is finished, the demo shall check that its
  `agent_config_id` equals the id of acme's active default config (`GET /api/agent-configs`, `is_default: true`). This is
  a live smoke check (it also passes on pre-revamp code with a warm cache); the proof of config-first order is T01's
  `tests/test_webhook_assistant_request.py` (Q10).
- **R17** (P17, P7) The demo shall schedule one acme call job with `CRM_LOOKUP_REASON` for Alice, count it in
  `acme_expected` (8 → 9), and check that the finished call has a `lookup_crm_contact` invocation with status `succeeded`
  whose result has `found: true`.
- **R18** (P17, P9) When the CRM call is finalized, the demo shall check within 60 s that its timeline contains
  `post_call.artifacts_requested`, `post_call.analysis_requested`, `post_call.crm_update_requested` and
  `call.post_processed`, and that the call's `crm_synced_at` is set.
- **R19** (P17, P6) When the CRM call is finalized, the demo shall check within 60 s that its e-mail notification row
  (`GET /api/notifications?limit=500`, filtered by `call_id` and `channel == "email"`) has status `sent`, then that a Mailpit search for the call's `provider_call_id` returns exactly 1 message, again after a
  5 s settle.
- **R20** (P17, P2) The demo shall drive one acme inbound call as Vapi (assistant-request, `in-progress` at t0, `ended`
  at t0 + 42 s, no report), find the call in `GET /api/calls?limit=500` by `provider_call_id`, wait for status `ended`,
  age the row, run `reconcile_calls`, and check: status `finalized`,
  `duration_seconds == 42`, `report_missing_at` set, exactly one voice usage row, exactly one `call.report.missing` and
  one `call.finalized` in the timeline.
- **R21** (P17, P2) When that call has `post_processed_at` set and its notification rows are settled, the demo shall send
  its late `end-of-call-report` (summary containing the provider call id, transcript, messages, `durationSeconds` 50) and
  poll each check with `wait_until(..., 60)`: `summary` equals the late summary, a `transcript` artifact exists, still one voice usage row,
  `duration_seconds` still 42, exactly one `call.finalized` and one `call.report.enriched`, and no new notification row
  for the call.
- **R22** (P17, P3) The demo shall drive one acme inbound call to `forwarding` (assistant-request, `in-progress`,
  `transfer-destination-request`, `status-update forwarding`), wait for status `forwarding`, age the row, run
  `reconcile_calls`, and check: status `failed`, `ended_reason == "missed_webhook_timeout"`, one `call.failed` and one
  `call.finalized` in the timeline.
- **R23** (P17, P2, P3) The `age_call` helper shall run the single UPDATE in Contracts (tenant, call and expected status
  in the WHERE) and return False when no row matched or when the database cannot be reached (`OSError`,
  `asyncpg.PostgresError`; the error type is printed), which fails that check without running reconcile.
- **R24** (P17) The `run_scheduler_job` helper shall POST `/jobs/{name}/run` with `get_settings().internal_api_token` and
  a 45 s timeout, retry a 409 after `POLL_EVERY_SECONDS` up to 3 attempts, return True only for 2xx with body
  `status == "succeeded"`, and return False for `status` `failed`, any other non-2xx, a timeout or a transport error; the
  driven checks run `reconcile_calls` at most `RECONCILE_RUNS_AT_MOST` (3) times while waiting (one run, then up to 20 s
  of status polling, per attempt).
- **R25** (P17) If a driven webhook answers non-2xx, or answers 2xx with a JSON body containing `error` (e.g.
  `transfer-destination-request` without a destination, `webhooks/live_lookup.py:90-91`), then the flow shall print
  `FAILED` with the status or error and stop without aging or reconciling.
- **R26** (P17) The demo shall keep every existing check and its order, schedule the R17 job in step 2, run the R16-R19
  checks in step 7 after the existing checks, run the R20-R22 flows as a new step 9 after billing, and exit 1 when any
  old or new check fails.

- **R39** (P17) If any wait of a driven flow (status `ended` / `forwarding` / `finalized` / `failed`, `post_processed_at`
  plus settled notification rows, each R21 check) exceeds `DRIVEN_WAIT_SECONDS` (60), then the flow shall print `FAILED`
  with the last seen status and stop without ageing, reconciling or sending the late report.

Integration tests
- **R27** (P17) The `tests/integration/test_revamp_live_paths.py` module shall be skipped (module-level `pytestmark`
  using `revamp_stack_is_running` from `scripts/demo_call.py`) when `GET {API_BASE_URL}/openapi.json` fails or its `AgentConfigOut` schema has no `llm_provider` property (stack down or
  built from pre-revamp code).
- **R28** (P17) The integration tests shall drive each live path of R16-R22 through the demo's functions and assert the
  observable results through the tenant API, Mailpit and the timeline, including a wrong-tenant read and a duplicate late
  report.

Docs
- **R29** (P17) `docs/ARCHITECTURE_REVIEW.md` §8 rows 5, 20, E10, A7, A8, A9, A10, A12 shall read status `matches` and
  cite the new code from Contracts; every cited path (`:line` stripped, resolved under `services/` unless it starts with
  `shared/` or `db/`) shall exist on the merged tree and every name cited next to it shall appear in that file.
- **R30** (P17) `docs/ARCHITECTURE_REVIEW.md` §8f gaps G2-G9 shall each read `FIXED (<task ids>)` with what is now true.
- **R31** (P17) `docs/ARCHITECTURE_REVIEW.md` §2a rows F3, F14, F18, F19, F24, F28 shall read `**fixed**` with the task,
  F22 shall drop "Stored objects are not deleted", and the §2 "Status today" counts shall equal the counts of the table.
- **R32** (P17) `docs/ARCHITECTURE_REVIEW.md` §9 rows S7, S16, S18 shall read `**Fixed:**` with the task.
- **R33** (P17) `docs/ARCHITECTURE_REVIEW.md` §6 shall drop the fixed items and list every remaining limit L1-L22 of
  Contracts plus the kept limits, each with its keyword.
- **R34** (P17) README §7 shall keep its heading number, drop the fixed items, and list the short limits of Contracts
  with a pointer to `docs/ARCHITECTURE_REVIEW.md` §6; the T08 checklist under §5 stays unchanged.
- **R35** (P17) `docs/architecture_insights.html` shall change only data: STEPS (no `partial`), GAPS (all `fixed`),
  FINDINGS (all `fixed`), AUDIT (S7, S16, S18 `fixed`), EVENTS (5 new rows, 2 producer changes), BOXES (after/note),
  the gaps KPI caption, and — only from a real run — one TEST_HISTORY milestone and the matching unit-test KPI literal.
- **R36** (P17) `docs/CONTRACTS.md` shall have each superseded line of Contracts rewritten or removed in place, with every
  appended task block kept.
- **R37** (P17) `shared/README.md` shall list `crm/`, `llm/` and `security/secret_guard.py`.
- **R38** (P17) Before T17 merges, the builder shall rebase onto the integration branch holding T14-T16 and the R29/R35
  file-and-name checks shall pass there, so the rows written from specs 14-16 match the merged code.

## Decisions
- Reconcile windows are reached by ageing `calls.updated_at` with one SQL UPDATE from the demo, then running
  `reconcile_calls` through the scheduler; no env override — the forwarding window is
  `max(IN_PROGRESS_TIMEOUT_MINUTES = 60, missed_webhook_minutes)` (`call_dispatcher/reconciliation.py:35`, `:184-186`, spec
  05 Decisions), at least an hour, and `report_grace_minutes` is whole minutes (spec 05); `AGE_MINUTES = 180` exceeds both
  defaults (E13, E17) — source: brief "fast path, do not invent
  settings", Q4.
- Driven calls use provider ids `demo-<uuid4>` that the simulator does not know, so T10's poll answers 404 →
  `unknown` → T05 behaviour (spec 10 R10, R11); the demo needs no simulator change to skip the report — source: spec 10.
- Call timestamps are set by message `timestamp` (ms): `call.started.started_at` and `call.ended.ended_at` come from it
  (`webhooks/call_envelope.py:163-187`), so a 42 s call is deterministic — source: notes.
- Driven calls start the late-report step only after `post_processed_at` is set, so T15's summary replacement (R4 of
  spec 15) is the path proven — source: decisions.md T15 Q3 answer.
- The CRM call is an outbound job for Alice (+15550000001, present in acme-store, `commerce_mock/store_data.py:56`)
  driven by reason keyword `crm`; the simulator reads the reason from the prompt — source: `scenarios/factory.py:40-79`.
- Mailpit uniqueness: the customer summary e-mail body contains the call summary
  (`post_call_processor/notification_templates.py:25-40`) and the crm_lookup summary contains the provider call id, so a
  Mailpit search for that id counts this call's mails only — source: notes.
- New demo values come from `get_settings()` (`database_url`, `vapi_webhook_secret`) or module constants, never
  `os.getenv`, because `.claude/scripts/repo-checks.sh` `settings-not-environ` fails added `os.getenv` lines in
  `scripts/` — source: repo-checks.sh.
- The seed list is `list(ALL_TOOL_NAMES)` from the catalog (one source of truth) and existing configs are updated by the
  existing `PUT` route — source: spec 12 Q1, `agent_configs/routes.py:78`.
- Compose: `CRM_BASE_URL` on `api` (spec 12 Q2), `APP_ENV` / `LLM_PROVIDER` passthrough with defaults equal to the
  Settings defaults (workflow.md W3), scheduler `depends_on: notification` (spec 09 Q1, "the lead may add"); no
  `NOTIFICATION_SERVICE_URL` line because the default already matches the compose host — source: workflow.md, spec 09.
- `shared/README.md` rows for `crm/`, `llm/`, `security/secret_guard.py` — source: hand-offs spec 02 Q4, spec 06 Out of
  scope, spec 07 Out of scope.
- `docs/CONTRACTS.md` superseded lines are fixed in place by T17 only, after all blocks are merged — source:
  decisions.md "T17 removes the superseded lines in place once all blocks are merged".
- Doc rows for T14-T16 are written from specs 14-16 and confirmed by R38 — source: workflow.md T17 row.
- HTML: only data arrays and the two KPI literals change; numbers (unit-test count, scheduler job count) are measured,
  never invented — source: brief; Q6.
- Integration tests act on the running stack like the demo and commit real rows to the dev database (unlike the
  rolled-back unit tests) — source: `tests/integration/test_stripe_mock.py:1-40` pattern; Q8.
- Doc tests parse text (no PyYAML: not in `requirements*.txt`).
- Every live helper takes an optional `http_client: httpx.Client | None = None` (else it opens its own with the stated
  timeout), so its failure branches are unit-tested with `httpx.MockTransport`; `revamp_stack_is_running` lives in
  `scripts/demo_call.py` so the unit suite tests it while the integration module imports it — source: spec review,
  `.claude/rules/tests.md` "no real network".
- The demo's internal token for new calls comes from `get_settings().internal_api_token` (reads `.env`), like the webhook
  secret; the existing `INTERNAL_API_TOKEN` line stays for the billing step — source: `shared/config.py:16,76`.

## Contracts
Simulator (`services/voice_simulator/scenarios/crm_lookup.py`, new; caller `scenarios/factory.py`):
```python
CRM_LOOKUP_TOOL = "lookup_crm_contact"
def describe_crm_contact(result: dict | None) -> str
#   None or "error" in result        -> "I'm sorry, I could not reach our customer records right now."
#   result.get("found") is not True  -> "I could not find you in our customer records."
#   found, contact.name, last_outcome -> "Thanks, {name}. I can see your account. Your last call was marked {last_outcome}."
#   found without last_outcome       -> "Thanks, {name}. I can see your account."
#   contact None or contact.name None -> {name} is "there"
class CrmLookupScenario(CallScenario):
    name = "crm_lookup"
    async def play(self, call_session, webhook_client) -> None
#   ringing, pause, add_talk_time(4), in-progress, first message, user asks "what do you have on file",
#   call_tool(..., "lookup_crm_contact", {}), assistant_says(describe_crm_contact(result)), goodbye,
#   end_call(ended_reason="customer-ended-call",
#            summary=f"The customer asked what we have on file; the assistant read the CRM contact. Reference {provider_call_id}.")
# factory.py: SCENARIO_CLASSES["crm_lookup"] = CrmLookupScenario; in scenario_for_reason, after the ticket/complaint
# rule:  if "crm" in reason: return "crm_lookup"   (docstring rule list updated)
```
Seed (`scripts/seed_data.py`):
```python
from shared.voice.tool_catalog import ALL_TOOL_NAMES
DEMO_TOOLS = list(ALL_TOOL_NAMES)          # replaces ALL_NINE_TOOLS in both seeds
def missing_tools(config: dict, wanted: list[str]) -> list[str]     # pure; order of `wanted`
def ensure_default_agent_config(client, config_body) -> dict
#   create_or_find by name; if missing_tools(config, config_body["enabled_tools"]):
#       PUT /agent-configs/{id} {"enabled_tools": config_body["enabled_tools"]}; raise_for_status; config = response.json()
#   then the existing activate step
```
Compose (`docker-compose.yml`):
```yaml
x-python-service: ... environment: &common-env
    APP_ENV: ${APP_ENV:-local}          # T02 guard: only local/test skip it
    LLM_PROVIDER: ${LLM_PROVIDER:-fake} # T07 post-call LLM client
api.environment:      CRM_BASE_URL: http://commerce-mock:8130
scheduler.depends_on: notification: {condition: service_healthy}
```
Demo (`scripts/demo_call.py`) — constants, pure helpers, live helpers:
```python
CRM_LOOKUP_REASON = "CRM lookup - read back what we have on file for this customer"
MAILPIT_URL = "http://localhost:8025"
DRIVEN_CALL_SECONDS = 42; LATE_REPORT_SECONDS = 50; AGE_MINUTES = 180; RECONCILE_RUNS_AT_MOST = 3; MAIL_SETTLE_SECONDS = 5
DRIVEN_WAIT_SECONDS = 60; SCHEDULER_TIMEOUT_SECONDS = 45
REQUIRED_POST_CALL_EVENTS = ("post_call.artifacts_requested", "post_call.analysis_requested",
                             "post_call.crm_update_requested", "call.post_processed")
def build_vapi_webhook_body(message_type: str, provider_call_id: str, customer_phone: str, tenant_line: str,
                            timestamp_ms: int, extra: dict | None = None) -> dict
#   {"message": {"type": message_type, "timestamp": timestamp_ms,
#                "call": {"id": provider_call_id, "type": "inboundPhoneCall", "customer": {"number": customer_phone},
#                         "phoneNumber": {"number": tenant_line}, "metadata": {}}, **(extra or {})}}
def event_types_of(timeline: list[dict]) -> list[str]
def missing_events(event_types: list[str], required: tuple[str, ...]) -> list[str]
def count_events(event_types: list[str], event_type: str) -> int
def voice_usage_rows(call_details: dict) -> list[dict]
def mailpit_message_count(search_body: dict) -> int
def tool_result_of(invocation: dict) -> dict | None
def revamp_stack_is_running(http_client: httpx.Client | None = None) -> bool
#   GET {API_BASE_URL}/openapi.json, timeout 3; True only for 200 and
#   "llm_provider" in components.schemas.AgentConfigOut.properties; httpx.HTTPError / bad JSON -> False
def send_vapi_webhook(body: dict, webhook_secret: str, http_client: httpx.Client | None = None) -> httpx.Response
#   POST {API_BASE_URL}/webhooks/vapi, X-Vapi-Secret, timeout 10
def webhook_failure(response: httpx.Response) -> str | None        # "HTTP <code>" | "<error text>" | None (R25)
def find_call_by_provider_id(api, provider_call_id: str) -> dict | None   # GET /calls?limit=500
def call_notifications(rows: list[dict], call_id: str, channel: str | None = None) -> list[dict]
def age_call(database_url: str, tenant_id: str, call_id: str, expected_status: str, minutes: int) -> bool
#   asyncio.run(asyncpg): UPDATE calls SET updated_at = now() - make_interval(mins => $4)
#                         WHERE tenant_id = $1 AND id = $2 AND status = $3 RETURNING id
#   OSError / asyncpg.PostgresError -> print "FAILED: ... <type>" and return False
def run_scheduler_job(job_name: str, http_client: httpx.Client | None = None) -> bool   # R24
def reconcile_until(api, call_id: str, wanted_status: str, http_client=None) -> dict | None   # <= RECONCILE_RUNS_AT_MOST runs
def drive_call_without_report(api, settings, customer_phone: str, http_client=None) -> dict | None   # finalized call details
def send_late_report(api, settings, call: dict, http_client=None) -> dict | None
def drive_stuck_forwarding_call(api, settings, customer_phone: str, http_client=None) -> dict | None
#   `api` is the tenant httpx.Client (tests pass one built on a MockTransport); `http_client` serves webhooks + scheduler
def check_config_first_inbound(api, calls, default_config_id) -> bool
def check_crm_lookup_call(api, calls) -> dict | None                # the CRM call when it passes
def check_post_call_follow_ups(api, call) -> bool
def check_two_phase_notification(api, call) -> bool
```
Driven message sequences (t0 = now_ms − 120 000; customer phones: Carol for R20/R21, Bob for R22):
```
R20: assistant-request @t0-5000 · status-update in-progress @t0 · status-update ended {endedReason:"customer-ended-call"} @t0+42000
R21: end-of-call-report {endedReason:"customer-ended-call", startedAt, endedAt (ISO, t0 / t0+50 s), durationSeconds:50,
     summary:"Late provider summary for {provider_call_id}", transcript:"AI: ...\nUser: ...",
     recordingUrl:null, messages:[{"role","message","time"} x2]}
R22: assistant-request · status-update in-progress · transfer-destination-request · status-update forwarding
```
Integration probe (`tests/integration/test_revamp_live_paths.py`):
```python
from scripts.demo_call import revamp_stack_is_running
pytestmark = pytest.mark.skipif(not revamp_stack_is_running(), reason="revamp stack is not running (docker compose up -d --build)")
```
Workflow map rows (same text in `ARCHITECTURE_REVIEW.md` §8 "Where" with `file:line` read on the merged tree, and in the
HTML STEPS `where` list as `path · name`; paths relative to `services/` unless `shared/` or `db/`):
```
5   ok  "Config loaded through the cache before the call row (gap G2 fixed, T01)" [G2]
    api_service/webhooks/handlers.py · _handle_assistant_request; api_service/webhooks/live_lookup.py · load_default_config;
    api_service/webhooks/call_resolver.py · get_or_create_call; shared/voice/assistant_builder.py · build_assistant
20  ok  "CRM read through CrmProvider (gap G7 fixed, T06/T12)" [G7]
    api_service/tools/lookup_crm_contact.py · LookupCrmContactTool; shared/crm/base.py · CrmProvider; shared/crm/factory.py · create_crm_provider
E10 ok  "Missing report finalized from call.ended facts; forwarding reconciled; late report enriches (G3, G4 fixed; T05/T10/T15)" [G3,G4]
    call_dispatcher/reconciliation.py · reconcile_calls; call_dispatcher/call_repository.py · mark_reports_missing;
    call_dispatcher/voice_providers/status_poll.py · poll_call_status; call_lifecycle/consumer.py · handle_call_report_missing;
    call_lifecycle/report_timeout.py · duration_from_ended_facts; post_call_processor/late_report.py · LateReportStep
A7  ok  "Own follow-up event and short transaction (gap G9 fixed, T11)" [G9]
    post_call_processor/finalized.py · handle_call_finalized; post_call_processor/artifacts/archive_step.py · ArtifactArchiveStep
A8  ok  "LLM analyzer selectable, keyword fallback (gap G8 fixed, T07/T14)" [G8]
    post_call_processor/analysis/llm_analyzer.py · LlmCallAnalyzer; post_call_processor/analysis/factory.py · create_call_analyzer;
    shared/llm/factory.py · create_llm_client
A9  ok  "Analysis in prepare(), outside the transaction (G8, G9 fixed; T11/T14)" [G8,G9]
    post_call_processor/processor.py · PostCallProcessor; post_call_processor/analysis/llm_analyzer.py · LlmCallAnalyzer
A10 ok  "CrmProvider called outside the transaction (G7, G9 fixed; T06/T11)" [G7,G9]
    post_call_processor/crm_update.py · CrmUpdateStep; shared/crm/mock_http_provider.py · MockHttpCrmProvider
A12 ok  "pending → sending → sent/failed outside the transaction (gap G6 fixed, T09)" [G6]
    notification_service/consumer.py · NotificationConsumer; notification_service/repository.py · claim_notification_for_sending;
    notification_service/stuck_sweep.py · StuckNotificationSweeper; db/migrations/019_notification_delivery_state.sql
```
Gap / finding / audit status (GAPS `status: "fixed"`, `fix` = what is now true; FINDINGS / AUDIT `status: "fixed"`):
```
G2 T01 · G3 T05+T10+T15 · G4 T05 · G5 T08 · G6 T09 · G7 T06+T11+T12 · G8 T07+T14 · G9 T04+T11
F3 T02 secret_guard · F14 T04 masked dead letters · F18 T16 recovery_resets cap · F19 T05+T10 poll + late report
F22 T13 objects deleted with rows · F24 T09 two-phase send · F28 T03 direction + dedupe key
S7 T11 follow-up events · S16 T08 provider fields · S18 T08 articles only
```
HTML EVENTS: add `["call.report.missing", ["call-dispatcher"], ["call-lifecycle"]]`, `["call.report.enriched",
["call-lifecycle"], ["post-call-processor"]]`, `["post_call.artifacts_requested", ["post-call-processor"],
["post-call-processor"]]`, `["post_call.analysis_requested", ...same]`, `["post_call.crm_update_requested", ...same]`;
`call.ended` producers `["api", "call-dispatcher"]`; `alert.raised` producers add `"notification"`.
HTML BOXES (after/note only): Agent Configuration (+m018 providers), Secure Tool Gateway (+`lookup_crm_contact.py`, m016,
m021), Commerce / CRM APIs (+`shared/crm/`), Webhook / Event Normalizer (note: dedupe key without timestamp), Event
Processing (+`voice_providers/status_poll.py`, m017, m022; note: provider poll, reset cap), Post-call processor (new file
list + m020; note: `call.finalized` DB-only, follow-up events), Notification Module (+`stuck_sweep.py`, m019; note:
two-phase send), Shared DB commit (note: `prepare()` before the transaction), Cloud Storage (note: retention deletes
objects), Application API (+`shared/security/secret_guard.py`), Cloud Scheduler (note: `<N> named jobs`, N =
`len(build_job_registry(settings))` on the merged tree).
HTML KPIs: gaps caption → "Gaps still open (G1–G9 are fixed)"; `TEST_HISTORY` gets `["Revamp", N]` and the unit-test
KPI literal becomes `"N"`, N = "passed" of the R38 unit run (Q6).

Remaining limits (§6 lists all with detail; README §7 lists those marked R; keyword = the test's marker):
```
L1  stale-cache window for a tenant's first default config; NULL row answers via default chain (T01 Q1)   kw "config_cache_seconds"
L2  local twins + migrate not guarded by the secret guard (T02 Q1)                                     R  kw "secret guard"
L3  dead-letter replay republishes masked payloads (T04 Q1)                                            R  kw "replay"
L4  redaction CARD_PATTERN corrupts UUIDs in audit payloads (T04 Q3)                                      kw "CARD_PATTERN"
L5  dead_letter_events.error_message stays raw (T04 Q4)                                                   kw "error_message"
L6  dispatcher-failed call with a late report stays billed 0; billed duration kept, drift metric (T05 Q2/Q3)  R  kw "late_report_duration_drift_seconds"
L7  dead-lettered call.report.missing needs manual replay (T05 Q6)                                        kw "report_missing_at"
L8  `?phone=` on automatic httpx client spans (T06 Q5)                                                 R  kw "?phone="
L9  Anthropic adapter never run against the real API (T07)                                            R  kw "Anthropic"
L10 SMTP thread keeps running after the timeout: recorded failed may still arrive / arrive twice (T09 Q6) R kw "SMTP"
L11 stuck `sending` rows become `unknown` and are never resent (T09 Q4)                                    kw "never resent"
L12 provider-ended call whose call.started was lost finalizes failed with duration 0 (T10 Q3)             kw "lost call.started"
L13 a provider that reports a call active forever keeps it open; simulator restart → 404 (T10 Q7)        R  kw "active forever"
L14 simulator status has no endedReason/endedAt; poll time used (T10 Q2)                                  kw "endedReason"
L15 prepare() has no base deadline; storage put_object has no explicit timeout; LLM 45 s stalls the loop (T04 Q7, T11 Q3, T14 Q4)  kw "put_object"
L16 CRM lookup only for callers with a customers row (T12 Q3)                                          R  kw "found: false"
L17 CRM contact name stored raw in tool_invocations.result (T12 Q6)                                       kw "tool_invocations.result"
L18 objects orphaned before T13, re-upload race, permanently failing rows use batch slots (T13 Q2/Q4/Q5) R  kw "orphan"
L19 LLM prompt masking misses formatted phones/names; prompt quality unmeasured; llm+fake labels every call (T14 Q1-Q3) R kw "mask_pii_text"
L20 dial give-up (DialFailureRecorder.record) emits call.failed unconditionally (T16 Q4)                  kw "DialFailureRecorder"
L21 slow (not crashed) dispatcher can dial a job recovery reset/failed; opposite lock order (T16 Q7)    R  kw "slow dispatcher"
L22 after a late report, CRM, sent e-mail/SMS and transcript.json keep the generated summary (T15 Q2)     kw "generated summary"
kept: cloud adapters on emulators; small embedding model; Twilio mock is ours; no SSO/password reset; minimal dashboard;
      event ordering per stream; Grafana start-up line.
removed (must be absent): "Missed-webhook reconciliation is timeout only", "but not the stored objects",
      "is unique globally", "Open review findings"; README: "it does not poll the provider",
      "Retention deletes artifact rows, not the stored objects", "is not reconciled at all".
```
`docs/CONTRACTS.md` in-place cleanup (locate by content; appended task blocks stay):
```
:17-18 service rows            -> call-lifecycle + call.report.missing / late report; post-call follow-up events
:81 call.ended producer        -> api or call-dispatcher (provider poll, same marker)
:96 call.post_processed        -> crm_update_requested replaces crm_updated (spec 11)
:112 alert.raised producers    -> + notification (stuck-sending sweep)
:205-209 Voice simulator API   -> scenario list + crm_lookup; GET /calls/{provider_call_id} (spec 10)
:122 call-lifecycle row        -> + call.report.missing (emits call.finalized, call.report.enriched)
post-call-processor row        -> + call.report.enriched, post_call.artifacts_requested / analysis_requested / crm_update_requested
:135 "`finalized` only after call.report.received" -> report OR call.report.missing (finalize from ended facts); late report enriches
:136 failed rule               -> + forwarding calls; dispatcher never writes an ended call
:153 Call analyzer row         -> + LlmCallAnalyzer (CALL_ANALYZER_PROVIDER=llm)
:154 CRM updater row           -> replaced by the CrmProvider row (shared/crm/)
:168 Tool names                -> ten names incl. lookup_crm_contact
:182 assistant-request row     -> config loaded (cache) before the call row; row stores its id
:189 Dedupe key                -> T03 keys (no timestamp)
:238 recover_stuck_jobs row    -> + recovery_resets, give-up at max_stuck_job_resets
:240 reconcile_calls row       -> provider poll; ended without report -> call.report.missing after report_grace_minutes; forwarding like in_progress
:244 retention_cleanup row     -> deletes the stored object, then the row
:277-280 A7-A10 rows           -> follow-up events, LlmCallAnalyzer, CrmProvider
:285 Settings line             -> CALL_ANALYZER_PROVIDER keyword | llm
```

## Changes
1. `services/voice_simulator/scenarios/crm_lookup.py` (new) — `describe_crm_contact` + `CrmLookupScenario`, modelled on `scenarios/order_status.py`.
2. `services/voice_simulator/scenarios/factory.py` — `SCENARIO_CLASSES` entry, `crm` rule in `scenario_for_reason`, docstrings.
3. `scripts/seed_data.py` — `DEMO_TOOLS` from the catalog, `missing_tools`, `PUT` in `ensure_default_agent_config`, docstring.
4. `docker-compose.yml` — R8-R10.
5. `scripts/demo_call.py` — constants, pure helpers, live helpers, checks R16-R22, step 9, docstring steps list.
6. `tests/integration/test_revamp_live_paths.py` (new) — probe + live rows, modelled on `tests/integration/test_stripe_mock.py`.
7. `docs/CONTRACTS.md` — in-place cleanup table above.
8. `docs/ARCHITECTURE_REVIEW.md` — §2 intro + §2a rows, §6, §8 rows, §8f, §9 rows.
9. `docs/architecture_insights.html` — data arrays and two KPI literals only.
10. `README.md` — §7 only.
11. `shared/README.md` — three table rows.
12. `tests/test_choose_scenario.py`, `tests/test_crm_lookup_scenario.py` (new), `tests/test_seed_data.py` (new),
    `tests/test_docker_compose.py` (new), `tests/test_demo_call.py` (new), `tests/test_architecture_insights_data.py` (new),
    `tests/test_architecture_review_doc.py` (new), `tests/test_contracts_doc.py` (new), `tests/test_readme.py`,
    `tests/test_shared_readme.py` (new) — the test plan.
13. `docs/CODEBASE_GUIDE.md`, `services/README.md`, `README.md` §2, `tests/README.md`, `services/commerce_mock/README.md`,
    `services/post_call_processor/README.md`, `services/post_call_processor/__init__.py` (docstring),
    `services/voice_simulator/webhook_client.py` (docstring), `services/scheduler/jobs/registry.py` (`recover_stuck_jobs`
    description), `services/call_dispatcher/metrics.py` (label comment), `.claude/skills/add-provider/SKILL.md` — stale
    text only, only after Q1 is confirmed.

## Edge cases
- **E1** Reason with both `crm` and `order` → `crm_lookup`; with `crm` and `transfer` → `transfer` (R1).
- **E2** CRM down: the tool answers `tool.failed`, the simulator gets `{"error": ...}` → fallback sentence; the demo CRM check fails with the invocation status printed (R4, R17).
- **E3** Seed run twice → the second run sends no `PUT` (R6).
- **E4** `PUT` 422/404 → `HTTPStatusError`, demo stops before calls (R7).
- **E5** Scheduler answers 409 while the cron run is active → retried (R24).
- **E6** Candidate deferred by T10's 25-poll cap or 20 s budget → reconcile re-run, at most 3 runs (R24).
- **E7** Row status moved before ageing (e.g. a report arrived) → `age_call` False → check FAILED, no reconcile (R23).
- **E8** Webhook 403 (unknown line) or 401 (secret mismatch between host `.env` and container) → FAILED, flow stops (R25).
- **E9** Mailpit unreachable → `httpx.HTTPError` caught in the check → FAILED; two mails for the id → FAILED (R19).
- **E10** Same late report posted twice (duplicate request) → still one `call.report.enriched`, one voice usage row (R28).
- **E11** globex reads acme's CRM call or driven call → 404 (R28).
- **E12** Stack down or built from old code → whole integration module skipped (R27).
- **E13** `REPORT_GRACE_MINUTES` set above 180 → R20 fails; the demo docstring and README §7 name `AGE_MINUTES` (R20).
- **E14** Notification rows of the driven call still `pending`/`sending` when the late report would be sent → wait until all are `sent`/`failed`/`unknown` before the snapshot (R21).
- **E15** An HTML array row that is not JSON-compatible → the data test fails; the builder fixes quoting only (R35).
- **E17** `MISSED_WEBHOOK_MINUTES` set above 180 → the forwarding window exceeds the ageing and R22 fails; same note (R22).
- **E18** acme's concurrency limit (10, `db/migrations/002_multi_tenancy.sql:28`) defers the CRM job past the wait → R17
  FAILED prints the job status from `GET /call-jobs` (R17).
- **E19** `transfer-destination-request` answers 200 `{"error": ...}` (no approved destination) → FAILED, no ageing (R25).
- **E20** A driven wait never reaches its status (e.g. an envelope webhook for an unresolved tenant answers 200 and is
  ignored) → FAILED after `DRIVEN_WAIT_SECONDS` with the last status (R39).
- **E21** Scheduler answers 200 `{"status": "failed"}` or times out → `run_scheduler_job` False (R24).
- **E22** Postgres unreachable from the host → `age_call` False, FAILED with the error type, exit 1 (R23).
- **E16** A cited path or name of a T14-T16 row absent after rebase → R29/R35 test fails until the row is corrected (R38).

## Test plan
TDD order: pure scenario and demo helpers, seed and compose, doc data, then the live integration rows.
- **TP01** (R1, E1) `scenario_for_reason("CRM lookup - read back ...")`, `"crm and order ORD-1"` → `crm_lookup`; `"Transfer, crm"` → `transfer` · `tests/test_choose_scenario.py`
- **TP02** (R1) every existing reason in the file's current tests keeps its result (existing rows unchanged and passing) · `tests/test_choose_scenario.py`
- **TP03** (R2) `create_scenario("crm_lookup")` is a `CrmLookupScenario`; `choose_scenario_name("crm_lookup", None) == "crm_lookup"` · `tests/test_choose_scenario.py`
- **TP04** (R4) `describe_crm_contact` for found+outcome, found without outcome, name None, contact None, `found: false`, `None`, `{"error": "x"}` → the Contracts sentences (five distinct texts) · `tests/test_crm_lookup_scenario.py`
- **TP05** (R3) `play` with a `FakeWebhookClient` that records messages and answers the tool with `{"found": true, ...}` → recorded types `status-update ringing`, `in-progress`, one `tool-calls` named `lookup_crm_contact` with `{}`, `ended`, `end-of-call-report` whose summary contains the session's provider id; transcript contains the found sentence · `tests/test_crm_lookup_scenario.py`
- **TP06** (R3, E2) same with the tool answering `None` → transcript contains the "could not reach" sentence and the call still ends with a report · `tests/test_crm_lookup_scenario.py`
- **TP07** (R5) both seed bodies' `enabled_tools` equal `list(ALL_TOOL_NAMES)` and contain `lookup_crm_contact` · `tests/test_seed_data.py`
- **TP08** (R6) `ensure_default_agent_config` against an in-process `FakeAgentConfigApi` (`httpx.MockTransport`) holding a default config with nine tools → the fake's stored config has all catalog tools and a new version; returned config equals it · `tests/test_seed_data.py`
- **TP09** (R6, E3) second call against the same fake → stored version unchanged (no update recorded in the fake's version history) · `tests/test_seed_data.py`
- **TP10** (R7, E4) fake answers 422 to the `PUT` → `httpx.HTTPStatusError`; fake config unchanged · `tests/test_seed_data.py`
- **TP11** (R6) `missing_tools({"enabled_tools": ["a"]}, ["a", "b", "c"]) == ["b", "c"]`; missing key → all wanted · `tests/test_seed_data.py`
- **TP12** (R8) the `api:` service block of `docker-compose.yml` contains `CRM_BASE_URL: http://commerce-mock:8130` · `tests/test_docker_compose.py`
- **TP13** (R9) the `common-env` block contains `APP_ENV: ${APP_ENV:-local}` and `LLM_PROVIDER: ${LLM_PROVIDER:-fake}` · `tests/test_docker_compose.py`
- **TP14** (R10) the `scheduler:` block's `depends_on` contains `notification:` with `condition: service_healthy` · `tests/test_docker_compose.py`
- **TP15** (R11) `build_vapi_webhook_body("status-update", "demo-1", "+1555", "+1556", 1000, {"status": "ended"})` equals the Contracts dict; `extra=None` adds nothing · `tests/test_demo_call.py`
- **TP16** (R12) `missing_events(["call.post_processed"], REQUIRED_POST_CALL_EVENTS)` → the three others in order; all present → `[]`; `count_events` counts duplicates · `tests/test_demo_call.py`
- **TP17** (R12) `event_types_of` on timeline rows (some without `event_type`) → only the present names, in order · `tests/test_demo_call.py`
- **TP18** (R13) `voice_usage_rows` keeps only `voice:<id>` rows of that call (tool rows and another call's voice row dropped); missing `usage` → `[]` · `tests/test_demo_call.py`
- **TP19** (R14) `mailpit_message_count({"messages_count": 1})` → 1; `{"messages": [{}, {}]}` → 2; `{}` → 0 · `tests/test_demo_call.py`
- **TP20** (R15) `tool_result_of` with dict, JSON string, invalid JSON string, None → dict, dict, None, None · `tests/test_demo_call.py`
- **TP21** (R24, E5, E21) `run_scheduler_job(http_client=<MockTransport client>)`: 409 then 200 `{"status":"succeeded"}` → True after 2 requests; 200 `{"status":"failed"}` → False; 500 → False; `httpx.ConnectError` and `httpx.ReadTimeout` → False; three 409s → False after 3 requests · `tests/test_demo_call.py`
- **TP22** (R25, E8) `drive_call_without_report` with a fake answering 403 to `assistant-request` → returns None; the fake server saw one request (no status-update, no scheduler run) · `tests/test_demo_call.py`
- **TP46** (R25, E19) `drive_stuck_forwarding_call` with a fake answering 200 `{"error": "no destination"}` to `transfer-destination-request` → None; no `status-update forwarding` and no scheduler request reached the fake; `webhook_failure` returns the error text · `tests/test_demo_call.py`
- **TP47** (R39, E20) `drive_call_without_report` with a fake API whose call stays `in_progress` and `DRIVEN_WAIT_SECONDS` patched to 0.1 → None, printed line contains `FAILED` and `in_progress`; the fake saw no scheduler request · `tests/test_demo_call.py`
- **TP48** (R24) `reconcile_until` with a fake scheduler answering `succeeded` and a fake API that never shows `finalized` (poll window patched short) → None after exactly `RECONCILE_RUNS_AT_MOST` scheduler requests · `tests/test_demo_call.py`
- **TP49** (R23, E22) `age_call` with a DSN to a closed local port → False (no exception) · `tests/test_demo_call.py`
- **TP50** (R16, R17, E18) `check_config_first_inbound` with a fake API whose inbound call has another config id → False; `check_crm_lookup_call` with the invocation `failed` → None and prints the status; with no CRM call (job deferred) → None and prints the job status · `tests/test_demo_call.py`
- **TP51** (R18) `check_post_call_follow_ups` with a fake timeline lacking `post_call.crm_update_requested` (wait patched short) → False; with `crm_synced_at` null → False · `tests/test_demo_call.py`
- **TP52** (R19, E9) `check_two_phase_notification` with Mailpit answering `messages_count: 2` → False; Mailpit transport error → False; notification row `sending` past the wait → False · `tests/test_demo_call.py`
- **TP53** (R19, R21) `call_notifications` keeps only rows of that `call_id` (and channel when given); `find_call_by_provider_id` returns the row with that `provider_call_id` or None · `tests/test_demo_call.py`
- **TP23** (R16, R26) live: simulator inbound call on the acme line finishes with `agent_config_id` == acme's `is_default` config id · `tests/integration/test_revamp_live_paths.py`
- **TP24** (R17, R5, R8) live: CRM reason job for Alice → finalized call with one `lookup_crm_contact` invocation `succeeded`, `tool_result_of(...)["found"] is True` · `tests/integration/test_revamp_live_paths.py`
- **TP25** (R17, E11) live: globex `GET /api/calls/{crm call id}` → 404 · `tests/integration/test_revamp_live_paths.py`
- **TP26** (R18) live: CRM call timeline has all `REQUIRED_POST_CALL_EVENTS`; call `crm_synced_at` not null · `tests/integration/test_revamp_live_paths.py`
- **TP27** (R19) live: CRM call e-mail notification `status == "sent"`; Mailpit search for its provider id count 1, still 1 after 5 s · `tests/integration/test_revamp_live_paths.py`
- **TP28** (R20, R23) live: driven call without report → `finalized`, duration 42, `report_missing_at` set, one voice usage row, one `call.report.missing`, one `call.finalized` · `tests/integration/test_revamp_live_paths.py`
- **TP29** (R21, E14) live: late report on that call → summary equals the late summary, `transcript` artifact present, one voice usage row, duration 42, one `call.finalized`, one `call.report.enriched`, notification ids unchanged · `tests/integration/test_revamp_live_paths.py`
- **TP30** (R28, E10) live: the same late-report body posted a second time → still one `call.report.enriched` and one voice usage row after 10 s (proves the webhook inbox dedupe; enrichment idempotency on redelivery is proven by spec 05 / spec 15 unit rows) · `tests/integration/test_revamp_live_paths.py`
- **TP31** (R22) live: driven forwarding call → `failed`, `ended_reason == "missed_webhook_timeout"`, one `call.failed`, one `call.finalized` · `tests/integration/test_revamp_live_paths.py`
- **TP32** (R23, E7) live: `age_call` with expected status `forwarding` on a finalized call → False and its `updated_at` unchanged · `tests/integration/test_revamp_live_paths.py`
- **TP33** (R27, E12) `revamp_stack_is_running(http_client=...)` with a MockTransport openapi body lacking `llm_provider` → False; with it → True; 500, non-JSON body, transport error → False · `tests/test_demo_call.py`
- **TP34** (R35) STEPS parsed from the HTML: no status `partial`; rows 5, 20, E10, A7-A10, A12 status `ok` with the Contracts gaps lists · `tests/test_architecture_insights_data.py`
- **TP35** (R35, R29, R38, E16) for those eight STEPS rows every `where` path exists (resolved under `services/` unless `shared/` or `db/`) and its name after ` · ` (part before `.` for `Class.method`) appears in the file; an entry without ` · ` only needs the path · `tests/test_architecture_insights_data.py`
- **TP36** (R35) GAPS all `fixed`; FINDINGS all `fixed`; AUDIT has no `open`; EVENTS contains the 5 new names, `call.ended` producers include `call-dispatcher`, `alert.raised` producers include `notification` · `tests/test_architecture_insights_data.py`
- **TP37** (R35, E15) every array (STEPS, EVENTS, BOXES, FINDINGS, AUDIT, GAPS, TEST_HISTORY) parses with the test's loader (text between `const NAME = [` and the `]` that precedes `.map(` or `;`, `//` comment lines dropped, trailing commas before `]` removed, then `json.loads`); Cloud Scheduler note number equals `len(build_job_registry(settings))`; with 7 TEST_HISTORY entries the unit-test KPI literal equals the last count, with 6 it is still `"579"` · `tests/test_architecture_insights_data.py`
- **TP38** (R29, R38) §8 rows 5, 20, E10, A7-A10, A12: status cell starts with `matches`; every backticked path in the Where cell exists (`:line` stripped, resolved under `services/` unless `shared/`/`db/`) and every backticked name that follows a path occurs in that file · `tests/test_architecture_review_doc.py`
- **TP39** (R30) §8f lines for G2-G9 each contain `FIXED (` and a `T` task id · `tests/test_architecture_review_doc.py`
- **TP40** (R31) §2a status cells of F3, F14, F18, F19, F24, F28 start with `**fixed**`; F22 row lacks "not deleted"; the "Status today" numbers equal the table counts · `tests/test_architecture_review_doc.py`
- **TP41** (R32) §9 rows S7, S16, S18 contain `**Fixed:**` · `tests/test_architecture_review_doc.py`
- **TP42** (R33) §6 contains every L1-L22 keyword and the kept items, and none of the removed sentences · `tests/test_architecture_review_doc.py`
- **TP43** (R34) README `## 7. Known limitations` contains the R-marked keywords and a link to `docs/ARCHITECTURE_REVIEW.md`, none of the removed README sentences; `### Manual Vapi test checklist` still present · `tests/test_readme.py`
- **TP44** (R36) CONTRACTS.md: `call.post_processed` row has `crm_update_requested` and no `crm_updated`; `call.ended` row names `call-dispatcher`; `alert.raised` row names `notification`; simulator API section lists `crm_lookup` and `GET /calls/{provider_call_id}`; no `| CRM updater |` row; `- Tool names:` line has `lookup_crm_contact`; `Dedupe key:` line has no `{timestamp}`; `reconcile_calls` row has `call.report.missing`; `recover_stuck_jobs` row has `max_stuck_job_resets`; `retention_cleanup` row mentions stored objects; `Call analyzer` row has `LlmCallAnalyzer`; call-lifecycle consumer row has `call.report.missing`; the appended T01-T16 block headings / row markers, hard-coded in the test as read on the merged tree after the R38 rebase, are all still present · `tests/test_contracts_doc.py`
- **TP45** (R37) `shared/README.md` table has rows starting with `` `crm/` ``, `` `llm/` `` and `` `security/secret_guard.py` `` · `tests/test_shared_readme.py`

- **TP54** (R1) CRM combined with `no answer`, `complaint`, legacy `no-answer` → no_answer, needs_ticket, crm_lookup respectively · `tests/test_choose_scenario.py`
- **TP55** (R6, R7) inactive config missing tools is updated before activation; rejected PUT leaves it inactive · `tests/test_seed_data.py`
- **TP56** (R21, R39) post-processing null or notification sending past bounded wait → None, FAILED with last status, no late report POST · `tests/test_demo_call.py`
- **TP57** (R17, R26) each new check failing independently makes main exit 1; CRM scheduled, old checks retain order, driven flows after billing · `tests/test_demo_call.py`

## Out of scope
- New product behaviour in any service (tracing hook for `?phone=`, replay of raw envelopes, redaction fixes, dial give-up
  change, slow-dispatcher guard, list-by-prefix orphan sweep) — listed as limits L1-L22 for follow-up features.
- Aligning the feature folder's `contracts.md` wording (rows 016, 019, 022, T12 phone wording) — feature lead.
- `shared/config.py:146` analyzer comment — Q3.
- The HTML render code and its static "What changed on this branch" list — Q9.
- Re-measuring the historical §5 / §7 verification tables of `ARCHITECTURE_REVIEW.md`.

## Open questions
- **Q1** Spec 11 Q4, 12, 15, 16 and 03 hand T17 stale text in files outside the W3 line (Changes 13) — default: T17 edits
  only that stale text after the feature lead appends a decisions.md line widening W3 (as for T15 Q1); without it the
  files stay and §6 gets a "Stale references" item naming them — blocks: Changes 13 only.
- **Q2** `tests/test_readme.py` is created by T08 (W1); T17 appends its README §7 rows there — default: yes, no W3 task
  edits it (one test file per module) — blocks: TP43.
- **Q3** Spec 14 Q5 `shared/config.py:146` comment lists only `keyword` — default: not edited (append-only hotspot);
  CONTRACTS cleanup of `:285` documents `llm` — blocks: nothing.
- **Q4** Reconcile timing: env overrides vs ageing rows — default: age `updated_at` by SQL (the forwarding window is a
  constant, not a setting); the demo needs Postgres on `localhost:5440` (`get_settings().database_url`) — blocks: R20-R23.
- **Q5** Mailpit search field — default: `messages_count` with fallback to `len(messages)` (R14); if Mailpit's search
  misses body text the check searches `to:<customer email>` and compares counts before/after — blocks: R19.
- **Q6** Unit-test count for TEST_HISTORY / KPI — default: N = "passed" of `pytest tests -q --ignore=tests/integration`
  in the worktree after the R38 rebase with the main stack's Postgres/Redis reachable; if they are not reachable, no
  milestone is added and the KPI literal stays (never an invented number) — blocks: R35 (that part only).
- **Q7** Late report `durationSeconds` 50 differs from the billed 42 on purpose (drift observed, billing kept, T05 R12) —
  default: keep, it proves "never re-billed" — blocks: nothing.
- **Q8** Integration tests commit rows to the dev database like the demo — default: accept; unique `demo-<uuid4>` provider
  ids keep runs apart — blocks: nothing.
- **Q10** A live check that fails on pre-revamp code for config-first would need a second active config within
  `config_cache_seconds`, changing the demo tenants' default — default: R16 stays a smoke check; P1 is proven by T01's
  unit tests — blocks: nothing.
- **Q9** The HTML's static "What changed on this branch" list is render code — default: unchanged — blocks: nothing.

## Verification
Worktree `.claude/worktrees/001-architecture-revamp-17`, run from its root with the main checkout's venv; the worktree
never runs `docker compose` (the integration module skips there unless the main stack already runs revamp code).
```
PY=/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python
# Quick
$PY -m ruff check services shared scripts tests
$PY scripts/check_repository_structure.py
$PY -m pytest tests/test_choose_scenario.py tests/test_crm_lookup_scenario.py tests/test_seed_data.py \
  tests/test_docker_compose.py tests/test_demo_call.py tests/test_architecture_insights_data.py \
  tests/test_architecture_review_doc.py tests/test_contracts_doc.py tests/test_readme.py tests/test_shared_readme.py -q
bash .claude/scripts/repo-checks.sh . "$(git merge-base HEAD feat/workflow-alignment)"   # prints OK
# R38: rebase onto the integration branch with T14-T16 merged, rerun the doc tests, take N (Q6)
$PY -m pytest tests -q --ignore=tests/integration
# Full
$PY scripts/verify_repository.py --coverage
```
After merge, in the main checkout (compose belongs to it):
```
docker compose up -d --build
docker compose ps                                   # every healthchecked service healthy
.venv/bin/python scripts/demo_call.py               # exit 0, every new check "ok"
.venv/bin/python -m pytest tests/integration/test_revamp_live_paths.py -q   # passes, not skipped
```
Report each command as pass / fail (first error) / not run (why).
