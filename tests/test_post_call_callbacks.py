"""Tests for the automatic callback decision (workflow step 29) - pure, no database."""

from dataclasses import replace
from uuid import uuid4

import pytest

from services.post_call_processor.call_context import POST_CALL_CALLBACK_REASON_PREFIX, FinishedCall
from services.post_call_processor.callbacks import (
    CALLBACK_SCHEDULED,
    SKIPPED_ALREADY_BOOKED,
    SKIPPED_FOLLOW_UP_LIMIT,
    SKIPPED_NO_CUSTOMER,
    SKIPPED_NO_PHONE,
    SKIPPED_NOT_COMPLETED,
    SKIPPED_NOT_NEEDED,
    SKIPPED_OPTED_OUT,
    build_callback_idempotency_key,
    build_callback_reason,
    decide_callback,
)
from services.workflow_engine.redial_workflows import is_no_answer_failure


def unresolved_call(**overrides) -> FinishedCall:
    call = FinishedCall(
        call_id="call-1",
        outcome="completed",
        ended_reason="customer-ended-call",
        duration_seconds=60,
        provider_summary=None,
        transcript=None,
        recording_url=None,
        agent_config_id=None,
        customer_id=uuid4(),
        customer_name="Alice",
        customer_email=None,
        customer_phone="+15550000001",
        customer_opted_out=False,
        dialed_by_post_call_callback=False,
    )
    return replace(call, **overrides)


def test_unresolved_reachable_customer_gets_a_callback():
    decision = decide_callback(unresolved_call(), needs_callback=True, callback_already_booked=False)
    assert decision.should_schedule is True
    assert decision.reason == CALLBACK_SCHEDULED


@pytest.mark.parametrize(
    ("overrides", "needs_callback", "already_booked", "expected_reason"),
    [
        ({}, False, False, SKIPPED_NOT_NEEDED),
        ({"outcome": "failed"}, True, False, SKIPPED_NOT_COMPLETED),
        ({"outcome": "transferred"}, True, False, SKIPPED_NOT_COMPLETED),
        ({"customer_id": None}, True, False, SKIPPED_NO_CUSTOMER),
        ({"customer_phone": None}, True, False, SKIPPED_NO_PHONE),
        ({"customer_opted_out": True}, True, False, SKIPPED_OPTED_OUT),
        ({}, True, True, SKIPPED_ALREADY_BOOKED),
        ({"dialed_by_post_call_callback": True}, True, False, SKIPPED_FOLLOW_UP_LIMIT),
    ],
)
def test_callback_is_skipped_when_it_should_not_happen(
    overrides, needs_callback, already_booked, expected_reason
):
    decision = decide_callback(unresolved_call(**overrides), needs_callback, already_booked)
    assert decision.should_schedule is False
    assert decision.reason == expected_reason


@pytest.mark.parametrize("outcome", ["completed", "failed", "transferred"])
@pytest.mark.parametrize(
    "ended_reason", ["customer-ended-call", "customer-did-not-answer", "voicemail", "error"]
)
def test_callback_and_no_answer_redial_never_fire_for_the_same_call(outcome, ended_reason):
    call = unresolved_call(outcome=outcome, ended_reason=ended_reason)
    callback = decide_callback(call, needs_callback=True, callback_already_booked=False).should_schedule
    redial = is_no_answer_failure("outbound", outcome, ended_reason)
    assert not (callback and redial)


def test_idempotency_key_and_reason():
    assert build_callback_idempotency_key("call-9") == "callback:call-9"
    reason = build_callback_reason("refund")
    assert reason.startswith(POST_CALL_CALLBACK_REASON_PREFIX)
    assert "refund" in reason


def test_redial_expectation_matches_the_workflow_engine_rules():
    from services.post_call_processor.callbacks import NO_ANSWER_ENDED_REASONS, no_answer_redial_expected
    from services.workflow_engine.redial_workflows import NO_ANSWER_ENDED_REASONS as ENGINE_NO_ANSWER_REASONS

    # The two lists must never drift apart (each service keeps its own copy).
    assert NO_ANSWER_ENDED_REASONS == ENGINE_NO_ANSWER_REASONS

    first_attempt = unresolved_call(
        outcome="failed",
        ended_reason="customer-did-not-answer",
        direction="outbound",
        call_job_redial_number=0,
    )
    assert no_answer_redial_expected(first_attempt, max_no_answer_redials=2) is True
    # last allowed redial, inbound, opted out, a dial error, or no call job -> no automatic redial
    assert no_answer_redial_expected(replace(first_attempt, call_job_redial_number=2), 2) is False
    assert no_answer_redial_expected(replace(first_attempt, direction="inbound"), 2) is False
    assert no_answer_redial_expected(replace(first_attempt, customer_opted_out=True), 2) is False
    assert (
        no_answer_redial_expected(replace(first_attempt, ended_reason="missed_webhook_timeout"), 2) is False
    )
    assert no_answer_redial_expected(replace(first_attempt, call_job_redial_number=None), 2) is False
