"""Protect reviewed live-proof helper failure branches; HTTP fakes only, no Docker needed."""

import json
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from scripts import demo_call


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"messages_count": 1, "messages": None}, 1),
        ({"messages_count": 0, "messages": "not a list"}, 0),
        ({"messages": None}, 0),
        ({"messages": "oops"}, 0),
        ({"messages": {"one": "message"}}, 0),
    ],
)
def test_review_f2_mailpit_primary_count_precedes_list_only_fallback(body, expected):
    assert demo_call.mailpit_message_count(body) == expected


@pytest.mark.parametrize("body", [[], None, "succeeded"])
def test_review_f3_scheduler_non_object_json_fails_cleanly(body, capsys):
    def scheduler_response(request):
        return httpx.Response(200, content=json.dumps(body), headers={"Content-Type": "application/json"})

    with httpx.Client(transport=httpx.MockTransport(scheduler_response), timeout=1) as client:
        assert demo_call.run_scheduler_job("reconcile_calls", http_client=client) is False
    assert "FAILED" in capsys.readouterr().out
