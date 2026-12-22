"""The raw snapshot row (PLAN §5.1) and helpers shared by the sources, storage and collector."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime


class ParseError(ValueError):
    """A source response could not be turned into snapshots (schema drift, empty park, bad ID)."""


@dataclass(frozen=True)
class Snapshot:
    """One ride at one poll. Field order is the on-disk order (PLAN §5.1).

    `wait_minutes` is the *posted* wait. It is None when the ride is not open or the source gives
    no wait, because a closed ride has no posted wait (Queue-Times reports 0 for closed rides,
    which would otherwise be mistaken for a real 0-minute wait).
    """

    polled_at: str
    source: str
    park_id: str
    source_park_id: str
    ride_id: str
    source_ride_id: str
    ride_name: str
    is_open: bool
    wait_minutes: int | None
    source_updated_at: str | None
    status_raw: str | None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, line: str) -> Snapshot:
        return cls(**json.loads(line))


@dataclass(frozen=True)
class ParseResult:
    rows: list[Snapshot]
    skipped: int = 0  # rides dropped as malformed or duplicated; surfaced in the run summary


def require_utc(dt: datetime) -> datetime:
    """Timezone-explicit UTC, truncated to the second. Naive datetimes are rejected."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("polled_at must be timezone-aware")
    return dt.astimezone(UTC).replace(microsecond=0)


def format_polled_at(dt: datetime) -> str:
    return require_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")
