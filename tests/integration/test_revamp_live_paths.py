"""Exercise revamp paths through tenant APIs, scheduler and Mailpit; needs rebuilt Compose stack.

These tests create real demo calls with unique provider IDs, like scripts/demo_call.py.
"""

import os
import time

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from scripts import demo_call as demo
from scripts.seed_data import seed_everything
from shared.config import get_settings
from shared.tenancy import DEFAULT_TENANT_ID

pytestmark = pytest.mark.skipif(
    not demo.revamp_stack_is_running(),
    reason="revamp stack is not running (docker compose up -d --build)",
)


@pytest.fixture(scope="module")
def live_paths():
    seeded = seed_everything()["tenants"]["acme"]
    settings = get_settings()
    with demo.tenant_client(demo.ACME_API_KEY) as api, demo.tenant_client(demo.GLOBEX_API_KEY) as globex:
        previous = demo.get_all_call_ids(api)
        demo.trigger_inbound_call(seeded["customers"][0]["phone_number"], demo.ACME_LINE)
        demo.schedule_call(api, seeded["customers"][0], seeded["agent_config"]["id"], demo.CRM_LOOKUP_REASON)
        calls = demo.wait_for_calls(api, previous, 2, "revamp integration")
        crm = demo.check_crm_lookup_call(api, calls)
        assert crm is not None
        missing = demo.drive_call_without_report(api, settings, seeded["customers"][2]["phone_number"])
        assert missing is not None
        before = api.get(f"/calls/{missing['id']}").json()
        enriched = demo.send_late_report(api, settings, missing)
        assert enriched is not None
        forwarding = demo.drive_stuck_forwarding_call(api, settings, seeded["customers"][1]["phone_number"])
        assert forwarding is not None
        yield {
            "api": api,
            "globex": globex,
            "calls": calls,
            "config_id": seeded["agent_config"]["id"],
            "crm": crm,
            "missing": before,
            "enriched": enriched,
            "forwarding": forwarding,
        }


def test_tp23_inbound_uses_default_config(live_paths):
    assert demo.check_config_first_inbound(live_paths["api"], live_paths["calls"], live_paths["config_id"])


def test_tp24_crm_tool_found_contact(live_paths):
    call = live_paths["api"].get(f"/calls/{live_paths['crm']['id']}").json()
    tools = [tool for tool in call["tool_invocations"] if tool["tool_name"] == "lookup_crm_contact"]
    assert len(tools) == 1 and tools[0]["status"] == "succeeded"
    assert demo.tool_result_of(tools[0])["found"] is True


def test_tp25_wrong_tenant_reads_return_404(live_paths):
    for call in [live_paths["crm"], live_paths["missing"]]:
        assert live_paths["globex"].get(f"/calls/{call['id']}").status_code == 404


def test_tp26_post_call_follow_up_events_and_crm_marker(live_paths):
    assert demo.check_post_call_follow_ups(live_paths["api"], live_paths["crm"])


def test_tp27_email_sent_once_after_settle(live_paths):
    assert demo.check_two_phase_notification(live_paths["api"], live_paths["crm"])


def test_tp28_ended_facts_billed_once(live_paths):
    call = live_paths["missing"]
    assert call["status"] == "finalized" and call["duration_seconds"] == 42
    assert call["report_missing_at"] is not None
    assert len(demo.voice_usage_rows(call)) == 1
    events = demo.event_types_of(live_paths["api"].get(f"/calls/{call['id']}/timeline").json())
    assert demo.count_events(events, "call.report.missing") == 1
    assert demo.count_events(events, "call.finalized") == 1


def test_tp29_late_report_enriches_without_rebilling(live_paths):
    call = live_paths["enriched"]
    assert call["summary"] == f"Late provider summary for {call['provider_call_id']}"
    assert any(row["kind"] == "transcript" for row in call["artifacts"])
    assert call["duration_seconds"] == 42 and len(demo.voice_usage_rows(call)) == 1
    events = demo.event_types_of(live_paths["api"].get(f"/calls/{call['id']}/timeline").json())
    assert demo.count_events(events, "call.finalized") == 1
    assert demo.count_events(events, "call.report.enriched") == 1


def test_tp30_duplicate_late_webhook_stays_idempotent(live_paths):
    api = live_paths["api"]
    call = live_paths["enriched"]
    before = {
        row["id"]
        for row in demo.call_notifications(
            demo.as_list(api.get("/notifications", params={"limit": 500}).json()), call["id"]
        )
    }
    # Re-send the exact captured HTTP body: duplicate request, same semantic webhook key.
    body = demo.build_late_report_body(call)
    assert demo.webhook_failure(demo.send_vapi_webhook(body, get_settings().vapi_webhook_secret)) is None
    time.sleep(10)
    details = api.get(f"/calls/{call['id']}").json()
    assert len(demo.voice_usage_rows(details)) == 1
    events = demo.event_types_of(api.get(f"/calls/{call['id']}/timeline").json())
    assert demo.count_events(events, "call.report.enriched") == 1
    assert demo.count_events(events, "call.finalized") == 1
    assert {
        row["id"]
        for row in demo.call_notifications(
            demo.as_list(api.get("/notifications", params={"limit": 500}).json()), call["id"]
        )
    } == before


def test_tp31_stuck_forwarding_is_finalized_failed(live_paths):
    call = live_paths["forwarding"]
    assert call["status"] == "failed" and call["ended_reason"] == "missed_webhook_timeout"
    events = demo.event_types_of(live_paths["api"].get(f"/calls/{call['id']}/timeline").json())
    assert demo.count_events(events, "call.failed") == 1
    assert demo.count_events(events, "call.finalized") == 1


def test_tp32_age_status_guard_preserves_terminal_row(live_paths):
    api = live_paths["api"]
    call = api.get(f"/calls/{live_paths['missing']['id']}").json()
    assert (
        demo.age_call(get_settings().database_url, DEFAULT_TENANT_ID, call["id"], "forwarding", 180) is False
    )
    assert api.get(f"/calls/{call['id']}").json()["updated_at"] == call["updated_at"]
