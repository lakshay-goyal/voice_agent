"""Unit tests for the dispatcher's eligibility rules (pure logic, no database)."""

from datetime import datetime, timezone

from services.call_dispatcher.eligibility import (
    ALLOWED,
    BLOCKED,
    DEFERRED,
    REASON_CONCURRENCY_LIMIT,
    REASON_DAILY_QUOTA_REACHED,
    REASON_DO_NOT_CALL,
    REASON_NO_CONSENT,
    REASON_OUTSIDE_CALLING_HOURS,
    REASON_TENANT_SUSPENDED,
    DialFacts,
    check_eligibility,
    is_inside_calling_hours,
    load_timezone,
    tenant_day_bounds,
)


def make_facts(**changes) -> DialFacts:
    """Facts for a customer who may be called; each test changes one thing."""
    facts = DialFacts(
        tenant_status="active",
        tenant_timezone="UTC",
        calling_hours_start=9,
        calling_hours_end=18,
        daily_call_quota=100,
        max_concurrent_calls=5,
        customer_do_not_call=False,
        customer_consent_status="granted",
        customer_timezone=None,
        dials_today=0,
        live_outbound_calls=0,
    )
    for name, value in changes.items():
        setattr(facts, name, value)
    return facts


NOON_UTC = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)


def test_customer_who_may_be_called_is_allowed():
    assert check_eligibility(make_facts(), NOON_UTC).outcome == ALLOWED


def test_suspended_tenant_is_blocked():
    decision = check_eligibility(make_facts(tenant_status="suspended"), NOON_UTC)
    assert (decision.outcome, decision.reason) == (BLOCKED, REASON_TENANT_SUSPENDED)


def test_do_not_call_is_blocked_even_inside_calling_hours():
    decision = check_eligibility(make_facts(customer_do_not_call=True), NOON_UTC)
    assert (decision.outcome, decision.reason) == (BLOCKED, REASON_DO_NOT_CALL)


def test_missing_or_revoked_consent_is_blocked():
    for consent in ("revoked", "unknown"):
        decision = check_eligibility(make_facts(customer_consent_status=consent), NOON_UTC)
        assert (decision.outcome, decision.reason) == (BLOCKED, REASON_NO_CONSENT)


def test_blocking_wins_over_deferring():
    facts = make_facts(customer_do_not_call=True, dials_today=500)
    assert check_eligibility(facts, datetime(2026, 3, 10, 3, 0, tzinfo=timezone.utc)).outcome == BLOCKED


def test_before_calling_hours_defers_to_todays_window_start():
    early_morning = datetime(2026, 3, 10, 6, 30, tzinfo=timezone.utc)
    decision = check_eligibility(make_facts(), early_morning)
    assert (decision.outcome, decision.reason) == (DEFERRED, REASON_OUTSIDE_CALLING_HOURS)
    assert decision.next_attempt_at == datetime(2026, 3, 10, 9, 0, tzinfo=timezone.utc)


def test_after_calling_hours_rolls_over_to_tomorrow():
    evening = datetime(2026, 3, 10, 18, 0, tzinfo=timezone.utc)   # end hour itself is outside
    decision = check_eligibility(make_facts(), evening)
    assert decision.outcome == DEFERRED
    assert decision.next_attempt_at == datetime(2026, 3, 11, 9, 0, tzinfo=timezone.utc)


def test_calling_hours_use_the_customer_timezone():
    # 12:00 UTC = 21:00 in Tokyo -> outside 9-18 for a Tokyo customer.
    decision = check_eligibility(make_facts(customer_timezone="Asia/Tokyo"), NOON_UTC)
    assert decision.reason == REASON_OUTSIDE_CALLING_HOURS
    # next 09:00 Tokyo = 00:00 UTC the next day
    assert decision.next_attempt_at == datetime(2026, 3, 11, 0, 0, tzinfo=timezone.utc)


def test_customer_without_timezone_uses_tenant_timezone():
    # 12:00 UTC = 07:00 in New York (EDT starts 8 March 2026) -> before 9.
    decision = check_eligibility(make_facts(tenant_timezone="America/New_York"), NOON_UTC)
    assert decision.reason == REASON_OUTSIDE_CALLING_HOURS
    assert decision.next_attempt_at == datetime(2026, 3, 10, 13, 0, tzinfo=timezone.utc)


def test_overnight_and_all_day_windows():
    late = datetime(2026, 3, 10, 23, 0, tzinfo=timezone.utc)
    assert is_inside_calling_hours(late, 22, 6) is True
    assert is_inside_calling_hours(late.replace(hour=12), 22, 6) is False
    assert is_inside_calling_hours(late, 0, 24) is True
    assert is_inside_calling_hours(late, 7, 7) is True


def test_unknown_timezone_falls_back_to_utc():
    assert str(load_timezone("Mars/Olympus")) == "UTC"
    assert str(load_timezone(None)) == "UTC"


def test_daily_quota_reached_defers_to_next_tenant_day():
    facts = make_facts(tenant_timezone="Europe/Berlin", dials_today=100, daily_call_quota=100)
    decision = check_eligibility(facts, NOON_UTC)
    assert (decision.outcome, decision.reason) == (DEFERRED, REASON_DAILY_QUOTA_REACHED)
    # midnight in Berlin (UTC+1 in March before DST) = 23:00 UTC
    assert decision.next_attempt_at == datetime(2026, 3, 10, 23, 0, tzinfo=timezone.utc)


def test_tenant_day_bounds_follow_the_tenant_timezone():
    start, end = tenant_day_bounds(datetime(2026, 3, 10, 23, 30, tzinfo=timezone.utc), "Europe/Berlin")
    # 23:30 UTC is already 11 March in Berlin
    assert start == datetime(2026, 3, 10, 23, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 3, 11, 23, 0, tzinfo=timezone.utc)


def test_concurrency_limit_defers_by_one_minute():
    decision = check_eligibility(make_facts(live_outbound_calls=5, max_concurrent_calls=5), NOON_UTC)
    assert (decision.outcome, decision.reason) == (DEFERRED, REASON_CONCURRENCY_LIMIT)
    assert decision.next_attempt_at == datetime(2026, 3, 10, 12, 1, tzinfo=timezone.utc)


def test_below_limits_is_allowed():
    facts = make_facts(live_outbound_calls=4, dials_today=99)
    assert check_eligibility(facts, NOON_UTC).outcome == ALLOWED
