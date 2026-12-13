"""Prove live-proof helpers and failure exits with HTTP fakes; no Docker needed."""

import json
import os
from types import SimpleNamespace

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from scripts import demo_call as demo


@pytest.fixture(autouse=True)
def short_poll_windows(monkeypatch):
    monkeypatch.setattr(demo, "POLL_EVERY_SECONDS", 0.001)
    monkeypatch.setattr(demo, "DRIVEN_WAIT_SECONDS", 0.01, raising=False)


def client_for(handler):
    return httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(handler), timeout=1)


def settings():
    return SimpleNamespace(
        vapi_webhook_secret="secret", database_url="postgresql://unreachable", internal_api_token="token"
    )


def test_tp15_vapi_body_contains_trusted_line_and_timestamp():
    body = demo.build_vapi_webhook_body(
        "status-update", "demo-1", "+1555", "+1556", 1000, {"status": "ended"}
    )
    assert body == {
        "message": {
            "type": "status-update",
            "timestamp": 1000,
            "call": {
                "id": "demo-1",
                "type": "inboundPhoneCall",
                "customer": {"number": "+1555"},
                "phoneNumber": {"number": "+1556"},
                "metadata": {},
            },
            "status": "ended",
        }
    }
    assert set(demo.build_vapi_webhook_body("assistant-request", "x", "c", "l", 1)["message"]) == {
        "type",
        "timestamp",
        "call",
    }


def test_tp16_tp17_event_helpers_keep_order_and_duplicates():
    required = (
        "post_call.artifacts_requested",
        "post_call.analysis_requested",
        "post_call.crm_update_requested",
        "call.post_processed",
    )
    assert demo.REQUIRED_POST_CALL_EVENTS == required
    assert demo.missing_events(["call.post_processed"], required) == list(required[:-1])
    assert demo.missing_events(list(required), required) == []
    assert demo.count_events(["x", "x", "y"], "x") == 2
    assert demo.event_types_of([{"event_type": "a"}, {}, {"event_type": "b"}]) == ["a", "b"]


def test_tp18_voice_usage_is_call_scoped():
    row = {"source_key": "voice:c1"}
    assert demo.voice_usage_rows(
        {"id": "c1", "usage": [row, {"source_key": "voice:c2"}, {"source_key": "tool:c1"}]}
    ) == [row]
    assert demo.voice_usage_rows({"id": "c1"}) == []


@pytest.mark.parametrize(
    ("body", "count"), [({"messages_count": 1}, 1), ({"messages": [{}, {}]}, 2), ({}, 0)]
)
def test_tp19_mailpit_search_count(body, count):
    assert demo.mailpit_message_count(body) == count


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"found": True}, {"found": True}),
        ('{"found":true}', {"found": True}),
        ("bad-json", None),
        (None, None),
    ],
)
def test_tp20_tool_result_normalized(value, expected):
    assert demo.tool_result_of({"result": value}) == expected


@pytest.mark.parametrize(
    ("answers", "expected", "requests"),
    [
        ([409, "succeeded"], True, 2),
        (["failed"], False, 1),
        ([500], False, 1),
        (["connect"], False, 1),
        (["timeout"], False, 1),
        ([409, 409, 409], False, 3),
    ],
)
def test_tp21_scheduler_accepts_only_success(answers, expected, requests, monkeypatch):
    received = []
    monkeypatch.setattr(demo, "get_settings", settings, raising=False)

    def handle(request):
        received.append(request)
        answer = answers[len(received) - 1]
        if answer == "connect":
            raise httpx.ConnectError("offline", request=request)
        if answer == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return (
            httpx.Response(answer)
            if isinstance(answer, int)
            else httpx.Response(200, json={"status": answer})
        )

    with client_for(handle) as client:
        assert demo.run_scheduler_job("reconcile_calls", http_client=client) is expected
    assert len(received) == requests
    assert all(request.headers["X-Internal-Token"] == "token" for request in received)
    assert all(request.extensions["timeout"]["read"] == 45 for request in received)


def test_tp22_rejected_first_webhook_stops_flow():
    received = []

    def handle(request):
        received.append(request)
        return httpx.Response(403, json={"detail": "unknown line"})

    with client_for(handle) as client:
        assert demo.drive_call_without_report(client, settings(), "+1555", http_client=client) is None
    assert len(received) == 1
    assert json.loads(received[0].content)["message"]["type"] == "assistant-request"


def test_tp46_transfer_error_stops_before_forwarding_or_scheduler():
    messages = []

    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json=[])
        assert "/jobs/" not in request.url.path
        message = json.loads(request.content)["message"]
        messages.append(message)
        return httpx.Response(
            200, json={"error": "no destination"} if message["type"] == "transfer-destination-request" else {}
        )

    with client_for(handle) as client:
        assert demo.drive_stuck_forwarding_call(client, settings(), "+1555", http_client=client) is None
    assert [message["type"] for message in messages] == [
        "assistant-request",
        "status-update",
        "transfer-destination-request",
    ]
    assert demo.webhook_failure(httpx.Response(200, json={"error": "no destination"})) == "no destination"


def test_tp47_driven_status_timeout_stops_before_scheduler(capsys):
    provider_id = None

    def handle(request):
        nonlocal provider_id
        if request.method == "POST":
            assert "/jobs/" not in request.url.path
            provider_id = json.loads(request.content)["message"]["call"]["id"]
            return httpx.Response(200, json={})
        call = {"id": "call-1", "provider_call_id": provider_id, "status": "in_progress"}
        return httpx.Response(200, json=[call] if request.url.path.endswith("/calls") else call)

    with client_for(handle) as client:
        assert demo.drive_call_without_report(client, settings(), "+1555", http_client=client) is None
    output = capsys.readouterr().out
    assert "FAILED" in output and "in_progress" in output


def test_tp48_reconcile_has_bounded_runs():
    runs = []

    def handle(request):
        if request.method == "POST":
            runs.append(request)
            return httpx.Response(200, json={"status": "succeeded"})
        return httpx.Response(200, json={"id": "call-1", "status": "ended"})

    with client_for(handle) as client:
        assert demo.reconcile_until(client, "call-1", "finalized", http_client=client) is None
    assert len(runs) == demo.RECONCILE_RUNS_AT_MOST


def test_tp49_unreachable_age_database_returns_failure():
    assert (
        demo.age_call(
            "postgresql://voice:voice@127.0.0.1:1/voice_agent",
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000003",
            "ended",
            180,
        )
        is False
    )


def test_tp50_config_mismatch_and_failed_or_deferred_crm(capsys):
    call = {"id": "call-1", "direction": "inbound", "agent_config_id": "other", "status": "finalized"}

    def handle(request):
        if request.url.path.endswith("/call-jobs"):
            return httpx.Response(
                200, json=[{"id": "job-1", "reason": demo.CRM_LOOKUP_REASON, "status": "deferred"}]
            )
        return httpx.Response(
            200,
            json={
                **call,
                "reason": demo.CRM_LOOKUP_REASON,
                "tool_invocations": [{"tool_name": "lookup_crm_contact", "status": "failed"}],
            },
        )

    with client_for(handle) as client:
        assert demo.check_config_first_inbound(client, [call], "default") is False
        assert demo.check_crm_lookup_call(client, [call]) is None
        assert "failed" in capsys.readouterr().out
        assert demo.check_crm_lookup_call(client, []) is None
    assert "deferred" in capsys.readouterr().out


@pytest.mark.parametrize("missing_crm_event", [True, False])
def test_tp51_post_call_requires_all_events_and_crm_timestamp(missing_crm_event):
    def handle(request):
        if request.url.path.endswith("/timeline"):
            events = list(demo.REQUIRED_POST_CALL_EVENTS)
            if missing_crm_event:
                events.remove("post_call.crm_update_requested")
            return httpx.Response(200, json=[{"event_type": name} for name in events])
        return httpx.Response(
            200, json={"id": "call-1", "crm_synced_at": "now" if missing_crm_event else None}
        )

    with client_for(handle) as client:
        assert demo.check_post_call_follow_ups(client, {"id": "call-1"}) is False


@pytest.mark.parametrize("failure", ["duplicates", "mailpit_down", "sending"])
def test_tp52_notification_requires_one_delivered_mail(failure):
    def handle(request):
        if request.url.path.endswith("/notifications"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "n1",
                        "call_id": "c1",
                        "channel": "email",
                        "status": "sending" if failure == "sending" else "sent",
                    }
                ],
            )
        if failure == "mailpit_down":
            raise httpx.ConnectError("mailpit offline", request=request)
        return httpx.Response(200, json={"messages_count": 2})

    with client_for(handle) as client:
        assert (
            demo.check_two_phase_notification(
                client, {"id": "c1", "provider_call_id": "demo-c1"}, http_client=client
            )
            is False
        )


def test_tp53_notification_and_call_selection_are_scoped():
    rows = [
        {"call_id": "c1", "channel": "email"},
        {"call_id": "c1", "channel": "sms"},
        {"call_id": "c2", "channel": "email"},
    ]
    assert demo.call_notifications(rows, "c1") == rows[:2]
    assert demo.call_notifications(rows, "c1", "email") == rows[:1]
    with client_for(
        lambda request: httpx.Response(200, json=[{"id": "c1", "provider_call_id": "p1"}])
    ) as client:
        assert demo.find_call_by_provider_id(client, "p1")["id"] == "c1"
        assert demo.find_call_by_provider_id(client, "missing") is None


@pytest.mark.parametrize("answer", ["old", "new", "error", "invalid", "offline"])
def test_tp33_probe_requires_revamp_schema(answer):
    def handle(request):
        if answer == "offline":
            raise httpx.ConnectError("offline", request=request)
        if answer == "error":
            return httpx.Response(500)
        if answer == "invalid":
            return httpx.Response(200, text="not json")
        return httpx.Response(
            200,
            json={
                "components": {
                    "schemas": {
                        "AgentConfigOut": {"properties": {"llm_provider": {}} if answer == "new" else {}}
                    }
                }
            },
        )

    with client_for(handle) as client:
        assert demo.revamp_stack_is_running(http_client=client) is (answer == "new")


@pytest.mark.parametrize("pending", ["post_processing", "notification"])
def test_tp56_late_report_not_sent_before_settled(pending, capsys):
    def handle(request):
        assert request.method == "GET", "No late report may be sent before prerequisites settle"
        if request.url.path.endswith("/notifications"):
            return httpx.Response(
                200, json=[{"id": "n1", "call_id": "c1", "channel": "email", "status": "sending"}]
            )
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "provider_call_id": "demo-c1",
                "status": "finalized",
                "post_processed_at": None if pending == "post_processing" else "now",
            },
        )

    with client_for(handle) as client:
        assert (
            demo.send_late_report(
                client, settings(), {"id": "c1", "provider_call_id": "demo-c1"}, http_client=client
            )
            is None
        )
    output = capsys.readouterr().out
    assert "FAILED" in output and "finalized" in output


@pytest.mark.parametrize(
    "failing_check",
    ["config", "crm", "post_call", "notification", "missing_report", "late_report", "forwarding"],
)
def test_tp57_new_checks_affect_exit_and_keep_existing_order(monkeypatch, failing_check):
    order = []
    customer = {"id": "customer", "phone_number": "+15550000001"}
    call = {"id": "c1", "status": "finalized", "direction": "inbound", "provider_call_id": "p1"}
    tenant = {"customers": [customer] * 3, "agent_config": {"id": "default"}}
    monkeypatch.setattr(demo, "seed_everything", lambda: {"tenants": {"acme": tenant, "globex": tenant}})
    monkeypatch.setattr(
        demo, "tenant_client", lambda key: client_for(lambda request: httpx.Response(200, json=[]))
    )
    monkeypatch.setattr(demo, "get_all_call_ids", lambda api: set())
    scheduled = []
    monkeypatch.setattr(demo, "schedule_call", lambda api, customer, config, reason: scheduled.append(reason))
    monkeypatch.setattr(demo, "trigger_inbound_call", lambda *args: None)
    monkeypatch.setattr(demo, "create_campaign", lambda *args: {"id": "campaign"})
    monkeypatch.setattr(demo, "send_commerce_order_delayed", lambda *args: None)
    monkeypatch.setattr(demo, "wait_for_calls", lambda *args: [call] * 9)
    monkeypatch.setattr(demo, "print_call_details", lambda *args: None)

    def record(name, result=True):
        def check(*args, **kwargs):
            order.append(name)
            return result

        return check

    for name in [
        "check_transfer",
        "check_campaign",
        "check_commerce_call",
        "check_tenant_isolation",
        "check_recording_artifact",
        "check_no_answer_redials",
        "close_billing_period_and_check",
    ]:
        monkeypatch.setattr(demo, name, record(name))
    for label, name in [
        ("config", "check_config_first_inbound"),
        ("crm", "check_crm_lookup_call"),
        ("post_call", "check_post_call_follow_ups"),
        ("notification", "check_two_phase_notification"),
        ("missing_report", "drive_call_without_report"),
        ("late_report", "send_late_report"),
        ("forwarding", "drive_stuck_forwarding_call"),
    ]:
        success = call if label in {"crm", "missing_report", "late_report", "forwarding"} else True
        failure = None if isinstance(success, dict) else False
        monkeypatch.setattr(
            demo, name, record(label, failure if failing_check == label else success), raising=False
        )
    assert demo.main() == 1
    assert demo.CRM_LOOKUP_REASON in scheduled
    old_order = [
        name for name in order if name.startswith("check_") or name == "close_billing_period_and_check"
    ]
    assert old_order == [
        "check_transfer",
        "check_campaign",
        "check_commerce_call",
        "check_tenant_isolation",
        "check_recording_artifact",
        "check_no_answer_redials",
        "close_billing_period_and_check",
    ]
    assert order.index("config") > order.index("check_no_answer_redials")
    assert order.index("missing_report") > order.index("close_billing_period_and_check")
    assert order.index("forwarding") > order.index("close_billing_period_and_check")
