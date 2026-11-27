"""
Safe stream trimming - PURE functions, no Redis.

Why this exists (review finding F16):
    `XADD ... MAXLEN 100000` used to cut the stream at a fixed length. A
    consumer group that was down while more events arrived silently lost the
    entries it had not read yet.

Now nothing is cut when publishing. Instead the scheduler job
`trim_event_stream` calls `EventBus.trim_acknowledged()`, which uses
`XTRIM <stream> MINID <id>`: "delete every entry with an id SMALLER than <id>".
`choose_trim_min_id` picks that id so that we never delete an entry that some
consumer group has not read yet or has read but not acknowledged:

    for every group take the smaller of
        - its last-delivered-id      (everything after it is still unread)
        - its oldest pending id      (read but not acknowledged yet)
    and use the smallest of those over ALL groups.

The last-delivered entry itself is kept (MINID keeps ids >= the given id).
That costs one extra entry and keeps the rule easy to check.

When we are not sure, we do not trim:
    - no consumer groups at all (nobody told us what was read)
    - any group whose lag Redis cannot compute (lag is None)
"""

from dataclasses import dataclass


@dataclass
class GroupTrimInfo:
    """What we need to know about one consumer group to trim safely."""

    group: str
    last_delivered_id: str           # e.g. "1700000000000-0"
    lag: int | None                  # unread entries; None = Redis could not compute it
    oldest_pending_id: str | None    # None = nothing pending


def parse_stream_id(stream_id: str) -> tuple[int, int]:
    """'1700000000000-3' -> (1700000000000, 3) so ids can be compared as numbers."""
    milliseconds_text, _, sequence_text = stream_id.partition("-")
    return int(milliseconds_text), int(sequence_text or 0)


def oldest_stream_id(stream_ids: list[str]) -> str:
    """The smallest id in the list (compared as numbers, not as text)."""
    oldest = stream_ids[0]
    for stream_id in stream_ids[1:]:
        if parse_stream_id(stream_id) < parse_stream_id(oldest):
            oldest = stream_id
    return oldest


def choose_trim_min_id(groups: list[GroupTrimInfo]) -> str | None:
    """
    The MINID for `XTRIM`, or None when it is not safe (or not useful) to trim.
    Entries with an id smaller than the returned id are read AND acknowledged by every group.
    """
    if not groups:
        return None

    ids_to_keep: list[str] = []
    for group in groups:
        if group.lag is None:
            return None
        ids_to_keep.append(group.last_delivered_id)
        if group.oldest_pending_id:
            ids_to_keep.append(group.oldest_pending_id)

    min_id = oldest_stream_id(ids_to_keep)
    if parse_stream_id(min_id) == (0, 0):
        return None   # some group has not read anything yet -> nothing can go
    return min_id
