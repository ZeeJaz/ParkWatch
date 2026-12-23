"""Operating-window tests, including both daylight-saving changeovers (CLAUDE.md requirement).

The default window is 08:00 <= local time < 23:00 in the park's own timezone, evaluated on the
15-minute poll slot. UTC offsets used below: London is UTC+0 in winter and UTC+1 in summer
(BST); Paris/Berlin/Madrid are UTC+1 / UTC+2; Stockholm likewise. UK clocks change on the last
Sunday of March and October (2027: 28 March and 31 October); Central Europe changes the same days.
"""

from datetime import UTC, datetime, timedelta

import pytest

from ops_index.config import Park
from ops_index.schedule import default_window


def park(tz: str) -> Park:
    return Park("p", "P", "XX", 1, "t", tz, 0.0, 0.0, "europe")


def utc(y: int, mo: int, d: int, h: int, mi: int) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


LONDON, PARIS = park("Europe/London"), park("Europe/Paris")


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        # January: London = UTC. Window is 08:00-23:00 UTC.
        (utc(2027, 1, 20, 7, 52), False),  # 07:52 local, before opening
        (utc(2027, 1, 20, 8, 7), True),  # 08:07 local
        (utc(2027, 1, 20, 22, 52), True),  # 22:52 local, last slot in
        (utc(2027, 1, 20, 23, 7), False),  # 23:07 local, out
        # July: London = UTC+1, so 07:07 UTC is 08:07 local (in) and 06:52 UTC is 07:52 (out).
        (utc(2027, 7, 20, 6, 52), False),
        (utc(2027, 7, 20, 7, 7), True),
        (utc(2027, 7, 20, 21, 52), True),  # 22:52 local
        (utc(2027, 7, 20, 22, 7), False),  # 23:07 local
    ],
)
def test_london_window_winter_and_summer(when: datetime, expected: bool) -> None:
    assert default_window(LONDON, when) is expected


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        # Paris is UTC+1 in January: 07:07 UTC = 08:07 local (in), 22:07 UTC = 23:07 local (out).
        (utc(2027, 1, 20, 6, 52), False),
        (utc(2027, 1, 20, 7, 7), True),
        (utc(2027, 1, 20, 21, 52), True),
        (utc(2027, 1, 20, 22, 7), False),
        # Paris is UTC+2 in July: 08:07 local is 06:07 UTC, which the cron never runs.
        (utc(2027, 7, 20, 6, 7), True),
        (utc(2027, 7, 20, 20, 52), True),  # 22:52 local
        (utc(2027, 7, 20, 21, 7), False),  # 23:07 local
    ],
)
def test_paris_window_winter_and_summer(when: datetime, expected: bool) -> None:
    assert default_window(PARIS, when) is expected


def test_spring_changeover_london_28_march_2027() -> None:
    """Clocks go forward at 01:00 UTC on 28 March 2027 (01:00 GMT becomes 02:00 BST).
    Before: 07:52 UTC on 27 March is 07:52 local, out.
    After: 07:07 UTC on 28 March is 08:07 BST, in.
    So the first in-window cron slot moves from 08:07 UTC to 07:07 UTC the same weekend."""
    assert default_window(LONDON, utc(2027, 3, 27, 7, 52)) is False
    assert default_window(LONDON, utc(2027, 3, 27, 8, 7)) is True
    assert default_window(LONDON, utc(2027, 3, 28, 6, 52)) is False  # 07:52 BST
    assert default_window(LONDON, utc(2027, 3, 28, 7, 7)) is True  # 08:07 BST


def test_autumn_changeover_london_31_october_2027() -> None:
    """Clocks go back at 01:00 UTC on 31 October 2027 (02:00 BST becomes 01:00 GMT).
    On 30 October (BST) 21:52 UTC is 22:52 local, in; 22:07 UTC is 23:07 local, out.
    On 31 October (GMT) 22:52 UTC is 22:52 local, in; 23:07 UTC is out."""
    assert default_window(LONDON, utc(2027, 10, 30, 21, 52)) is True
    assert default_window(LONDON, utc(2027, 10, 30, 22, 7)) is False
    assert default_window(LONDON, utc(2027, 10, 31, 22, 52)) is True
    assert default_window(LONDON, utc(2027, 10, 31, 23, 7)) is False


def test_dst_gap_hour_is_not_polled_in_error() -> None:
    """At 01:00 UTC on 28 March 2027 London jumps 01:00 -> 02:00. 01:07 UTC is 02:07 BST: a
    valid time, outside the 08:00-23:00 window either way. No slot can land in a missing hour."""
    for minute in range(0, 120, 15):
        t = utc(2027, 3, 28, 0, 0) + timedelta(minutes=minute)
        assert default_window(LONDON, t) is False


def test_slot_exactly_at_boundaries() -> None:
    """08:00 local is in (inclusive); 23:00 local is out (exclusive)."""
    assert default_window(LONDON, utc(2027, 1, 20, 8, 0)) is True
    assert default_window(LONDON, utc(2027, 1, 20, 23, 0)) is False


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        default_window(LONDON, datetime(2027, 1, 20, 8, 7))


def cron_slots() -> set[tuple[int, int]]:
    """The schedule in .github/workflows/collect.yml, read from the file so the test follows it.
    Accepts 'M,M H-H * * *' and 'M,M * * * *' (every hour)."""
    import re
    from pathlib import Path

    text = (Path(__file__).parent.parent / ".github" / "workflows" / "collect.yml").read_text()
    m = re.search(r'cron: "([\d,]+) (\*|\d+-\d+) \* \* \*"', text)
    assert m, "collect.yml cron line not found or not in the form 'M,M H-H * * *' / 'M,M * * * *'"
    minutes = [int(x) for x in m.group(1).split(",")]
    if m.group(2) == "*":
        hours = range(24)
    else:
        lo, hi = (int(x) for x in m.group(2).split("-"))
        hours = range(lo, hi + 1)
    return {(h, mi) for h in hours for mi in minutes}


def test_cron_is_96_runs_a_day_around_the_clock() -> None:
    """ADR-009: minutes 7/22/37/52 every hour -> 24 hours x 4 = 96 runs a day. Every 15-minute
    slot of the UTC day is a cron run, so no timezone can fall outside it."""
    slots = cron_slots()
    assert len(slots) == 96
    assert min(slots) == (0, 7) and max(slots) == (23, 52)


@pytest.mark.parametrize(
    "tz",
    [
        "Europe/London",
        "Europe/Paris",
        "America/Los_Angeles",
        "America/New_York",
        "America/Mexico_City",
        "Asia/Tokyo",
        "Asia/Singapore",
        "Asia/Riyadh",
        "Australia/Brisbane",
    ],
)
@pytest.mark.parametrize(
    "day",
    [(2027, 1, 20), (2027, 3, 14), (2027, 3, 28), (2027, 7, 20), (2027, 10, 31), (2027, 11, 7)],
)
def test_cron_covers_every_in_window_slot(tz: str, day: tuple[int, int, int]) -> None:
    """For timezones from UTC-8 to UTC+10, in winter, summer and on the US (14 Mar, 7 Nov) and
    UK/EU (28 Mar, 31 Oct) 2027 changeover days, every slot inside 08:00-23:00 local is one the
    cron actually runs. With a 24-hour cron this holds by construction; the test keeps it so."""
    cron = cron_slots()
    p = park(tz)
    in_window = [
        t for i in range(96) if default_window(p, t := utc(*day, 0, 7) + timedelta(minutes=15 * i))
    ]
    assert in_window, "a park day with no in-window slots means the test itself is wrong"
    missed = [t.strftime("%H:%M") for t in in_window if (t.hour, t.minute) not in cron]
    assert missed == []
