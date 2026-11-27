"""
Billing periods - which monthly invoice a piece of usage belongs to.

A period is one calendar month in UTC: from the 1st at 00:00 (inclusive)
to the 1st of the next month at 00:00 (exclusive). Using UTC everywhere
means every service agrees on the period, whatever its own timezone.

Pure logic, no database, so it is easy to test.
"""

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class BillingPeriod:
    """One monthly billing period. `end` is exclusive."""

    start: datetime
    end: datetime


def billing_period_for(moment: datetime) -> BillingPeriod:
    """Return the monthly UTC period that contains `moment`."""
    if moment.tzinfo is None:
        # A naive datetime has no timezone, so we cannot know which month it really is.
        raise ValueError("moment must be timezone-aware")

    moment_in_utc = moment.astimezone(timezone.utc)
    period_start = datetime(moment_in_utc.year, moment_in_utc.month, 1, tzinfo=timezone.utc)

    if moment_in_utc.month == 12:
        period_end = datetime(moment_in_utc.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        period_end = datetime(moment_in_utc.year, moment_in_utc.month + 1, 1, tzinfo=timezone.utc)

    return BillingPeriod(start=period_start, end=period_end)


def period_has_ended(period_end: datetime, now: datetime) -> bool:
    """A period is over once `now` reaches its (exclusive) end."""
    return now >= period_end
