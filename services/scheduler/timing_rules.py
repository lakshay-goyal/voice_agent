"""
Pure timing rules of the scheduler (no database, no clock inside).

Kept separate so they are trivial to unit test: pass "now" in, get a yes/no out.
"""

from datetime import datetime, timedelta


def is_job_due(last_started_at: datetime | None, interval_seconds: int, now: datetime) -> bool:
    """A job is due if it never ran, or its last run started at least one interval ago."""
    if last_started_at is None:
        return True
    return now - last_started_at >= timedelta(seconds=interval_seconds)


def advisory_lock_key(job_name: str) -> str:
    """
    Text that Postgres hashes into the advisory lock number (`hashtext(...)`).

    The "scheduler:" prefix keeps our locks apart from any other code that
    might use advisory locks with plain names.
    """
    return f"scheduler:{job_name}"
