"""Park operating windows: which parks a given poll slot should collect.

The collector and the health check both use `effective_window` (ADR-009): a slot is polled if it
is inside the default 08:00-23:00 local window **or** inside the park's published opening hours
+/- 1 hour. It is never narrower than the default, so a missing, stale or unreadable schedule can
only ever fall back to today's behaviour, and late openings (Halloween, New Year, summer nights)
are covered when a park publishes them.

Which schedule? The one the daily `schedules` job stored for the slot's UTC date, or the most
recent earlier one, looking back up to `SCHEDULE_LOOKBACK_DAYS`. The health check uses the same
rule, so "expected" and "polled" can't disagree because of a later schedule change.

The inferred-window fallback of PLAN §5.2 needs headline-ride flags from M2 and is not built.

The decision is made on the poll *slot* (see storage.slot_for), not on the exact start time, so
that "was this park expected in this slot" has one answer. The K6 completeness metric must use
the same rule to count expected polls. All times are converted to the park's own timezone with
`zoneinfo`, so clock changes are handled by the tz database and not by hand.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ops_index.config import Park
from ops_index.models import ScheduleRecord, require_utc
from ops_index.storage import SLOT_MINUTES, slot_for

WindowFn = Callable[[Park, datetime], bool]

DEFAULT_OPEN = time(8, 0)  # PLAN §7 M1.4: default window when no schedule is known
DEFAULT_CLOSE = time(23, 0)  # exclusive: a slot starting at 22:52 is in, 23:07 is out


def local_time(park: Park, slot: datetime) -> time:
    return require_utc(slot).astimezone(ZoneInfo(park.timezone)).time()


def default_window(park: Park, slot: datetime) -> bool:
    """True if `slot` falls inside 08:00-23:00 in the park's local time."""
    return DEFAULT_OPEN <= local_time(park, slot) < DEFAULT_CLOSE


def expected_slots(park: Park, day: date, window: WindowFn = default_window) -> list[datetime]:
    """Every poll slot (UTC) the collector should have polled `park` on its *local* date `day`.

    This is the denominator of K6 data completeness (PLAN §6), so it uses the same window rule as
    the collector. The local day is bounded by local midnight to local midnight and converted to
    UTC with `zoneinfo`, so a 23-hour or 25-hour changeover day is handled by the tz database.
    A park whose window is empty that day (for example closed all day, once M1.5 adds schedules)
    returns an empty list; callers must treat that as "nothing expected", not as a failure.
    """
    tz = ZoneInfo(park.timezone)
    start = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC)
    slot = slot_for(start)
    if slot < start:
        slot += timedelta(minutes=SLOT_MINUTES)
    slots: list[datetime] = []
    while slot < end:
        if window(park, slot):
            slots.append(slot)
        slot += timedelta(minutes=SLOT_MINUTES)
    return slots


SCHEDULE_MARGIN = timedelta(hours=1)  # PLAN §7 M1.4: opening hours +/- 1 hour


def operating_intervals(record: ScheduleRecord) -> list[tuple[datetime, datetime]]:
    """The OPERATING entries of a stored schedule as (opens, closes) in UTC.

    Only OPERATING counts as opening hours. EXTRA_HOURS (Disney "Extra Magic Hours", Europa-Park
    "Open To Hotel Guests") is a separate access window and is ignored here. Times carry their own
    UTC offset in the stored record, so the conversion needs no timezone database.
    """
    return [
        (
            datetime.fromisoformat(e.opens_at_local).astimezone(UTC),
            datetime.fromisoformat(e.closes_at_local).astimezone(UTC),
        )
        for e in record.entries
        if e.type == "OPERATING"
    ]


def scheduled_window(
    park: Park, slot: datetime, record: ScheduleRecord, margin: timedelta = SCHEDULE_MARGIN
) -> bool | None:
    """Is `slot` inside the published opening hours +/- `margin`?

    Returns None when the record says nothing about the park's local date for `slot` or for the
    days either side (no OPERATING entry on or next to it). The caller must then fall back to the
    default window. None is deliberately not False: a date missing inside a published range
    (Europa-Park, 24 and 25 December 2026) may mean closed or simply unpublished, and treating an
    unpublished day as closed would silently drop real data.

    A park that closes after midnight is handled by checking intervals, not dates: Disneyland
    Paris on 31 December closes 01:00 on 1 January, so a slot at 00:37 on 1 January is inside the
    31 December entry's interval.
    """
    t = require_utc(slot)
    intervals = operating_intervals(record)
    if any(opens - margin <= t < closes + margin for opens, closes in intervals):
        return True
    local_day = t.astimezone(ZoneInfo(park.timezone)).date().isoformat()
    covered = {e.date for e in record.entries if e.type == "OPERATING"}
    if local_day in covered:
        return False  # the park published hours for this very day and the slot is outside them
    return None


SCHEDULE_LOOKBACK_DAYS = 3  # use a schedule fetched up to 3 days earlier if newer ones are missing

# park key -> the schedule in force, or None when none could be found
Schedules = dict[str, ScheduleRecord | None]


def effective_window(park: Park, slot: datetime, record: ScheduleRecord | None) -> bool:
    """Default window OR published hours +/- 1h. Never narrower than `default_window`."""
    if default_window(park, slot):
        return True
    return record is not None and scheduled_window(park, slot, record) is True


def window_from(schedules: Schedules) -> WindowFn:
    """A WindowFn (park, slot) -> bool for callers that take one, such as the collector."""

    def window(park: Park, slot: datetime) -> bool:
        return effective_window(park, slot, schedules.get(park.key))

    return window
