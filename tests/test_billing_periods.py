"""Tests for monthly UTC billing periods (services/billing/periods.py)."""

from datetime import datetime, timedelta, timezone

import pytest

from services.billing.periods import billing_period_for, period_has_ended


def test_middle_of_month():
    period = billing_period_for(datetime(2026, 11, 26, 15, 30, tzinfo=timezone.utc))
    assert period.start == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert period.end == datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_december_rolls_into_next_year():
    period = billing_period_for(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc))
    assert period.start == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert period.end == datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_first_instant_of_month_belongs_to_that_month():
    period = billing_period_for(datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc))
    assert period.start == datetime(2026, 3, 1, tzinfo=timezone.utc)


def test_other_timezones_are_converted_to_utc():
    # 1 March 01:00 in UTC+2 is still 28 February in UTC.
    plus_two = timezone(timedelta(hours=2))
    period = billing_period_for(datetime(2026, 3, 1, 1, 0, tzinfo=plus_two))
    assert period.start == datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert period.end == datetime(2026, 3, 1, tzinfo=timezone.utc)


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        billing_period_for(datetime(2026, 3, 1))


def test_period_has_ended_only_at_or_after_end():
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert not period_has_ended(end, end - timedelta(seconds=1))
    assert period_has_ended(end, end)
    assert period_has_ended(end, end + timedelta(days=3))
