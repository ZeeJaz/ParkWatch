"""One polling run: every configured park, from every source, written to storage.

Rules (CLAUDE.md "Collector safety"; PLAN §7 M1.3, M1.4):
- One request per park per source per run. `HttpClient` keeps 1s between requests.
- A failure at one park (or one source) never stops the others.
- The raw response is stored *before* it is parsed, so a parser bug can be fixed and reprocessed.
- Parks outside their operating window for this slot are not polled at all (see schedule.py).
  They are reported as "outside window", never as failures.
- The run fails (non-zero exit) only if *every polled* park failed. A park counts as OK if at
  least one of its sources was stored. Partial failures are still listed in the summary.
- `storage=None` is a dry run: it makes the live requests and parses, but writes nothing.

Two guards keep a slow or dead source from starving the other parks inside the workflow's 5-minute
limit. A failing request already costs about 54s (4 attempts x 10s timeout, plus 2+4+8s backoff),
so without them a dead source would take over 15 minutes for 17 parks and the job would be killed
mid-run, leaving the later parks unpolled and no summary printed.
- Circuit breaker: after `breaker_threshold` consecutive parks where a source was unreachable
  (timeouts, connection errors, 429/5xx after retries), that source is skipped for the rest of
  *this run only*. Parse errors and permanent 4xx answers (SourceRejected) are park-specific and
  do not count.
- Run deadline: once `deadline_s` seconds have passed, remaining requests are skipped and
  recorded as failures, so the summary is always printed.

All files from one run share the slot of the run's start time (see storage.slot_for), while each
row's `polled_at` is the real time of its fetch.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from botocore.exceptions import BotoCoreError, ClientError

from ops_index.config import Park
from ops_index.http import HttpClient, SourceRejected, SourceUnreachable
from ops_index.models import ParseError, format_polled_at
from ops_index.schedule import default_window
from ops_index.sources.base import Source
from ops_index.storage import Storage, slot_for

log = logging.getLogger("ops_index.collect")

RUN_DEADLINE_S = 200.0  # workflow limit is 300s; leaves room for setup and one in-flight request
BREAKER_THRESHOLD = 3

Outcome = Literal["ok", "unreachable", "error"]
WindowFn = Callable[[Park, datetime], bool]


@dataclass
class ParkResult:
    park_id: str
    rides_by_source: dict[str, int] = field(default_factory=dict)
    skipped_by_source: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)  # source -> reason

    @property
    def ok(self) -> bool:
        return bool(self.rides_by_source)


@dataclass
class RunSummary:
    slot: datetime
    results: list[ParkResult]
    dry_run: bool
    outside_window: list[str] = field(default_factory=list)

    @property
    def parks_ok(self) -> list[ParkResult]:
        return [r for r in self.results if r.ok]

    @property
    def parks_failed(self) -> list[ParkResult]:
        return [r for r in self.results if not r.ok]

    @property
    def total_rides(self) -> int:
        return sum(sum(r.rides_by_source.values()) for r in self.results)

    @property
    def exit_code(self) -> int:
        # No polled parks (everything outside its window) is a normal, successful run.
        return 1 if self.results and not self.parks_ok else 0

    def render(self) -> str:
        head = (
            f"collect {'(dry run) ' if self.dry_run else ''}slot={self.slot:%Y-%m-%dT%H:%MZ}: "
            f"{len(self.parks_ok)} parks OK, {len(self.parks_failed)} failed, "
            f"{self.total_rides} ride rows"
        )
        if self.outside_window:
            head += f", {len(self.outside_window)} outside window"
        lines = [head]
        for r in self.results:
            for source, reason in r.errors.items():
                lines.append(f"  FAIL {r.park_id} [{source}]: {reason}")
            for source, n in r.skipped_by_source.items():
                if n:
                    lines.append(
                        f"  WARN {r.park_id} [{source}]: {n} malformed/duplicate rides skipped"
                    )
        return "\n".join(lines)


def _collect_one(
    park: Park,
    source: Source,
    client: HttpClient,
    storage: Storage | None,
    slot: datetime,
    clock: Callable[[], datetime],
    result: ParkResult,
) -> Outcome:
    try:
        body = client.get_bytes(source.url(park))
        polled_at = format_polled_at(clock())
        if storage is not None:
            storage.put_raw_response(source.name, park.key, slot, body)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise ParseError(f"response is not valid JSON ({e})") from e
        parsed = source.parse(payload, park, polled_at)
        if storage is not None:
            storage.put_snapshots(source.name, park.key, slot, parsed.rows)
        result.rides_by_source[source.name] = len(parsed.rows)
        result.skipped_by_source[source.name] = parsed.skipped
        return "ok"
    except SourceRejected as e:  # before SourceUnreachable: it is a subclass
        result.errors[source.name] = str(e)
        return "error"
    except SourceUnreachable as e:
        result.errors[source.name] = str(e)
        return "unreachable"
    except ParseError as e:
        result.errors[source.name] = str(e)
        return "error"
    except (BotoCoreError, ClientError) as e:
        result.errors[source.name] = f"storage error: {type(e).__name__}: {e}"
        return "error"


def run_collect(
    parks: Sequence[Park],
    sources: Sequence[Source],
    client: HttpClient,
    storage: Storage | None,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    window: WindowFn = default_window,
    monotonic: Callable[[], float] = time.monotonic,
    deadline_s: float = RUN_DEADLINE_S,
    breaker_threshold: int = BREAKER_THRESHOLD,
) -> RunSummary:
    started = now or datetime.now(UTC)
    clock = clock or (lambda: datetime.now(UTC))
    slot = slot_for(started)
    began = monotonic()
    consecutive_unreachable = {s.name: 0 for s in sources}
    results: list[ParkResult] = []
    outside: list[str] = []
    deadline_logged = False

    for park in parks:
        if not window(park, slot):
            outside.append(park.key)
            continue
        result = ParkResult(park.key)
        for source in sources:
            if monotonic() - began > deadline_s:
                if not deadline_logged:
                    log.error(
                        "run deadline of %.0fs exceeded; skipping remaining requests", deadline_s
                    )
                    deadline_logged = True
                result.errors[source.name] = "skipped: run deadline exceeded"
                continue
            if consecutive_unreachable[source.name] >= breaker_threshold:
                result.errors[source.name] = "skipped: source unreachable, skipped for this run"
                continue
            outcome = _collect_one(park, source, client, storage, slot, clock, result)
            if outcome == "unreachable":
                consecutive_unreachable[source.name] += 1
                if consecutive_unreachable[source.name] == breaker_threshold:
                    log.error(
                        "source %s unreachable for %d parks in a row; skipping it for the rest "
                        "of this run",
                        source.name,
                        breaker_threshold,
                    )
            elif outcome == "ok":
                consecutive_unreachable[source.name] = 0
        results.append(result)
        if not result.ok:
            log.error("park %s: no source succeeded: %s", park.key, result.errors)
    return RunSummary(slot, results, dry_run=storage is None, outside_window=outside)
