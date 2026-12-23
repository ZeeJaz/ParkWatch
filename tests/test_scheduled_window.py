"""scheduled_window and operating_intervals, with every expected value worked out by hand.

Margins: opening hours +/- 1 hour, evaluated on the 15-minute slots (:07 :22 :37 :52 UTC).
"""

from datetime import UTC, datetime, timedelta

import pytest

from ops_index.config import Park
from ops_index.models import ScheduleEntry, ScheduleRecord
from ops_index.schedule import operating_intervals, scheduled_window


def utc(y: int, mo: int, d: int, h: int, mi: int) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def park(tz: str) -> Park:
    return Park("p", "P", "XX", 1, "t", tz, 0.0, 0.0, "europe")


def op(day: str, opens: str, closes: str, kind: str = "OPERATING") -> ScheduleEntry:
    return ScheduleEntry(day, kind, opens, closes)


def rec(*entries: ScheduleEntry) -> ScheduleRecord:
    return ScheduleRecord("p", "2026-12-23T14:00:00Z", tuple(entries))


PARIS, LONDON = park("Europe/Paris"), park("Europe/London")

# Disneyland Paris, 30 Dec: 09:00-22:00 +01:00 = 08:00Z-21:00Z.
# With +/-1h the window is 07:00Z-22:00Z.
DLP_DAY = rec(op("2026-12-30", "2026-12-30T09:00:00+01:00", "2026-12-30T22:00:00+01:00"))


@pytest.mark.parametrize(
    ("slot", "expected"),
    [
        (utc(2026, 12, 30, 6, 52), False),  # 07:52 local, more than an hour before opening
        (utc(2026, 12, 30, 7, 7), True),  # 08:07 local: inside the one-hour margin
        (utc(2026, 12, 30, 12, 7), True),
        (utc(2026, 12, 30, 21, 52), True),  # 22:52 local: still inside closing + 1h (23:00 local)
        (utc(2026, 12, 30, 22, 7), False),  # 23:07 local: past the margin
    ],
)
def test_margin_is_one_hour_either_side(slot: datetime, expected: bool) -> None:
    assert scheduled_window(PARIS, slot, DLP_DAY) is expected


def test_overnight_closing_covers_the_slots_after_midnight() -> None:
    """31 Dec: 09:00 +01:00 to 01:00 +01:00 on 1 Jan = 08:00Z to 00:00Z. With +1h: until 01:00Z
    on 1 Jan. A slot at 00:37Z (01:37 local, 1 Jan) is inside, though its local date is 1 Jan."""
    nye = rec(op("2026-12-31", "2026-12-31T09:00:00+01:00", "2027-01-01T01:00:00+01:00"))
    assert scheduled_window(PARIS, utc(2027, 1, 1, 0, 37), nye) is True
    assert scheduled_window(PARIS, utc(2027, 1, 1, 0, 52), nye) is True  # 01:52 local, last slot in
    assert (
        scheduled_window(PARIS, utc(2027, 1, 1, 1, 7), nye) is None
    )  # 02:07 local 1 Jan: no entry


def test_extra_hours_are_not_opening_hours() -> None:
    """Only OPERATING counts. An EXTRA_HOURS entry 08:00-09:00 must not stretch the window: the
    slot at 06:22Z (07:22 local) is outside OPERATING 09:00 +/- 1h = 07:00 local."""
    r = rec(
        op("2026-12-30", "2026-12-30T08:00:00+01:00", "2026-12-30T09:00:00+01:00", "EXTRA_HOURS"),
        op("2026-12-30", "2026-12-30T09:00:00+01:00", "2026-12-30T22:00:00+01:00"),
    )
    assert operating_intervals(r) == [(utc(2026, 12, 30, 8, 0), utc(2026, 12, 30, 21, 0))]
    assert scheduled_window(PARIS, utc(2026, 12, 30, 6, 22), r) is False


def test_a_day_with_no_published_hours_is_unknown_not_closed() -> None:
    """Europa-Park publishes 23 and 26 Dec but not 24 or 25. For 25 Dec the answer is None
    (fall back to the default window), never False, so unpublished days don't silently drop data."""
    berlin = park("Europe/Berlin")
    r = rec(
        op("2026-12-23", "2026-12-23T11:00:00+01:00", "2026-12-23T19:00:00+01:00"),
        op("2026-12-26", "2026-12-26T11:00:00+01:00", "2026-12-26T19:00:00+01:00"),
    )
    assert scheduled_window(berlin, utc(2026, 12, 25, 12, 7), r) is None
    assert scheduled_window(berlin, utc(2026, 12, 26, 12, 7), r) is True


def test_an_empty_schedule_says_nothing() -> None:
    """A closed-for-season park has no entries, so the schedule can't decide: None, use default."""
    assert scheduled_window(LONDON, utc(2026, 12, 23, 12, 7), rec()) is None


def test_a_published_day_is_closed_outside_its_hours() -> None:
    """Alton 23 Dec 10:00-17:00 GMT = 10:00Z-17:00Z, window 09:00Z-18:00Z. At 20:07Z the day is
    published and the slot is outside it, so the answer is False."""
    r = rec(op("2026-12-23", "2026-12-23T10:00:00+00:00", "2026-12-23T17:00:00+00:00"))
    assert scheduled_window(LONDON, utc(2026, 12, 23, 20, 7), r) is False
    assert scheduled_window(LONDON, utc(2026, 12, 23, 9, 7), r) is True
    assert scheduled_window(LONDON, utc(2026, 12, 23, 8, 52), r) is False


def test_split_hours_leave_the_break_outside_the_window() -> None:
    """10:00-12:00 and 17:00-20:00 GMT: windows 09:00Z-13:00Z and 16:00Z-21:00Z.
    14:22Z is in the gap."""
    r = rec(
        op("2026-12-23", "2026-12-23T10:00:00+00:00", "2026-12-23T12:00:00+00:00"),
        op("2026-12-23", "2026-12-23T17:00:00+00:00", "2026-12-23T20:00:00+00:00"),
    )
    assert scheduled_window(LONDON, utc(2026, 12, 23, 11, 7), r) is True
    assert scheduled_window(LONDON, utc(2026, 12, 23, 14, 22), r) is False
    assert scheduled_window(LONDON, utc(2026, 12, 23, 19, 7), r) is True


def test_custom_margin() -> None:
    r = rec(op("2026-12-23", "2026-12-23T10:00:00+00:00", "2026-12-23T17:00:00+00:00"))
    assert scheduled_window(LONDON, utc(2026, 12, 23, 9, 37), r, timedelta(0)) is False
    assert scheduled_window(LONDON, utc(2026, 12, 23, 10, 7), r, timedelta(0)) is True


def test_bst_offset_is_read_from_the_record_not_assumed() -> None:
    """In July London is +01:00. Opens 10:00 +01:00 = 09:00Z, closes 17:00 +01:00 = 16:00Z,
    so with +/-1h the window is 08:00Z-17:00Z."""
    r = rec(op("2027-07-20", "2027-07-20T10:00:00+01:00", "2027-07-20T17:00:00+01:00"))
    assert scheduled_window(LONDON, utc(2027, 7, 20, 8, 7), r) is True  # 09:07 BST
    assert scheduled_window(LONDON, utc(2027, 7, 20, 7, 52), r) is False  # 08:52 BST
    assert scheduled_window(LONDON, utc(2027, 7, 20, 16, 52), r) is True  # 17:52 BST
    assert scheduled_window(LONDON, utc(2027, 7, 20, 17, 7), r) is False  # 18:07 BST
