"""One polling run: every configured park, from every source, written to storage.

Rules (CLAUDE.md "Collector safety"; PLAN §7 M1.3):
- One request per park per source per run. `HttpClient` keeps 1s between requests.
- A failure at one park (or one source) never stops the others.
- The raw response is stored *before* it is parsed, so a parser bug can be fixed and reprocessed.
- The run fails (non-zero exit) only if *every* park failed. A park counts as OK if at least one
  of its sources was stored. Partial failures are still listed in the summary and the log.
- `storage=None` is a dry run: it makes the live requests and parses, but writes nothing.

All files from one run share the slot of the run's start time (see storage.slot_for), while each
row's `polled_at` is the real time of its fetch.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from botocore.exceptions import BotoCoreError, ClientError

from ops_index.config import Park
from ops_index.http import HttpClient, SourceUnreachable
from ops_index.models import ParseError, format_polled_at
from ops_index.sources.base import Source
from ops_index.storage import Storage, slot_for

log = logging.getLogger("ops_index.collect")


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
        return 1 if self.results and not self.parks_ok else 0

    def render(self) -> str:
        lines = [
            f"collect {'(dry run) ' if self.dry_run else ''}slot={self.slot:%Y-%m-%dT%H:%MZ}: "
            f"{len(self.parks_ok)} parks OK, {len(self.parks_failed)} failed, "
            f"{self.total_rides} ride rows"
        ]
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
) -> None:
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
    except (SourceUnreachable, ParseError) as e:
        result.errors[source.name] = str(e)
    except (BotoCoreError, ClientError) as e:
        result.errors[source.name] = f"storage error: {type(e).__name__}: {e}"


def run_collect(
    parks: Sequence[Park],
    sources: Sequence[Source],
    client: HttpClient,
    storage: Storage | None,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
) -> RunSummary:
    started = now or datetime.now(UTC)
    clock = clock or (lambda: datetime.now(UTC))
    slot = slot_for(started)
    results: list[ParkResult] = []
    for park in parks:
        result = ParkResult(park.key)
        for source in sources:
            _collect_one(park, source, client, storage, slot, clock, result)
        results.append(result)
        if not result.ok:
            log.error("park %s: no source succeeded: %s", park.key, result.errors)
    return RunSummary(slot, results, dry_run=storage is None)
