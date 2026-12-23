"""One polling run: every configured park, from every source, written to storage.

Rules (CLAUDE.md "Collector safety"; PLAN §7 M1.3, M1.4):
- One request per park per source per run, 1s apart *per source*. The sources run in parallel,
  one thread each, and each thread has its own `HttpClient` (see `HttpClient.clone`), so every
  host still sees one request at a time, 1s apart. This halves run time (ADR-009), which matters
  once dozens of parks are open at once. Within a source, parks are polled in config order.
- A park a source doesn't list (no ID for it) is skipped for that source and reported as
  "not covered", never as a failure.
- A failure at one park (or one source) never stops the others.
- The raw response is stored *before* it is parsed, so a parser bug can be fixed and reprocessed.
- Parks outside their operating window for this slot are not polled at all (see schedule.py).
  They are reported as "outside window", never as failures.
- The run fails (non-zero exit) only if *every polled* park failed. A park counts as OK if at
  least one of its sources was stored. Partial failures are still listed in the summary.
- `storage=None` is a dry run: it makes the live requests and parses, but writes nothing.

Two guards, per source, keep a slow or dead source from starving the other parks inside the
workflow's time limit. A failing request already costs about 54s (4 attempts x 10s timeout, plus
2+4+8s backoff), so without them a dead source would take many minutes and the job would be
killed mid-run, leaving later parks unpolled and no summary printed. Because each source has its
own thread, a dead source can't slow the other one down.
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
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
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

RUN_DEADLINE_S = 480.0  # workflow limit is 600s; leaves room for setup and one in-flight request
BREAKER_THRESHOLD = 3

Outcome = Literal["ok", "unreachable", "error"]
WindowFn = Callable[[Park, datetime], bool]


@dataclass
class ParkResult:
    park_id: str
    rides_by_source: dict[str, int] = field(default_factory=dict)
    skipped_by_source: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)  # source -> reason
    not_covered: list[str] = field(default_factory=list)  # sources that don't list this park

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
        not_covered = sorted({src for r in self.results for src in r.not_covered})
        for src in not_covered:
            n = sum(src in r.not_covered for r in self.results)
            lines.append(f"  NOTE {src}: does not list {n} polled park{'s' if n != 1 else ''}")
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


def _run_source(
    source: Source,
    polled: Sequence[Park],
    results: dict[str, ParkResult],
    lock: threading.Lock,
    client: HttpClient,
    storage: Storage | None,
    slot: datetime,
    clock: Callable[[], datetime],
    monotonic: Callable[[], float],
    began: float,
    deadline_s: float,
    breaker_threshold: int,
) -> None:
    """One source's pass over every polled park, run in its own thread.

    Writes to `results` go through `lock`, because both source threads add to the same
    ParkResult. Everything else here (the breaker count, the client) belongs to this thread alone.
    """
    consecutive_unreachable = 0
    deadline_logged = False
    for park in polled:
        result = results[park.key]
        if not park.covers(source.name):
            with lock:
                result.not_covered.append(source.name)
            continue
        if monotonic() - began > deadline_s:
            if not deadline_logged:
                log.error(
                    "source %s: run deadline of %.0fs exceeded; skipping remaining parks",
                    source.name,
                    deadline_s,
                )
                deadline_logged = True
            with lock:
                result.errors[source.name] = "skipped: run deadline exceeded"
            continue
        if consecutive_unreachable >= breaker_threshold:
            with lock:
                result.errors[source.name] = "skipped: source unreachable, skipped for this run"
            continue
        scratch = ParkResult(park.key)
        outcome = _collect_one(park, source, client, storage, slot, clock, scratch)
        with lock:
            result.rides_by_source.update(scratch.rides_by_source)
            result.skipped_by_source.update(scratch.skipped_by_source)
            result.errors.update(scratch.errors)
        if outcome == "unreachable":
            consecutive_unreachable += 1
            if consecutive_unreachable == breaker_threshold:
                log.error(
                    "source %s unreachable for %d parks in a row; skipping it for the rest "
                    "of this run",
                    source.name,
                    breaker_threshold,
                )
        elif outcome == "ok":
            consecutive_unreachable = 0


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
    """Poll every park inside its window from every source. `client` is a template: each source
    gets its own `client.clone()`, so request pacing is per source (see the module docstring)."""
    started = now or datetime.now(UTC)
    clock = clock or (lambda: datetime.now(UTC))
    slot = slot_for(started)
    began = monotonic()
    polled = [p for p in parks if window(p, slot)]
    outside = [p.key for p in parks if p not in polled]
    results = {p.key: ParkResult(p.key) for p in polled}
    lock = threading.Lock()

    if polled:
        with ThreadPoolExecutor(max_workers=len(sources), thread_name_prefix="source") as pool:
            futures = [
                pool.submit(
                    _run_source,
                    source,
                    polled,
                    results,
                    lock,
                    client.clone(),
                    storage,
                    slot,
                    clock,
                    monotonic,
                    began,
                    deadline_s,
                    breaker_threshold,
                )
                for source in sources
            ]
            for future in futures:
                future.result()  # re-raises an unexpected bug instead of hiding it

    ordered = [results[p.key] for p in polled]
    for r in ordered:
        if not r.ok:
            log.error("park %s: no source succeeded: %s", r.park_id, r.errors)
    return RunSummary(slot, ordered, dry_run=storage is None, outside_window=outside)
