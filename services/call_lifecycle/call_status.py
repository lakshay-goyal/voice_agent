"""
The order of `calls.status` values and the "never move backwards" rule.

The call lifecycle is the only service that moves a live call forward
(in_progress, forwarding, ended) and finishes it (finalized / failed).
Events can arrive late or twice (a retried event, a late webhook), so before
every status change the lifecycle asks `can_move_to(current, new)`.

    queued < ringing < in_progress < forwarding < ended < finalized | failed

WHY a pure function: the rule is the heart of "idempotent and forward only",
so it must be easy to read and to unit test without a database.
"""

STATUS_QUEUED = "queued"
STATUS_RINGING = "ringing"
STATUS_IN_PROGRESS = "in_progress"
STATUS_FORWARDING = "forwarding"
STATUS_ENDED = "ended"
STATUS_FINALIZED = "finalized"
STATUS_FAILED = "failed"

# A higher number = later in the life of a call. finalized and failed are both the end.
STATUS_ORDER = {
    STATUS_QUEUED: 0,
    STATUS_RINGING: 1,
    STATUS_IN_PROGRESS: 2,
    STATUS_FORWARDING: 3,
    STATUS_ENDED: 4,
    STATUS_FINALIZED: 5,
    STATUS_FAILED: 5,
}


def can_move_to(current_status: str, new_status: str) -> bool:
    """
    May a call with `current_status` move to `new_status`?

    Only strictly forward moves are allowed, so:
      - a duplicate event (same status again) changes nothing,
      - a late event (e.g. call.started after call.ended) changes nothing,
      - a finished call (finalized / failed) never changes again.
    An unknown status (on either side) is refused: we never touch a value we
    do not understand.
    """
    if current_status not in STATUS_ORDER or new_status not in STATUS_ORDER:
        return False
    return STATUS_ORDER[new_status] > STATUS_ORDER[current_status]
