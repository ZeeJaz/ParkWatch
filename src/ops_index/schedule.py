"""Park operating windows: which parks a given poll slot should collect.

M1.4 has only the default window. M1.5 adds ThemeParks.wiki schedules (opening hours +/- 1 hour)
and the inferred-window fallback of PLAN §5.2, and will extend this module.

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
from ops_index.models import require_utc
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
