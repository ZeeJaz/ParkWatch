"""Park operating windows: which parks a given poll slot should collect.

M1.4 has only the default window. M1.5 adds ThemeParks.wiki schedules (opening hours +/- 1 hour)
and the inferred-window fallback of PLAN §5.2, and will extend this module.

The decision is made on the poll *slot* (see storage.slot_for), not on the exact start time, so
that "was this park expected in this slot" has one answer. The K6 completeness metric must use
the same rule to count expected polls. All times are converted to the park's own timezone with
`zoneinfo`, so clock changes are handled by the tz database and not by hand.
"""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from ops_index.config import Park
from ops_index.models import require_utc

DEFAULT_OPEN = time(8, 0)  # PLAN §7 M1.4: default window when no schedule is known
DEFAULT_CLOSE = time(23, 0)  # exclusive: a slot starting at 22:52 is in, 23:07 is out


def local_time(park: Park, slot: datetime) -> time:
    return require_utc(slot).astimezone(ZoneInfo(park.timezone)).time()


def default_window(park: Park, slot: datetime) -> bool:
    """True if `slot` falls inside 08:00-23:00 in the park's local time."""
    return DEFAULT_OPEN <= local_time(park, slot) < DEFAULT_CLOSE
