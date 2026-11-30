"""
End-to-end demo of the whole architecture, with TWO tenants.

What it does (all services must be running: docker compose up -d --build):
  1. seed both tenants (acme + globex) through the tenant-authenticated API
  2. acme:   3 outbound calls, 1 inbound call, 1 call that is transferred to a human
  3. acme:   a campaign (bulk outbound) for 2 customers
  4. acme:   a commerce webhook "order delayed" -> workflow engine -> call job -> call
  5. globex: 1 outbound call + 1 inbound call on globex's own phone line
  6. wait until every call is finalized / failed
  7. checks: transfer recorded, campaign launched, commerce call made,
     tenant isolation (globex cannot read acme's call), call recording copied into storage,
     the no-answer job redialed twice (redials run AFTER the main wait, so they are checked separately)
  8. billing: close the current period through the scheduler -> invoice + payment

Run with:  .venv/bin/python scripts/demo_call.py
Exit code 1 means a step did not finish within the time limit or a check failed.
"""

import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.seed_data import ACME_API_KEY, API_BASE_URL, GLOBEX_API_KEY, seed_everything  # noqa: E402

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

        print("2) acme: 3 outbound calls, 1 inbound call, 1 transfer to a human...")
        for customer, reason in zip(acme_customers, ACME_CALL_REASONS):
            schedule_call(acme_api, customer, acme_config_id, reason)
        trigger_inbound_call(acme_customers[0]["phone_number"], ACME_LINE)
        schedule_call(acme_api, acme_customers[1], acme_config_id, TRANSFER_REASON)

        print("3) acme: campaign for 2 customers...")
        campaign = create_campaign(acme_api, acme_customers[1:3])

        print("4) acme: commerce webhook 'order delayed' -> workflow -> call...")
        send_commerce_order_delayed(acme_customers[0]["phone_number"], "ORD-1001")

        print("5) globex: 1 outbound + 1 inbound call on its own line...")
        schedule_call(globex_api, globex_customers[0], globex_config_id, "Welcome call for new customer")
        trigger_inbound_call(globex_customers[1]["phone_number"], GLOBEX_LINE)

        acme_expected = (
            len(ACME_CALL_REASONS) + 1 + 1 + 2 + 1
        )  # outbound + inbound + transfer + campaign + commerce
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

        print("\n8) Billing: close the current period (scheduler -> billing -> payment provider)...")
        checks_passed &= close_billing_period_and_check(acme_api)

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
