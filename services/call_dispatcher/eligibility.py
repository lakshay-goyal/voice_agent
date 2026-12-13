"""
Eligibility - may we dial this customer RIGHT NOW?

Architecture note (RELIABILITY): "enforce consent, quotas, tenant scope".
Before every outbound dial the dispatcher checks, in this order:

    1. tenant active?                         no -> BLOCKED  (tenant_suspended)
    2. customer on the do-not-call list?      yes -> BLOCKED (do_not_call)
    3. customer consent granted?              no -> BLOCKED  (no_consent)
    4. inside calling hours (customer's tz)?  no -> DEFERRED to the next window start
    5. tenant's daily dial quota left?        no -> DEFERRED to tomorrow (+ alert)
    6. fewer live calls than the limit?       no -> DEFERRED by 60 seconds

BLOCKED = never dial this job. DEFERRED = try again later (job goes back to pending).

This file is PURE logic: it gets plain facts and the current time and returns
a decision. No database, no HTTP - so every rule is easy to unit test.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ALLOWED = "allowed"
BLOCKED = "blocked"
DEFERRED = "deferred"

# Reasons (they appear in event payloads, see docs/CONTRACTS.md)
REASON_TENANT_SUSPENDED = "tenant_suspended"
REASON_DO_NOT_CALL = "do_not_call"
REASON_NO_CONSENT = "no_consent"
REASON_OUTSIDE_CALLING_HOURS = "outside_calling_hours"
REASON_DAILY_QUOTA_REACHED = "daily_quota_reached"
REASON_CONCURRENCY_LIMIT = "concurrency_limit"

CONCURRENCY_RETRY_SECONDS = 60


@dataclass
class DialFacts:
    """Everything the rules need to know about one job (loaded by the repository)."""

    tenant_status: str  # 'active' | 'suspended'
    tenant_timezone: str  # e.g. 'Europe/Berlin'
    calling_hours_start: int  # local hour 0-23, calls may start at this hour
    calling_hours_end: int  # local hour 1-24, calls must stop before this hour
    daily_call_quota: int
    max_concurrent_calls: int
    customer_do_not_call: bool
    customer_consent_status: str  # 'granted' | 'revoked' | 'unknown'
    customer_timezone: str | None  # None -> use the tenant's timezone
    dials_today: int  # dial attempts of this tenant today (tenant's day)
    live_outbound_calls: int  # tenant calls in queued / ringing / in_progress


@dataclass
class EligibilityDecision:
    """Explain whether a customer may be dialed now and when a retry is allowed."""

    outcome: str  # ALLOWED | BLOCKED | DEFERRED
    reason: str | None = None
    next_attempt_at: datetime | None = None  # only for DEFERRED (UTC)


def load_timezone(timezone_name: str | None) -> ZoneInfo:
    """Turn 'Europe/Berlin' into a timezone. Unknown or empty names fall back to UTC."""
    try:
        return ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def is_inside_calling_hours(local_time: datetime, start_hour: int, end_hour: int) -> bool:
    """
    Is the local hour inside [start_hour, end_hour)?

    Normal window : 9 -> 18  means 09:00 - 17:59
    Overnight     : 22 -> 6  means 22:00 - 05:59 (start is after end)
    Same numbers  : 0 -> 0 (or 0 -> 24) means "all day"
    """
    hour = local_time.hour
    if start_hour == end_hour or (start_hour == 0 and end_hour >= 24):
        return True
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def next_calling_window_start(local_time: datetime, start_hour: int) -> datetime:
    """The next moment the local clock shows `start_hour`:00 (today if still ahead, else tomorrow)."""
    candidate = local_time.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if candidate <= local_time:
        # Adding a day to a zone-aware time keeps the wall clock (09:00 stays 09:00 over DST).
        candidate = candidate + timedelta(days=1)
    return candidate


def tenant_day_bounds(now: datetime, tenant_timezone: str) -> tuple[datetime, datetime]:
    """Start and end (UTC) of "today" in the tenant's timezone - the window for the daily quota."""
    local_now = now.astimezone(load_timezone(tenant_timezone))
    local_midnight = datetime.combine(local_now.date(), time(0, 0), tzinfo=local_now.tzinfo)
    next_local_midnight = datetime.combine(
        local_now.date() + timedelta(days=1), time(0, 0), tzinfo=local_now.tzinfo
    )
    return local_midnight.astimezone(timezone.utc), next_local_midnight.astimezone(timezone.utc)


def check_eligibility(facts: DialFacts, now: datetime) -> EligibilityDecision:
    """Apply the rules (in order) and return the first one that says "no", else ALLOWED."""
    # 1-3: hard blocks - waiting will not fix them
    if facts.tenant_status != "active":
        return EligibilityDecision(BLOCKED, REASON_TENANT_SUSPENDED)
    if facts.customer_do_not_call:
        return EligibilityDecision(BLOCKED, REASON_DO_NOT_CALL)
    if facts.customer_consent_status != "granted":
        return EligibilityDecision(BLOCKED, REASON_NO_CONSENT)

    # 4: calling hours are about the CUSTOMER's clock (nobody wants a call at 3 am)
    customer_zone = load_timezone(facts.customer_timezone or facts.tenant_timezone)
    customer_local_time = now.astimezone(customer_zone)
    if not is_inside_calling_hours(customer_local_time, facts.calling_hours_start, facts.calling_hours_end):
        window_start = next_calling_window_start(customer_local_time, facts.calling_hours_start)
        return EligibilityDecision(
            DEFERRED, REASON_OUTSIDE_CALLING_HOURS, window_start.astimezone(timezone.utc)
        )

    # 5: the daily quota is counted per TENANT day
    if facts.dials_today >= facts.daily_call_quota:
        _today_start, tomorrow_start = tenant_day_bounds(now, facts.tenant_timezone)
        return EligibilityDecision(DEFERRED, REASON_DAILY_QUOTA_REACHED, tomorrow_start)

    # 6: too many live calls right now -> try again in a minute
    if facts.live_outbound_calls >= facts.max_concurrent_calls:
        return EligibilityDecision(
            DEFERRED,
            REASON_CONCURRENCY_LIMIT,
            now.astimezone(timezone.utc) + timedelta(seconds=CONCURRENCY_RETRY_SECONDS),
        )

    return EligibilityDecision(ALLOWED)
