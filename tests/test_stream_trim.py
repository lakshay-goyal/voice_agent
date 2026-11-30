"""Pure-logic tests for safe stream trimming (shared/events/stream_trim.py)."""

from shared.events.stream_trim import GroupTrimInfo, choose_trim_min_id, oldest_stream_id, parse_stream_id


def group(
    name: str, last_delivered: str, lag: int | None = 0, oldest_pending: str | None = None
) -> GroupTrimInfo:
    return GroupTrimInfo(
        group=name, last_delivered_id=last_delivered, lag=lag, oldest_pending_id=oldest_pending
    )


def test_parse_and_compare_ids_as_numbers():
    assert parse_stream_id("1700000000000-3") == (1700000000000, 3)
    assert parse_stream_id("5") == (5, 0)
    # text comparison would say "9-0" > "10-0"; numbers say otherwise
    assert oldest_stream_id(["9-0", "10-0", "9-1"]) == "9-0"
    assert oldest_stream_id(["10-0", "100-0", "20-5"]) == "10-0"


def test_min_id_is_the_slowest_groups_last_delivered_id():
    groups = [group("fast", "200-0"), group("slow", "150-2", lag=40)]
    assert choose_trim_min_id(groups) == "150-2"


def test_pending_entries_are_never_trimmed():
    groups = [group("a", "200-0", oldest_pending="120-0"), group("b", "180-0")]
    assert choose_trim_min_id(groups) == "120-0"


def test_do_not_trim_when_any_lag_is_unknown():
    groups = [group("a", "200-0"), group("b", "200-0", lag=None)]
    assert choose_trim_min_id(groups) is None


def test_do_not_trim_without_groups_or_when_a_group_read_nothing():
    assert choose_trim_min_id([]) is None
    assert choose_trim_min_id([group("a", "200-0"), group("new", "0-0", lag=12)]) is None
