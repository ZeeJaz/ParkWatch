"""K6 data completeness and the daily health check (PLAN §6 K6, §7 M1.6).

K6 = polls received / polls expected, per park per local day. Definitions used here:
- *Expected*: the 15-minute poll slots inside the park's operating window on its local date
  (`schedule.expected_slots`), the same rule the collector uses to decide whom to poll.
- *Received*: a slot counts if a parsed snapshot file for it exists in storage. Raw-response
  files are not counted. For the park figure a slot counts if **at least one** source stored it;
  each source's own completeness is reported beside it.
- A park-day **under 90%** is flagged (exactly 90% passes). Under K6 it would be excluded from
  the headline metrics. This module only reports; nothing is excluded or deleted here.
- A source below 90% for a park is flagged too, even when the park figure is fine, because the
  K2 cross-check between sources depends on both. Whether per-source gaps should affect K6
  itself is a methodology decision for the owner (ADR-006), not made here.

Which day? Each park's **most recent local day that has fully ended** when the check runs
(`last_complete_day`). Parks span UTC-8 to UTC+10, so one UTC "yesterday" would be unfinished in
some timezones and two days old in others. The report shows the day per park.

The window is the same `effective_window` the collector used (default 08:00-23:00 OR published
hours +/- 1h), with the schedule that was in force on each slot's UTC date (`schedules_for`). That
is how "expected" here matches "polled" there.

Counting is by object *key* (one cheap list call per source per UTC date), so the check never
downloads snapshot data.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ops_index.config import Park
from ops_index.schedule import WindowFn, default_window, effective_window, expected_slots
from ops_index.schedule_store import ScheduleLookup, schedules_for
from ops_index.storage import SLOT_MINUTES, Storage

THRESHOLD_PERCENT = 90  # PLAN §6 K6: park-days under 90% are excluded from headline metrics
MAX_RUNS_SHOWN = 6

_KEY_RE = re.compile(
    r"^raw/(?P<source>[a-z_]+)/(?P<y>\d{4})/(?P<m>\d{2})/(?P<d>\d{2})/"
    r"(?P<park>[a-z][a-z0-9_]*)/(?P<h>\d{2})(?P<mi>\d{2})\.jsonl\.gz$"
)

SOURCE_LABELS = {"queue_times": "Queue-Times", "themeparks_wiki": "ThemeParks.wiki"}


def parse_snapshot_key(key: str) -> tuple[str, str, datetime] | None:
    """(source, park_id, slot) for a snapshot key, or None for anything else."""
    m = _KEY_RE.match(key)
    if not m:
        return None
    try:
        slot = datetime(
            int(m["y"]), int(m["m"]), int(m["d"]), int(m["h"]), int(m["mi"]), tzinfo=UTC
        )
    except ValueError:
        return None
    return m["source"], m["park"], slot


@dataclass
class ParkHealth:
    park: Park
    expected: list[datetime]
    received_by_source: dict[str, set[datetime]]
    day: date | None = None  # the park's local date that was checked

    @property
    def received_any(self) -> set[datetime]:
        out: set[datetime] = set()
        for slots in self.received_by_source.values():
            out |= slots
        return out & set(self.expected)

    @property
    def missing(self) -> list[datetime]:
        got = self.received_any
        return [s for s in self.expected if s not in got]

    def source_received(self, source: str) -> int:
        return len(self.received_by_source.get(source, set()) & set(self.expected))

    @property
    def completeness(self) -> float | None:
        """None when nothing was expected (not a failure)."""
        if not self.expected:
            return None
        return len(self.received_any) / len(self.expected)

    def source_completeness(self, source: str) -> float | None:
        if not self.expected:
            return None
        return self.source_received(source) / len(self.expected)

    @property
    def below_threshold(self) -> bool:
        # Integer arithmetic: exactly 90% must pass, with no floating-point boundary to worry about.
        return bool(self.expected) and len(self.received_any) * 100 < THRESHOLD_PERCENT * len(
            self.expected
        )

    def sources_below_threshold(self, sources: Sequence[str]) -> list[str]:
        return [
            s
            for s in sources
            if self.expected
            and self.source_received(s) * 100 < THRESHOLD_PERCENT * len(self.expected)
        ]


@dataclass
class HealthReport:
    day: date
    parks: list[ParkHealth]
    sources: list[str]
    flagged: list[ParkHealth] = field(init=False)
    no_data: bool = field(init=False)

    def __post_init__(self) -> None:
        total_expected = sum(len(p.expected) for p in self.parks)
        total_received = sum(len(p.received_any) for p in self.parks)
        self.no_data = total_expected > 0 and total_received == 0
        self.flagged = [
            p for p in self.parks if p.below_threshold or p.sources_below_threshold(self.sources)
        ]

    @property
    def healthy(self) -> bool:
        return not self.no_data and not self.flagged

    @property
    def title(self) -> str:
        """`day` is the report's label: the latest local day checked (most parks' 'yesterday').
        Titles stay one per date, so the workflow's issue de-duplication still works."""
        if self.no_data:
            return f"Collector health: no data received on {self.day.isoformat()}"
        return f"Collector health: gaps on {self.day.isoformat()}"


def load_received(
    storage: Storage, sources: Sequence[str], dates: set[date]
) -> dict[tuple[str, str], set[datetime]]:
    """Slots present in storage, keyed by (source, park_id). One list call per source per date."""
    found: dict[tuple[str, str], set[datetime]] = {}
    for source in sources:
        for d in sorted(dates):
            prefix = f"raw/{source}/{d:%Y}/{d:%m}/{d:%d}/"
            for key in storage.list_keys(prefix):
                parsed = parse_snapshot_key(key)
                if parsed is None or parsed[0] != source:
                    continue
                found.setdefault((parsed[0], parsed[1]), set()).add(parsed[2])
    return found


def last_complete_day(park: Park, now: datetime) -> date:
    """The park's most recent local date whose local midnight-to-midnight has fully passed."""
    return (now.astimezone(ZoneInfo(park.timezone)) - timedelta(days=1)).date()


def _window_for(lookups: dict[date, ScheduleLookup]) -> WindowFn:
    """effective_window using the schedule stored for each slot's own UTC date."""

    def window(park: Park, slot: datetime) -> bool:
        lookup = lookups.get(slot.astimezone(UTC).date())
        record = lookup.schedules.get(park.key) if lookup else None
        return effective_window(park, slot, record)

    return window


def check_parks(
    storage: Storage,
    parks: Sequence[Park],
    sources: Sequence[str],
    days: dict[str, date],
    window: WindowFn | None = None,
) -> HealthReport:
    """Check each park on its own local date `days[park.key]`.

    With `window=None` the effective window is built from stored schedules, one lookup per UTC
    date the slots touch. Tests pass an explicit window to isolate the counting rules."""
    if window is None:
        utc_dates: set[date] = set()
        for p in parks:
            d = days[p.key]
            utc_dates |= {d - timedelta(days=1), d, d + timedelta(days=1)}
        lookups = {d: schedules_for(storage, parks, d) for d in sorted(utc_dates)}
        window = _window_for(lookups)
    expected = {p.key: expected_slots(p, days[p.key], window) for p in parks}
    dates = {s.date() for slots in expected.values() for s in slots}
    received = load_received(storage, sources, dates)
    results = [
        ParkHealth(
            park=p,
            expected=expected[p.key],
            received_by_source={s: received.get((s, p.key), set()) for s in sources},
            day=days[p.key],
        )
        for p in parks
    ]
    label = max(days.values()) if days else date.min
    return HealthReport(label, results, list(sources))


def check_day(
    storage: Storage,
    parks: Sequence[Park],
    sources: Sequence[str],
    day: date,
    window: WindowFn = default_window,
) -> HealthReport:
    """Every park on the same local date `day` (used for an explicit --date)."""
    return check_parks(storage, parks, sources, {p.key: day for p in parks}, window)


def check_latest(
    storage: Storage,
    parks: Sequence[Park],
    sources: Sequence[str],
    now: datetime,
) -> HealthReport:
    """The automatic daily check: each park's last complete local day, effective window."""
    return check_parks(storage, parks, sources, {p.key: last_complete_day(p, now) for p in parks})


def default_check_date(now: datetime | None = None) -> date:
    """Yesterday (UTC date). Kept for --not-before comparisons and the report label only; the
    automatic check uses each park's own `last_complete_day`."""
    return ((now or datetime.now(UTC)).astimezone(UTC) - timedelta(days=1)).date()


def _fmt_pct(c: float | None) -> str:
    return "n/a" if c is None else f"{c * 100:.1f}%"


def _runs(missing: list[datetime], tz: ZoneInfo) -> list[str]:
    """Consecutive missing slots as 'HH:MM-HH:MM (N polls)' in the park's local time."""
    if not missing:
        return []
    runs: list[list[datetime]] = [[missing[0]]]
    for s in missing[1:]:
        if s - runs[-1][-1] == timedelta(minutes=SLOT_MINUTES):
            runs[-1].append(s)
        else:
            runs.append([s])
    out = []
    for r in runs:
        a, b = r[0].astimezone(tz), r[-1].astimezone(tz)
        span = a.strftime("%H:%M") if len(r) == 1 else f"{a:%H:%M}-{b:%H:%M}"
        out.append(f"{span} ({len(r)} poll{'s' if len(r) != 1 else ''})")
    return out


def render_report(report: HealthReport) -> str:
    """Markdown for the GitHub issue. The first line is the title. Posted to a public repo, so it
    contains only our own collection counts: no raw data, no secrets."""
    lines = [f"# {report.title}", ""]
    n_flagged = len(report.flagged)
    if report.no_data:
        lines += [
            "**No snapshots at all were found in storage for this day.** Check the Collect "
            "workflow runs, the R2 credentials and whether GitHub disabled the schedule.",
            "",
        ]
    park_days = sorted({p.day for p in report.parks if p.day is not None})
    if len(park_days) > 1:
        day_text = (
            f"Days checked: each park's last complete local day "
            f"({park_days[0].isoformat()} to {park_days[-1].isoformat()}, see the Day column)."
        )
    else:
        day_text = f"Day checked: **{report.day.isoformat()}** (each park's local date)."
    lines += [
        f"{day_text} {len(report.parks)} parks checked, {n_flagged} flagged.",
        "",
        "These figures describe **ParkWatch's own data collection**, not how any park is "
        "running. Under K6 a park-day below 90% is excluded from headline metrics.",
        "",
        "| Park | Day | Expected | Received | Completeness | "
        + " | ".join(SOURCE_LABELS.get(s, s) for s in report.sources)
        + " | Flag |",
        "|---|---|---|---|---|" + "---|" * len(report.sources) + "---|",
    ]
    for p in report.parks:
        bad_sources = p.sources_below_threshold(report.sources)
        if p.below_threshold:
            flag = "below 90%: excluded under K6"
        elif bad_sources:
            flag = "source gap: " + ", ".join(SOURCE_LABELS.get(s, s) for s in bad_sources)
        else:
            flag = ""
        cells = [
            p.park.name,
            (p.day or report.day).isoformat(),
            str(len(p.expected)),
            str(len(p.received_any)),
            _fmt_pct(p.completeness),
            *[f"{p.source_received(s)}/{len(p.expected)}" for s in report.sources],
            flag,
        ]
        lines.append("| " + " | ".join(cells) + " |")
    gaps = [p for p in report.parks if p.missing and p in report.flagged]
    if gaps:
        lines += ["", "## Missing polls (local time, any source)", ""]
        for p in gaps:
            runs = _runs(p.missing, ZoneInfo(p.park.timezone))
            shown = ", ".join(runs[:MAX_RUNS_SHOWN])
            more = len(runs) - MAX_RUNS_SHOWN
            lines.append(
                f"- **{p.park.name}**: {shown}" + (f", and {more} more gaps" if more > 0 else "")
            )
    lines += [
        "",
        "Expected = 15-minute poll slots inside the park's operating window: the default "
        "08:00-23:00 local, or the published opening hours +/- 1 hour where they reach further. "
        "Received = parsed snapshot files in storage for that slot. A park counts a slot "
        "as received if either source stored it. Generated by `ops-index health`.",
    ]
    return "\n".join(lines) + "\n"
