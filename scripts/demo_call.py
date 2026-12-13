"""
End-to-end demo of the whole architecture, with TWO tenants.

What it does (all services must be running: docker compose up -d --build):
  1. seed both tenants (acme + globex) through the tenant-authenticated API
  2. acme:   3 outbound calls, 1 inbound call, 1 transfer, 1 CRM lookup
  3. acme:   a campaign (bulk outbound) for 2 customers
  4. acme:   a commerce webhook "order delayed" -> workflow engine -> call job -> call
  5. globex: 1 outbound call + 1 inbound call on globex's own phone line
  6. wait until every call is finalized / failed
  7. checks: transfer recorded, campaign launched, commerce call made,
     tenant isolation (globex cannot read acme's call), call recording copied into storage,
     the no-answer job redialed twice (redials run AFTER the main wait, so they are checked separately)
  8. billing: close the current period through the scheduler -> invoice + payment
  9. missing report -> finalize from facts, late report -> enrich without rebilling,
     stuck forwarding -> fail through the reconciler

The driven checks need host Postgres access and AGE_MINUTES (180) greater than
REPORT_GRACE_MINUTES and max(60, MISSED_WEBHOOK_MINUTES). They age only their own
tenant-scoped demo call, never sleep through an hour-long reconciliation window.

Run with:  .venv/bin/python scripts/demo_call.py
Exit code 1 means a step did not finish within the time limit or a check failed.
"""

import asyncio
import json
import os
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.seed_data import ACME_API_KEY, API_BASE_URL, GLOBEX_API_KEY, seed_everything  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.tenancy import DEFAULT_TENANT_ID  # noqa: E402

SIMULATOR_URL = os.getenv("SIMULATOR_URL", "http://localhost:8100")
COMMERCE_MOCK_URL = os.getenv("COMMERCE_MOCK_URL", "http://localhost:8130")
SCHEDULER_URL = os.getenv("SCHEDULER_URL", "http://localhost:8120")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "change-me-internal-token")

ACME_LINE = "+15550000001"  # the phone number customers dial to reach acme
GLOBEX_LINE = "+15550000002"  # ... and globex

POLL_EVERY_SECONDS = 2
WAIT_AT_MOST_SECONDS = 120
FINISHED_STATUSES = {"finalized", "failed"}

# One call job per acme customer; the reason also tells the simulator which scenario to play.
ACME_CALL_REASONS = [
    "Follow up on refund request",
    "Customer complaint, open a ticket",
    "Reminder call - no answer test",
]
TRANSFER_REASON = "Billing dispute - customer wants a human, transfer the call"
NO_ANSWER_REASON = "Reminder call - no answer test"  # the simulator plays "no answer" -> redials
EXPECTED_REDIAL_NUMBERS = (1, 2)  # MAX_NO_ANSWER_REDIALS = 2
FINISHED_JOB_STATUSES = {"completed", "failed", "blocked"}
CRM_LOOKUP_REASON = "CRM lookup - read back my contact"
DRIVEN_CALL_SECONDS = 42
LATE_REPORT_SECONDS = 50
AGE_MINUTES = 180
RECONCILE_RUNS_AT_MOST = 3
MAIL_SETTLE_SECONDS = 5
DRIVEN_WAIT_SECONDS = 60
SCHEDULER_TIMEOUT_SECONDS = 45
MAILPIT_URL = "http://localhost:8025"
REQUIRED_POST_CALL_EVENTS = (
    "post_call.artifacts_requested",
    "post_call.analysis_requested",
    "post_call.crm_update_requested",
    "call.post_processed",
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def as_list(response_json) -> list[dict]:
    """List endpoints may return a plain list or {"items": [...]}; accept both."""
    if isinstance(response_json, list):
        return response_json
    if isinstance(response_json, dict):
        for key in ("items", "results", "data", "calls", "notifications", "events"):
            if isinstance(response_json.get(key), list):
                return response_json[key]
    return []


def tenant_client(api_key: str) -> httpx.Client:
    return httpx.Client(base_url=f"{API_BASE_URL}/api", headers={"X-Api-Key": api_key}, timeout=15.0)


def get_all_call_ids(api: httpx.Client) -> set[str]:
    return {call["id"] for call in as_list(api.get("/calls", params={"limit": 500}).json())}


def schedule_call(api: httpx.Client, customer: dict, agent_config_id: str, reason: str) -> None:
    response = api.post(
        "/call-jobs",
        json={"customer_id": customer["id"], "agent_config_id": agent_config_id, "reason": reason},
    )
    response.raise_for_status()
    print(f"  scheduled call job for {customer.get('full_name')}: {reason}")


def trigger_inbound_call(customer_phone: str, tenant_line: str) -> None:
    response = httpx.post(
        f"{SIMULATOR_URL}/simulate/inbound",
        json={"customer_phone": customer_phone, "to_phone_number": tenant_line},
        timeout=10.0,
    )
    response.raise_for_status()
    print(f"  inbound call to {tenant_line} -> provider id {response.json()['id']}")


def create_campaign(api: httpx.Client, customers: list[dict]) -> dict:
    response = api.post(
        "/campaigns",
        json={
            "name": f"Holiday sale {int(time.time())}",
            "reason": "Holiday sale announcement",
            "customer_ids": [customer["id"] for customer in customers],
        },
    )
    response.raise_for_status()
    campaign = response.json()
    print(f"  campaign {campaign['id']} created for {len(customers)} customers")
    return campaign


def send_commerce_order_delayed(customer_phone: str, order_id: str) -> None:
    response = httpx.post(
        f"{COMMERCE_MOCK_URL}/simulate/order-delayed",
        json={"store_id": "acme-store", "customer_phone": customer_phone, "order_id": order_id},
        timeout=10.0,
    )
    response.raise_for_status()
    print(f"  commerce webhook order.delayed for {order_id}: {response.json()}")


def wait_for_calls(api: httpx.Client, old_call_ids: set[str], expected_count: int, label: str) -> list[dict]:
    """Poll GET /calls until our new calls are all finalized/failed (or we time out)."""
    deadline = time.monotonic() + WAIT_AT_MOST_SECONDS
    new_calls: list[dict] = []
    while time.monotonic() < deadline:
        all_calls = as_list(api.get("/calls", params={"limit": 500}).json())
        new_calls = [call for call in all_calls if call["id"] not in old_call_ids]
        finished = [call for call in new_calls if call.get("status") in FINISHED_STATUSES]
        print(
            f"  [{label}] {len(finished)}/{expected_count} calls finished "
            f"(statuses: {sorted(call.get('status') for call in new_calls)})"
        )
        if len(new_calls) >= expected_count and len(finished) == len(new_calls):
            return new_calls
        time.sleep(POLL_EVERY_SECONDS)
    return new_calls


def print_call_details(api: httpx.Client, call: dict) -> None:
    details = api.get(f"/calls/{call['id']}").json()
    tool_names = [tool.get("tool_name") for tool in details.get("tool_invocations") or []]
    print(
        f"- {call['id']} {call.get('direction'):8} {call.get('status'):9} "
        f"{call.get('duration_seconds')}s tools={tool_names}"
    )


def wait_until(check, description: str, timeout_seconds: float = 60) -> bool:
    """Call `check()` until it returns True or time runs out."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if check():
            print(f"  ok: {description}")
            return True
        time.sleep(POLL_EVERY_SECONDS)
    print(f"  FAILED: {description}")
    return False


def build_vapi_webhook_body(
    message_type: str,
    provider_call_id: str,
    customer_phone: str,
    tenant_line: str,
    timestamp_ms: int,
    extra: dict | None = None,
) -> dict:
    """Build an inbound provider message with the tenant's trusted dialled line."""
    return {
        "message": {
            "type": message_type,
            "timestamp": timestamp_ms,
            "call": {
                "id": provider_call_id,
                "type": "inboundPhoneCall",
                "customer": {"number": customer_phone},
                "phoneNumber": {"number": tenant_line},
                "metadata": {},
            },
            **(extra or {}),
        }
    }


def event_types_of(timeline: list[dict]) -> list[str]:
    return [row["event_type"] for row in timeline if "event_type" in row]


def missing_events(event_types: list[str], required: tuple[str, ...]) -> list[str]:
    return [name for name in required if name not in event_types]


def count_events(event_types: list[str], event_type: str) -> int:
    return event_types.count(event_type)


def voice_usage_rows(call_details: dict) -> list[dict]:
    return [
        row for row in call_details.get("usage", []) if row.get("source_key") == f"voice:{call_details['id']}"
    ]


def mailpit_message_count(search_body: dict) -> int:
    if "messages_count" in search_body:
        return search_body["messages_count"]
    messages = search_body.get("messages")
    return len(messages) if isinstance(messages, list) else 0


def tool_result_of(invocation: dict) -> dict | None:
    result = invocation.get("result")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    return result if isinstance(result, dict) else None


def revamp_stack_is_running(http_client: httpx.Client | None = None) -> bool:
    """Skip container tests when the API is down or lacks the revamp config schema."""
    try:
        with nullcontext(http_client) if http_client is not None else httpx.Client(timeout=3) as client:
            response = client.get(f"{API_BASE_URL}/openapi.json", timeout=3)
            if response.status_code != 200:
                return False
            return "llm_provider" in response.json().get("components", {}).get("schemas", {}).get(
                "AgentConfigOut", {}
            ).get("properties", {})
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def send_vapi_webhook(
    body: dict, webhook_secret: str, http_client: httpx.Client | None = None
) -> httpx.Response:
    """Drive the public ingress exactly as the provider does, with its shared secret."""
    with nullcontext(http_client) if http_client is not None else httpx.Client(timeout=10) as client:
        return client.post(
            f"{API_BASE_URL}/webhooks/vapi", json=body, headers={"X-Vapi-Secret": webhook_secret}, timeout=10
        )


def webhook_failure(response: httpx.Response) -> str | None:
    if not response.is_success:
        return f"HTTP {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        return "invalid webhook response"
    return str(body["error"]) if isinstance(body, dict) and "error" in body else None


def find_call_by_provider_id(api, provider_call_id: str) -> dict | None:
    return next(
        (
            row
            for row in as_list(api.get("/calls", params={"limit": 500}).json())
            if row.get("provider_call_id") == provider_call_id
        ),
        None,
    )


def call_notifications(rows: list[dict], call_id: str, channel: str | None = None) -> list[dict]:
    return [
        row
        for row in rows
        if row.get("call_id") == call_id and (channel is None or row.get("channel") == channel)
    ]


def age_call(database_url: str, tenant_id: str, call_id: str, expected_status: str, minutes: int) -> bool:
    """Age only a still-eligible call; a race or unreachable database fails the proof."""

    async def update():
        connection = await asyncpg.connect(database_url, timeout=3, command_timeout=5)
        try:
            return (
                await connection.fetchval(
                    "UPDATE calls SET updated_at = now() - make_interval(mins => $4) "
                    "WHERE tenant_id = $1 AND id = $2 AND status = $3 RETURNING id",
                    UUID(tenant_id),
                    UUID(call_id),
                    expected_status,
                    minutes,
                )
                is not None
            )
        finally:
            await connection.close()

    try:
        return asyncio.run(update())
    except (OSError, asyncpg.PostgresError, TimeoutError) as error:
        print(f"  FAILED: age call {call_id}: {type(error).__name__}")
        return False


def run_scheduler_job(job_name: str, http_client: httpx.Client | None = None) -> bool:
    """Retry an active cron run, but accept only a completed successful job."""
    try:
        with (
            nullcontext(http_client)
            if http_client is not None
            else httpx.Client(timeout=SCHEDULER_TIMEOUT_SECONDS) as client
        ):
            for attempt in range(3):
                response = client.post(
                    f"{SCHEDULER_URL}/jobs/{job_name}/run",
                    headers={"X-Internal-Token": get_settings().internal_api_token},
                    timeout=SCHEDULER_TIMEOUT_SECONDS,
                )
                if response.status_code == 409 and attempt < 2:
                    time.sleep(POLL_EVERY_SECONDS)
                    continue
                if response.is_success:
                    body = response.json()
                    if isinstance(body, dict) and body.get("status") == "succeeded":
                        return True
                print(f"  FAILED: scheduler {job_name}: HTTP {response.status_code} {response.text}")
                return False
    except (httpx.HTTPError, ValueError) as error:
        print(f"  FAILED: scheduler {job_name}: {type(error).__name__}")
    return False


def _call_details(api, call_id: str) -> dict:
    response = api.get(f"/calls/{call_id}")
    response.raise_for_status()
    return response.json()


def _call_event_types(api, call_id: str) -> list[str]:
    return event_types_of(as_list(api.get(f"/calls/{call_id}/timeline").json()))


def _notifications(api, call_id: str) -> list[dict]:
    return call_notifications(as_list(api.get("/notifications", params={"limit": 500}).json()), call_id)


def _wait_for_call(
    api, call_id: str, predicate, description: str, timeout_seconds: float | None = None
) -> dict | None:
    """Return the last successful snapshot, naming the last status when the wait fails."""
    last = {}

    def ready():
        nonlocal last
        last = _call_details(api, call_id)
        return predicate(last)

    if wait_until(ready, description, DRIVEN_WAIT_SECONDS if timeout_seconds is None else timeout_seconds):
        return last
    print(f"  FAILED: {description}; last status={last.get('status')}")
    return None


def reconcile_until(api, call_id: str, wanted_status: str, http_client=None) -> dict | None:
    """A capped poll/budget may defer this call, so allow at most three reconcile runs."""
    for _ in range(RECONCILE_RUNS_AT_MOST):
        if not run_scheduler_job("reconcile_calls", http_client=http_client):
            return None
        call = _wait_for_call(
            api,
            call_id,
            lambda row: row.get("status") == wanted_status,
            f"call {call_id} reaches {wanted_status}",
            min(20, DRIVEN_WAIT_SECONDS),
        )
        if call is not None:
            return call
    return None


def _drive_call(
    api, settings, customer_phone: str, messages: list[tuple], expected_status: str, http_client=None
) -> dict | None:
    provider_id = f"demo-{uuid4()}"
    started_ms = int(time.time() * 1000) - 120_000
    try:
        for message_type, offset_ms, extra in messages:
            body = build_vapi_webhook_body(
                message_type, provider_id, customer_phone, ACME_LINE, started_ms + offset_ms, extra
            )
            failure = webhook_failure(send_vapi_webhook(body, settings.vapi_webhook_secret, http_client))
            if failure:
                print(f"  FAILED: {message_type}: {failure}")
                return None
    except httpx.HTTPError as error:
        print(f"  FAILED: driven webhook: {type(error).__name__}")
        return None
    last = {}

    def reached_status():
        nonlocal last
        last = find_call_by_provider_id(api, provider_id) or {}
        return last.get("status") == expected_status

    if not wait_until(reached_status, f"driven {provider_id} reaches {expected_status}", DRIVEN_WAIT_SECONDS):
        print(f"  FAILED: driven call; last status={last.get('status')}")
        return None
    if not age_call(settings.database_url, DEFAULT_TENANT_ID, last["id"], expected_status, AGE_MINUTES):
        print(f"  FAILED: call {last['id']} no longer {expected_status} or cannot be aged")
        return None
    return last


def drive_call_without_report(api, settings, customer_phone: str, http_client=None) -> dict | None:
    """End without reporting, then require lifecycle facts, audit and metering to agree."""
    call = _drive_call(
        api,
        settings,
        customer_phone,
        [
            ("assistant-request", -5000, None),
            ("status-update", 0, {"status": "in-progress"}),
            (
                "status-update",
                DRIVEN_CALL_SECONDS * 1000,
                {"status": "ended", "endedReason": "customer-ended-call"},
            ),
        ],
        "ended",
        http_client,
    )
    if call is None or reconcile_until(api, call["id"], "finalized", http_client) is None:
        return None

    def facts_are_complete(row):
        events = _call_event_types(api, row["id"])
        return (
            row.get("duration_seconds") == DRIVEN_CALL_SECONDS
            and row.get("report_missing_at") is not None
            and len(voice_usage_rows(row)) == 1
            and count_events(events, "call.report.missing") == 1
            and count_events(events, "call.finalized") == 1
        )

    return _wait_for_call(
        api, call["id"], facts_are_complete, "missing report finalized from 42s facts and billed once"
    )


def build_late_report_body(call: dict) -> dict:
    """Stable report content permits the integration proof to repeat the same request."""
    started_at = datetime.fromisoformat(call["started_at"].replace("Z", "+00:00"))
    ended_at = started_at + timedelta(seconds=LATE_REPORT_SECONDS)
    return build_vapi_webhook_body(
        "end-of-call-report",
        call["provider_call_id"],
        call["customer_phone"],
        ACME_LINE,
        int(ended_at.timestamp() * 1000),
        {
            "endedReason": "customer-ended-call",
            "startedAt": started_at.isoformat(),
            "endedAt": ended_at.isoformat(),
            "durationSeconds": LATE_REPORT_SECONDS,
            "summary": f"Late provider summary for {call['provider_call_id']}",
            "transcript": "AI: Thanks for calling.\nUser: Thank you.",
            "recordingUrl": None,
            "messages": [
                {
                    "role": "assistant",
                    "message": "Thanks for calling.",
                    "time": int(started_at.timestamp() * 1000),
                },
                {"role": "user", "message": "Thank you.", "time": int(ended_at.timestamp() * 1000)},
            ],
        },
    )


def send_late_report(api, settings, call: dict, http_client=None) -> dict | None:
    """Wait for settled original work, then prove enrichment makes no new bill or notification."""

    def settled(row):
        rows = _notifications(api, row["id"])
        # This driven demo customer has an email: wait for the queued request to
        # become a row before taking the no-new-notification snapshot.
        return (
            row.get("post_processed_at") is not None
            and bool(rows)
            and all(item.get("status") in {"sent", "failed", "unknown"} for item in rows)
        )

    call = _wait_for_call(api, call["id"], settled, "original post-processing and notifications settled")
    if call is None:
        return None
    original_notifications = {row["id"] for row in _notifications(api, call["id"])}
    body = build_late_report_body(call)
    try:
        failure = webhook_failure(send_vapi_webhook(body, settings.vapi_webhook_secret, http_client))
    except httpx.HTTPError as error:
        failure = type(error).__name__
    if failure:
        print(f"  FAILED: late report: {failure}")
        return None
    predicates = [
        ("late provider summary registered", lambda row: row.get("summary") == body["message"]["summary"]),
        (
            "late transcript stored",
            lambda row: any(item.get("kind") == "transcript" for item in row.get("artifacts", [])),
        ),
        (
            "late report retains original 42s voice usage",
            lambda row: row.get("duration_seconds") == DRIVEN_CALL_SECONDS
            and len(voice_usage_rows(row)) == 1,
        ),
        (
            "late report emits enrichment without another finalization",
            lambda row: count_events(_call_event_types(api, row["id"]), "call.report.enriched") == 1
            and count_events(_call_event_types(api, row["id"]), "call.finalized") == 1,
        ),
        (
            "late report creates no notification",
            lambda row: {item["id"] for item in _notifications(api, row["id"])} == original_notifications,
        ),
    ]
    for description, predicate in predicates:
        call = _wait_for_call(api, call["id"], predicate, description)
        if call is None:
            return None
    return call


def drive_stuck_forwarding_call(api, settings, customer_phone: str, http_client=None) -> dict | None:
    """Forward without a hang-up, then require the normal missing-webhook failure path."""
    call = _drive_call(
        api,
        settings,
        customer_phone,
        [
            ("assistant-request", -5000, None),
            ("status-update", 0, {"status": "in-progress"}),
            ("transfer-destination-request", 1000, None),
            ("status-update", 2000, {"status": "forwarding"}),
        ],
        "forwarding",
        http_client,
    )
    if call is None or reconcile_until(api, call["id"], "failed", http_client) is None:
        return None

    def failure_is_finalized(row):
        events = _call_event_types(api, row["id"])
        return (
            row.get("ended_reason") == "missed_webhook_timeout"
            and count_events(events, "call.failed") == 1
            and count_events(events, "call.finalized") == 1
        )

    return _wait_for_call(api, call["id"], failure_is_finalized, "stuck forwarding failed and finalized once")


def check_config_first_inbound(api, calls, default_config_id) -> bool:
    """Smoke-check the stored config; T01 unit tests prove the load-before-register order."""
    inbound = [row for row in calls if row.get("direction") == "inbound"]
    if inbound and all(
        _call_details(api, row["id"]).get("agent_config_id") == default_config_id for row in inbound
    ):
        print("  ok: inbound call stores the tenant's active default config")
        return True
    print("  FAILED: inbound call missing or default config differs")
    return False


def check_crm_lookup_call(api, calls) -> dict | None:
    for call in calls:
        details = _call_details(api, call["id"])
        tools = [
            row for row in details.get("tool_invocations", []) if row.get("tool_name") == "lookup_crm_contact"
        ]
        if tools:
            if (
                len(tools) == 1
                and details.get("status") == "finalized"
                and tools[0].get("status") == "succeeded"
                and (tool_result_of(tools[0]) or {}).get("found") is True
            ):
                print("  ok: CRM lookup succeeded and found Alice")
                return details
            print(
                f"  FAILED: CRM invocation statuses={[row.get('status') for row in tools]}; call={details.get('status')}"
            )
            return None
    jobs = as_list(api.get("/call-jobs", params={"limit": 500}).json())
    print(
        f"  FAILED: no CRM call; job statuses={[row.get('status') for row in jobs if row.get('reason') == CRM_LOOKUP_REASON]}"
    )
    return None


def check_post_call_follow_ups(api, call) -> bool:
    return (
        _wait_for_call(
            api,
            call["id"],
            lambda row: row.get("crm_synced_at") is not None
            and not missing_events(_call_event_types(api, row["id"]), REQUIRED_POST_CALL_EVENTS),
            "post-call follow-up events and CRM sync marker present",
        )
        is not None
    )


def check_two_phase_notification(api, call, http_client=None) -> bool:
    latest = []

    def sent():
        nonlocal latest
        latest = call_notifications(_notifications(api, call["id"]), call["id"], "email")
        return bool(latest) and all(row.get("status") == "sent" for row in latest)

    if not wait_until(sent, "CRM summary e-mail marked sent", DRIVEN_WAIT_SECONDS):
        print(f"  FAILED: notification statuses={[row.get('status') for row in latest]}")
        return False
    try:
        with nullcontext(http_client) if http_client is not None else httpx.Client(timeout=10) as client:
            for attempt in range(2):
                response = client.get(
                    f"{MAILPIT_URL}/api/v1/search", params={"query": call["provider_call_id"]}, timeout=10
                )
                response.raise_for_status()
                count = mailpit_message_count(response.json())
                if count != 1:
                    print(f"  FAILED: Mailpit search found {count} messages, expected 1")
                    return False
                if attempt == 0:
                    time.sleep(MAIL_SETTLE_SECONDS)
    except (httpx.HTTPError, ValueError) as error:
        print(f"  FAILED: Mailpit search: {type(error).__name__}")
        return False
    print("  ok: exactly one CRM e-mail, still one after settle")
    return True


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------


def check_transfer(api: httpx.Client, calls: list[dict]) -> bool:
    for call in calls:
        transfers = as_list(api.get(f"/calls/{call['id']}/transfers").json())
        if any(transfer.get("status") == "forwarded" for transfer in transfers):
            print(f"  ok: call {call['id']} was transferred to {transfers[0].get('destination_number')}")
            return True
    print("  FAILED: no call was transferred to a human")
    return False


def check_campaign(api: httpx.Client, campaign_id: str) -> bool:
    def launched() -> bool:
        campaign = api.get(f"/campaigns/{campaign_id}").json()
        return campaign.get("status") in ("launched", "completed") and all(
            member.get("call_job_id")
            for member in campaign.get("audience", [])
            if member.get("status") != "skipped"
        )

    return wait_until(launched, "campaign launched and every audience member has a call job")


def check_commerce_call(api: httpx.Client) -> bool:
    jobs = as_list(api.get("/call-jobs", params={"limit": 200}).json())
    commerce_jobs = [job for job in jobs if "ORD-1001" in (job.get("reason") or "")]
    if commerce_jobs:
        print(
            f"  ok: commerce event created call job '{commerce_jobs[0]['reason']}' ({commerce_jobs[0]['status']})"
        )
        return True
    print("  FAILED: no call job was created from the commerce event")
    return False


def check_no_answer_redials(api: httpx.Client) -> bool:
    """The no-answer job of THIS run must get redial #1 and #2 (workflow engine), and both must finish."""
    jobs = as_list(api.get("/call-jobs", params={"limit": 500}).json())
    original_jobs = [
        job for job in jobs if job.get("reason") == NO_ANSWER_REASON and not job.get("redial_number")
    ]
    if not original_jobs:
        print("  FAILED: no original no-answer call job found")
        return False
    original_job = max(original_jobs, key=lambda job: job["created_at"])

    def redials_finished() -> bool:
        all_jobs = as_list(api.get("/call-jobs", params={"limit": 500}).json())
        redials = {
            job.get("redial_number"): job
            for job in all_jobs
            if job.get("redial_of_job_id") == original_job["id"]
        }
        return all(
            number in redials and redials[number].get("status") in FINISHED_JOB_STATUSES
            for number in EXPECTED_REDIAL_NUMBERS
        )

    return wait_until(
        redials_finished,
        f"no-answer job {original_job['id']} was redialed "
        f"{len(EXPECTED_REDIAL_NUMBERS)} times and every redial finished",
    )


def check_recording_artifact(api: httpx.Client, calls: list[dict]) -> bool:
    """
    At least one finalized acme call has a 'recording' artifact that downloads as audio.
    We wait a little: the post-call processor copies the recording AFTER call.finalized.
    """
    return wait_until(
        lambda: has_downloadable_recording(api, calls), "a finalized acme call has its recording in storage"
    )


def has_downloadable_recording(api: httpx.Client, calls: list[dict]) -> bool:
    for call in calls:
        if call.get("status") != "finalized":
            continue
        artifacts = as_list(api.get(f"/calls/{call['id']}/artifacts").json())
        recordings = [artifact for artifact in artifacts if artifact.get("kind") == "recording"]
        if not recordings:
            continue
        download = api.get(f"/artifacts/{recordings[0]['id']}/download")
        content_type = download.headers.get("content-type", "")
        if (
            download.status_code == 200
            and content_type.startswith("audio/")
            and download.content[:4] == b"RIFF"
        ):
            print(f"  call {call['id']} recording: {len(download.content)} bytes, {content_type}")
            return True
    return False


def check_tenant_isolation(acme_call_id: str) -> bool:
    with tenant_client(GLOBEX_API_KEY) as globex:
        status_code = globex.get(f"/calls/{acme_call_id}").status_code
        visible_ids = get_all_call_ids(globex)
    if status_code == 404 and acme_call_id not in visible_ids:
        print("  ok: globex cannot see acme's call (404 and not in its list)")
        return True
    print(f"  FAILED: globex got {status_code} for acme's call")
    return False


def close_billing_period_and_check(api: httpx.Client) -> bool:
    """Wait until usage is billed, then close the CURRENT period through the scheduler (Cloud Scheduler)."""

    def has_billed_usage() -> bool:
        invoices = as_list(api.get("/invoices").json())
        return any(
            invoice.get("status") == "open" and int(invoice.get("line_count") or 0) > 0
            for invoice in invoices
        )

    if not wait_until(has_billed_usage, "rated usage reached an open invoice"):
        return False

    response = httpx.post(
        f"{SCHEDULER_URL}/jobs/close_billing_period/run",
        headers={"X-Internal-Token": INTERNAL_API_TOKEN},
        json={"http_body": {"force_current_period": True}},
        timeout=30.0,
    )
    response.raise_for_status()
    print(f"  scheduler ran close_billing_period: {response.json().get('status')}")

    def invoice_paid() -> bool:
        invoices = as_list(api.get("/invoices").json())
        return any(invoice.get("status") in ("paid", "payment_failed") for invoice in invoices)

    if not wait_until(invoice_paid, "invoice finalized and charged"):
        return False
    for invoice in as_list(api.get("/invoices").json()):
        print(
            f"  invoice {invoice['id']} status={invoice.get('status')} total={invoice.get('total_amount')} "
            f"{invoice.get('currency')} lines={invoice.get('line_count')}"
        )
    payments = as_list(api.get("/payments").json())
    print(f"  payments: {[(payment.get('status'), payment.get('amount')) for payment in payments]}")
    return True


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    print("1) Seeding both tenants...")
    seeded = seed_everything()
    acme = seeded["tenants"]["acme"]
    globex = seeded["tenants"]["globex"]
    acme_customers = acme["customers"]
    acme_config_id = acme["agent_config"]["id"]
    globex_customers = [customer for customer in globex["customers"] if not customer.get("do_not_call")]
    globex_config_id = globex["agent_config"]["id"]

    checks_passed = True
    with tenant_client(ACME_API_KEY) as acme_api, tenant_client(GLOBEX_API_KEY) as globex_api:
        acme_old_calls = get_all_call_ids(acme_api)
        globex_old_calls = get_all_call_ids(globex_api)

        print("2) acme: 3 outbound calls, 1 inbound call, 1 transfer, 1 CRM lookup...")
        for customer, reason in zip(acme_customers, ACME_CALL_REASONS):
            schedule_call(acme_api, customer, acme_config_id, reason)
        trigger_inbound_call(acme_customers[0]["phone_number"], ACME_LINE)
        schedule_call(acme_api, acme_customers[1], acme_config_id, TRANSFER_REASON)
        schedule_call(acme_api, acme_customers[0], acme_config_id, CRM_LOOKUP_REASON)

        print("3) acme: campaign for 2 customers...")
        campaign = create_campaign(acme_api, acme_customers[1:3])

        print("4) acme: commerce webhook 'order delayed' -> workflow -> call...")
        send_commerce_order_delayed(acme_customers[0]["phone_number"], "ORD-1001")

        print("5) globex: 1 outbound + 1 inbound call on its own line...")
        schedule_call(globex_api, globex_customers[0], globex_config_id, "Welcome call for new customer")
        trigger_inbound_call(globex_customers[1]["phone_number"], GLOBEX_LINE)

        acme_expected = (
            len(ACME_CALL_REASONS) + 1 + 1 + 1 + 2 + 1
        )  # outbound + inbound + transfer + CRM + campaign + commerce
        globex_expected = 2
        print(
            f"6) Waiting up to {WAIT_AT_MOST_SECONDS}s for {acme_expected} acme + {globex_expected} globex calls..."
        )
        acme_calls = wait_for_calls(acme_api, acme_old_calls, acme_expected, "acme")
        globex_calls = wait_for_calls(globex_api, globex_old_calls, globex_expected, "globex")

        print("\n===== Calls =====")
        for call in acme_calls:
            print_call_details(acme_api, call)
        for call in globex_calls:
            print_call_details(globex_api, call)

        print("\n7) Checks...")
        checks_passed &= check_transfer(acme_api, acme_calls)
        checks_passed &= check_campaign(acme_api, campaign["id"])
        checks_passed &= check_commerce_call(acme_api)
        if acme_calls:
            checks_passed &= check_tenant_isolation(acme_calls[0]["id"])
            timeline = as_list(acme_api.get(f"/calls/{acme_calls[0]['id']}/timeline").json())
            print(f"  timeline of first acme call: {[event.get('event_type') for event in timeline]}")
        print(
            f"  acme notifications: {len(as_list(acme_api.get('/notifications').json()))}, "
            f"usage: {acme_api.get('/usage/summary').json()}"
        )

        checks_passed &= check_recording_artifact(acme_api, acme_calls)
        checks_passed &= check_no_answer_redials(acme_api)
        checks_passed &= check_config_first_inbound(acme_api, acme_calls, acme_config_id)
        crm_call = check_crm_lookup_call(acme_api, acme_calls)
        checks_passed &= crm_call is not None
        if crm_call is not None:
            checks_passed &= check_post_call_follow_ups(acme_api, crm_call)
            checks_passed &= check_two_phase_notification(acme_api, crm_call)

        print("\n8) Billing: close the current period (scheduler -> billing -> payment provider)...")
        checks_passed &= close_billing_period_and_check(acme_api)

        print("\n9) Missing report, late report and stuck forwarding...")
        settings = get_settings()
        missing_report_call = drive_call_without_report(acme_api, settings, acme_customers[2]["phone_number"])
        checks_passed &= missing_report_call is not None
        if missing_report_call is not None:
            checks_passed &= send_late_report(acme_api, settings, missing_report_call) is not None
        checks_passed &= (
            drive_stuck_forwarding_call(acme_api, settings, acme_customers[1]["phone_number"]) is not None
        )

    all_finished = (
        len(acme_calls) >= acme_expected
        and len(globex_calls) >= globex_expected
        and all(call.get("status") in FINISHED_STATUSES for call in acme_calls + globex_calls)
    )
    if all_finished and checks_passed:
        print("\nDemo finished: every call finalized/failed and every check passed.")
        return 0
    print("\nDemo FAILED: see the lines marked FAILED above (or calls that did not finish).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
