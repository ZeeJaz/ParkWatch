"""Find the schedule in force for a park on a date, from what the daily `schedules` job stored.

Kept apart from schedule.py so the window rules stay pure and storage-free. Both the collector and
the health check call `schedules_for`, so they always agree on which schedule applied (ADR-009).

Failure policy: reading schedules must never reduce polling. Any storage error, missing file or
unreadable record gives None for that park, and `effective_window` then falls back to the default
window. Errors are counted so the run summary can say so, not hidden.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from botocore.exceptions import BotoCoreError, ClientError

from ops_index.config import Park
from ops_index.schedule import SCHEDULE_LOOKBACK_DAYS, Schedules
from ops_index.storage import Storage, schedule_key

log = logging.getLogger("ops_index.schedules")

SOURCE = "themeparks_wiki"


@dataclass
class ScheduleLookup:
    schedules: Schedules
    fetched_on: dict[str, date] = field(default_factory=dict)  # park -> date of the file used
    errors: int = 0  # storage or decode errors; each falls back to the default window

    @property
    def found(self) -> int:
        return sum(r is not None for r in self.schedules.values())


def schedules_for(
    storage: Storage | None,
    parks: Sequence[Park],
    day: date,
    lookback_days: int = SCHEDULE_LOOKBACK_DAYS,
) -> ScheduleLookup:
    """For each park, the schedule stored on `day` (UTC) or the latest of the `lookback_days`
    before it. One list call per date, then one small read per park that has a file."""
    lookup = ScheduleLookup({p.key: None for p in parks})
    if storage is None or not parks:
        return lookup
    wanted = {p.key for p in parks}
    for back in range(lookback_days + 1):
        if all(lookup.schedules[k] is not None for k in wanted):
            break
        d = day - timedelta(days=back)
        prefix = schedule_key(SOURCE, "", d).rsplit("/", 1)[0] + "/"
        try:
            keys = storage.list_keys(prefix)
        except (BotoCoreError, ClientError) as e:
            log.error("could not list schedules for %s: %s", d, type(e).__name__)
            lookup.errors += 1
            continue
        for key in keys:
            park_key = key.rsplit("/", 1)[-1].removesuffix(".json.gz")
            if park_key not in wanted or lookup.schedules[park_key] is not None:
                continue
            try:
                lookup.schedules[park_key] = storage.read_schedule(key)
                lookup.fetched_on[park_key] = d
            except (BotoCoreError, ClientError, OSError, ValueError, KeyError, TypeError) as e:
                # OSError covers a corrupt gzip; ValueError covers bad JSON or a bad record.
                log.error("could not read schedule %s: %s", key, type(e).__name__)
                lookup.errors += 1
    return lookup


__all__ = ["ScheduleLookup", "schedules_for"]
