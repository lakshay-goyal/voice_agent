"""Tests for the no-answer redial decision (services/workflow_engine/redial_workflows.py)."""

from uuid import uuid4

from services.workflow_engine.redial_workflows import (
    OUTCOME_MAX_REDIALS,
    OUTCOME_NOT_NO_ANSWER,
    OUTCOME_REDIAL_SCHEDULED,
    build_redial_idempotency_key,
    decide_redial,
    find_root_job_id,
    is_no_answer_failure,
)


def decide(direction="outbound", outcome="failed", ended_reason="customer-did-not-answer", current=0):
    return decide_redial(direction, outcome, ended_reason, current, max_redials=2, base_delay_seconds=300)


def test_first_no_answer_schedules_redial_one_after_one_delay():
    decision = decide()
    assert decision.should_redial is True
    assert decision.outcome == OUTCOME_REDIAL_SCHEDULED
    assert decision.next_redial_number == 1
    assert decision.delay_seconds == 300


def test_delay_grows_with_every_redial():
    decision = decide(current=1)
    assert decision.next_redial_number == 2
    assert decision.delay_seconds == 600


def test_limit_reached_stops_redialing():
    decision = decide(current=2)
    assert decision.should_redial is False
    assert decision.outcome == OUTCOME_MAX_REDIALS


def test_busy_and_voicemail_are_redialed():
    assert decide(ended_reason="customer-busy").should_redial
    assert decide(ended_reason="voicemail").should_redial
    assert decide(ended_reason="  Customer-Did-Not-Answer ").should_redial


def test_other_calls_are_not_redialed():
    assert decide(direction="inbound").outcome == OUTCOME_NOT_NO_ANSWER
    assert decide(outcome="completed").outcome == OUTCOME_NOT_NO_ANSWER
    assert decide(ended_reason="error").outcome == OUTCOME_NOT_NO_ANSWER        # dispatcher retries dial errors
    assert decide(ended_reason=None).outcome == OUTCOME_NOT_NO_ANSWER
    assert decide(ended_reason="customer-ended-call").outcome == OUTCOME_NOT_NO_ANSWER


def test_zero_max_redials_disables_the_feature():
    decision = decide_redial("outbound", "failed", "voicemail", 0, max_redials=0, base_delay_seconds=5)
    assert decision.should_redial is False


def test_negative_delay_is_treated_as_zero():
    decision = decide_redial("outbound", "failed", "voicemail", 0, max_redials=2, base_delay_seconds=-10)
    assert decision.delay_seconds == 0


def test_is_no_answer_failure():
    assert is_no_answer_failure("outbound", "failed", "voicemail")
    assert not is_no_answer_failure("outbound", "transferred", "voicemail")


def test_idempotency_key_is_per_call():
    assert build_redial_idempotency_key("c1") == "redial:c1"


def test_redials_point_at_the_original_job():
    original_job_id = uuid4()
    redial_job_id = uuid4()
    assert find_root_job_id(original_job_id, None) == original_job_id
    assert find_root_job_id(redial_job_id, original_job_id) == original_job_id
