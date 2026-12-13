"""
Prometheus metrics that only the call dispatcher uses.

The first four names existed before the dispatcher was reworked and are kept
so dashboards keep working. New metrics start with "call_dispatcher_".
"""

from prometheus_client import Counter, Histogram

CALL_JOBS_CLAIMED = Counter(
    "call_jobs_claimed_total",
    "Call jobs the dispatcher claimed from the database",
)

CALL_JOBS_DIALED = Counter(
    "call_jobs_dialed_total",
    "Call jobs the voice provider accepted",
    ["provider"],
)

CALL_JOBS_FAILED = Counter(
    "call_jobs_failed_total",
    "Call jobs whose dial attempt failed",
    ["will_retry"],  # "true" = will try again later, "false" = gave up
)

DIAL_LATENCY_SECONDS = Histogram(
    "dial_latency_seconds",
    "How long the voice provider took to accept a dial request",
    ["provider"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
)

CLAIM_CONFLICTS = Counter(
    "call_dispatcher_claim_conflicts_total",
    "Dial tasks for jobs that were not claimable (duplicate delivery, already done, not due yet)",
)

ELIGIBILITY_DECISIONS = Counter(
    "call_dispatcher_eligibility_decisions_total",
    "Results of the eligibility check before dialing",
    ["outcome", "reason"],  # outcome: allowed | blocked | deferred
)

UNCERTAIN_DIALS = Counter(
    "call_dispatcher_uncertain_dials_total",
    "Dials whose outcome we could not confirm (left in 'dialing' for reconcile-dials)",
)

REPAIRS = Counter(
    "call_dispatcher_repairs_total",
    "Rows fixed by the scheduler-triggered repair jobs",
    [
        "job",
        "action",
    ],  # e.g. reconcile_dials/call_found, recover_stuck_jobs/reset or give_up, reconcile_calls/provider_ended
)
