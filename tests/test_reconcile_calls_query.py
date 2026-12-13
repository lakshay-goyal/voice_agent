"""
reconcile_calls must never fail a call just because the call-lifecycle worker is behind.

Scenario 1: the API saved the report (call_reports + call.report.received) but the
lifecycle has not finalized it. Without the guard the reconciler would mark the
call 'failed' and the lifecycle would then ignore the good report.
Scenario 2: the API sent call.started / call.ended (inbox marker rows) but the
lifecycle has not moved the status yet.
"""

import asyncio

from services.api_service.webhooks.normalizer import build_call_event_key
from services.call_dispatcher.repository import DispatchRepository


class RecordingConnection:
    def __init__(self):
        self.sql = ""

    async def fetch(self, sql: str, *args):
        self.sql = sql
        return []


def test_calls_with_a_saved_report_are_not_failed():
    connection = RecordingConnection()
    repository = DispatchRepository(database=None)

    asyncio.run(
        repository.fail_calls_missing_webhooks(
            connection, waiting_minutes=10, in_progress_minutes=60, reason="missed_webhook_timeout", limit=10
        )
    )

    normalized_sql = " ".join(connection.sql.split())
    assert "NOT EXISTS ( SELECT 1 FROM call_reports" in normalized_sql
    assert "call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id" in normalized_sql


def test_calls_whose_status_events_were_sent_are_not_failed_too_early():
    """
    The lifecycle (not the API) sets in_progress / ended. Until it has read call.started /
    call.ended, the API's inbox markers tell the reconciler the call is not silent.
    """
    connection = RecordingConnection()
    repository = DispatchRepository(database=None)

    asyncio.run(
        repository.fail_calls_missing_webhooks(
            connection, waiting_minutes=10, in_progress_minutes=60, reason="missed_webhook_timeout", limit=10
        )
    )

    normalized_sql = " ".join(connection.sql.split())
    assert "'call-event:' || calls.id::text || ':call.started'" in normalized_sql
    assert "'call-event:' || calls.id::text || ':call.ended'" in normalized_sql
    assert "started_marker.tenant_id = calls.tenant_id" in normalized_sql
    assert "ended_marker.tenant_id = calls.tenant_id" in normalized_sql


def test_marker_key_matches_the_api_key_builder():
    """The SQL builds the key in text; it must be the same text the API writes."""
    assert build_call_event_key("abc", "call.started") == "call-event:abc:call.started"
    assert build_call_event_key("abc", "call.ended") == "call-event:abc:call.ended"
