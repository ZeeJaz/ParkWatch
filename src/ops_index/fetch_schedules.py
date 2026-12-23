"""M1.5: fetch each park's published operating hours from ThemeParks.wiki and store them.

This only *records* schedules. Nothing here changes which parks the collector polls: the
collector still uses the default window (schedule.default_window). Using schedules to narrow
polling reduces polling for most parks, which needs the owner's approval (CLAUDE.md, ADR-008).

Rules (CLAUDE.md "Collector safety"): one request per park per run, a 1s delay between requests
(HttpClient), a descriptive User-Agent with the contact email, backoff on 429/5xx, and a failure
at one park never stops the others. The raw response is stored before it is parsed, so a parser
bug can be fixed and reprocessed. The same two guards as the collector apply: after
`breaker_threshold` consecutive unreachable parks the rest of the run is skipped, and after
`deadline_s` seconds remaining parks are recorded as failures so the summary always prints.

An empty schedule is a valid answer (a park closed for the season) and is stored as such, so a
later fetch can be told apart from a failed one.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from botocore.exceptions import BotoCoreError, ClientError

from ops_index.config import Park
from ops_index.http import HttpClient, SourceRejected, SourceUnreachable
from ops_index.models import ParseError, ScheduleRecord, format_polled_at
from ops_index.sources import themeparks_wiki_schedule as source
from ops_index.storage import Storage

log = logging.getLogger("ops_index.schedules")

SOURCE_NAME = "themeparks_wiki"
RUN_DEADLINE_S = 200.0
BREAKER_THRESHOLD = 3


@dataclass
class ParkSchedule:
    park_id: str
    entries: int | None = None  # all entries stored; None if the fetch failed
    operating_days: int | None = None
    skipped: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class ScheduleSummary:
    results: list[ParkSchedule]
    dry_run: bool
    fetched_at: str

    @property
    def parks_ok(self) -> list[ParkSchedule]:
        return [r for r in self.results if r.ok]

    @property
    def parks_failed(self) -> list[ParkSchedule]:
        return [r for r in self.results if not r.ok]

    @property
    def parks_empty(self) -> list[ParkSchedule]:
        return [r for r in self.parks_ok if r.entries == 0]

    @property
    def exit_code(self) -> int:
        return 1 if self.results and not self.parks_ok else 0

    def render(self) -> str:
        with_hours = len(self.parks_ok) - len(self.parks_empty)
        lines = [
            f"schedules {'(dry run) ' if self.dry_run else ''}{self.fetched_at}: "
            f"{len(self.parks_ok)} parks OK ({with_hours} with published hours, "
            f"{len(self.parks_empty)} empty), {len(self.parks_failed)} failed"
        ]
        for r in self.parks_failed:
            lines.append(f"  FAIL {r.park_id}: {r.error}")
        for r in self.parks_empty:
            lines.append(f"  NOTE {r.park_id}: no published hours (closed for the season?)")
        for r in self.parks_ok:
            if r.skipped:
                lines.append(f"  WARN {r.park_id}: {r.skipped} malformed/duplicate entries skipped")
        return "\n".join(lines)


def _fetch_one(
    park: Park,
    client: HttpClient,
    storage: Storage | None,
    clock: Callable[[], datetime],
    result: ParkSchedule,
) -> bool:
    """Returns True if the failure was 'unreachable' (counts toward the circuit breaker)."""
    try:
        body = client.get_bytes(source.url(park))
        fetched = clock()
        fetched_at = format_polled_at(fetched)
        if storage is not None:
            storage.put_schedule_raw(SOURCE_NAME, park.key, fetched.astimezone(UTC).date(), body)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise ParseError(f"response is not valid JSON ({e})") from e
        parsed = source.parse(payload, park)
        record = ScheduleRecord(park.key, fetched_at, parsed.entries)
        if storage is not None:
            storage.put_schedule(record)
        result.entries = len(parsed.entries)
        result.operating_days = len({e.date for e in parsed.entries if e.type == "OPERATING"})
        result.skipped = parsed.skipped
        return False
    except SourceRejected as e:  # before SourceUnreachable: it is a subclass
        result.error = str(e)
        return False
    except SourceUnreachable as e:
        result.error = str(e)
        return True
    except ParseError as e:
        result.error = str(e)
        return False
    except (BotoCoreError, ClientError) as e:
        result.error = f"storage error: {type(e).__name__}: {e}"
        return False


def run_schedules(
    parks: Sequence[Park],
    client: HttpClient,
    storage: Storage | None,
    clock: Callable[[], datetime] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    deadline_s: float = RUN_DEADLINE_S,
    breaker_threshold: int = BREAKER_THRESHOLD,
) -> ScheduleSummary:
    clock = clock or (lambda: datetime.now(UTC))
    began = monotonic()
    consecutive_unreachable = 0
    results: list[ParkSchedule] = []
    for park in parks:
        result = ParkSchedule(park.key)
        if monotonic() - began > deadline_s:
            result.error = "skipped: run deadline exceeded"
        elif consecutive_unreachable >= breaker_threshold:
            result.error = "skipped: source unreachable, skipped for this run"
        elif _fetch_one(park, client, storage, clock, result):
            consecutive_unreachable += 1
            if consecutive_unreachable == breaker_threshold:
                log.error(
                    "ThemeParks.wiki unreachable for %d parks in a row; skipping the rest",
                    breaker_threshold,
                )
        elif result.ok:
            consecutive_unreachable = 0
        results.append(result)
    return ScheduleSummary(results, dry_run=storage is None, fetched_at=format_polled_at(clock()))
