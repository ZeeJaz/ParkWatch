"""Source discovery and coverage check: `ops-index discover`.

Two jobs (ADR-009):
1. **Coverage of the parks we collect.** For every park in `config/parks.yaml`, confirm that each
   source still lists it *by the ID in config*, and record how many rides it lists and how many days
   of opening hours ThemeParks.wiki publishes. A park whose ID has disappeared from a source is the
   failure that matters, because collection would silently stop for it.
2. **Parks we don't collect yet.** Everything else Queue-Times lists, by region and operator
   group, for scope decisions. Presence is not a recommendation.

M0 matched parks by name. With 70 parks the names differ between sources too often (Magic Kingdom
is "Disney Magic Kingdom" on one and "Magic Kingdom Park" on the other), so the IDs in config are
now the source of truth. Names are only compared to flag a park a source may have renamed.

Politeness (CLAUDE.md "Collector safety"): descriptive User-Agent with the contact email, 10s
timeout, 1s between requests, backoff on 429/5xx. A failure at one park never stops the others,
and a request that fails is recorded as an error in the report, never filled in.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ops_index.config import REGIONS, Park, load_parks
from ops_index.http import HttpClient, SourceUnreachable, user_agent
from ops_index.sources.queue_times import BASE as QT_BASE
from ops_index.sources.themeparks_wiki import BASE as TW_BASE

SCHEDULE_WINDOW_DAYS = 30

# Queue-Times' "continent" values mapped to our regions. Middle Eastern countries sit under "Asia"
# on Queue-Times, so they are listed explicitly.
_QT_CONTINENT = {
    "Europe": "europe",
    "North America": "north_america",
    "South America": "south_america",
    "Asia": "asia",
    "Australia": "oceania",
    "Oceania": "oceania",
}
_QT_MIDDLE_EAST = frozenset({"Saudi Arabia", "United Arab Emirates", "Qatar", "Israel", "Turkey"})


def normalise(name: str) -> str:
    """Casefold, strip accents and drop punctuation/spaces, so 'Parc Astérix' == 'PARC ASTERIX'."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", stripped.casefold().replace("®", "").replace("™", ""))


# --------------------------------------------------------------------------------------
# Source park lists
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class QtPark:
    id: int
    name: str
    country: str
    group: str
    continent: str = ""

    @property
    def region(self) -> str:
        if self.country in _QT_MIDDLE_EAST:
            return "middle_east"
        return _QT_CONTINENT.get(self.continent, "unknown")


@dataclass(frozen=True)
class TwPark:
    id: str
    name: str
    destination_slug: str
    destination_name: str


def parse_qt_parks(payload: list[dict[str, Any]]) -> list[QtPark]:
    return [
        QtPark(int(p["id"]), p["name"], p.get("country", ""), group["name"], p.get("continent", ""))
        for group in payload
        for p in group.get("parks", [])
    ]


def parse_tw_destinations(payload: dict[str, Any]) -> list[TwPark]:
    return [
        TwPark(p["id"], p["name"], d.get("slug", ""), d.get("name", ""))
        for d in payload.get("destinations", [])
        for p in d.get("parks", [])
    ]


# --------------------------------------------------------------------------------------
# Per-park measurements
# --------------------------------------------------------------------------------------
def count_qt_rides(payload: dict[str, Any]) -> int:
    """Rides listed by Queue-Times: those inside lands plus any at the top level."""
    in_lands = sum(len(land.get("rides", [])) for land in payload.get("lands", []))
    return in_lands + len(payload.get("rides", []))


def count_tw_attractions(payload: dict[str, Any]) -> int:
    """ATTRACTION entities in a ThemeParks.wiki live response (shows/restaurants excluded)."""
    return sum(1 for e in payload.get("liveData", []) if e.get("entityType") == "ATTRACTION")


def count_tw_schedule_days(payload: dict[str, Any], today: date, window_days: int) -> int:
    """Distinct dates with an OPERATING entry in [today, today + window_days]."""
    end = today + timedelta(days=window_days)
    days = set()
    for entry in payload.get("schedule", []):
        if entry.get("type") != "OPERATING":
            continue
        try:
            d = date.fromisoformat(entry["date"])
        except (KeyError, ValueError):
            continue
        if today <= d <= end:
            days.add(d)
    return len(days)


@dataclass
class Row:
    park: Park
    qt: QtPark | None = None  # the Queue-Times entry with our configured ID, if it still exists
    tw: TwPark | None = None  # the ThemeParks.wiki entry with our configured ID, if it still exists
    qt_rides: int | None = None
    tw_attractions: int | None = None
    tw_schedule_days: int | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def missing_sources(self) -> list[str]:
        """Sources that config says list this park but which no longer do."""
        out = []
        if self.park.covers("queue_times") and self.qt is None:
            out.append("Queue-Times")
        if self.tw is None:
            out.append("ThemeParks.wiki")
        return out


def locate(park: Park, qt: Sequence[QtPark], tw: Sequence[TwPark]) -> Row:
    """Find this park in each source by its configured ID. Never by name."""
    by_qt = {p.id: p for p in qt}
    by_tw = {p.id: p for p in tw}
    return Row(
        park,
        qt=by_qt.get(park.queue_times_id) if park.queue_times_id is not None else None,
        tw=by_tw.get(park.themeparks_wiki_id),
    )


def renamed(row: Row) -> list[str]:
    """Source names that no longer resemble ours, for a human to check. Informational only."""
    ours = normalise(row.park.name)
    notes = []
    for label, entry in (("Queue-Times", row.qt), ("ThemeParks.wiki", row.tw)):
        if entry is None:
            continue
        theirs = normalise(entry.name)
        if theirs and theirs not in ours and ours not in theirs:
            notes.append(f"{label} calls it {entry.name!r}")
    return notes


# --------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------
def _cell(v: object) -> str:
    return "" if v is None else str(v)


def render_markdown(
    rows: Sequence[Row],
    qt_parks: Sequence[QtPark],
    region: str | None,
    generated_on: date,
) -> str:
    out: list[str] = [
        "# Source coverage",
        "",
        f"Generated by `ops-index discover` on **{generated_on.isoformat()}** from the live "
        "Queue-Times and ThemeParks.wiki endpoints"
        + (f", for region `{region}`" if region else "")
        + ". Regenerate it rather than editing by hand.",
        "",
        "How to read it:",
        "",
        "- Each park is looked up in each source **by the ID in `config/parks.yaml`**, not by "
        "name. A blank QT ID means Queue-Times doesn't list the park (by design in config).",
        "- **QT rides / TW attractions** count what the source lists today, not headline rides. "
        "TW counts only `ATTRACTION` entities.",
        f"- **TW schedule days**: dates with published opening hours in the next "
        f"{SCHEDULE_WINDOW_DAYS} days. `0` is normal for a park closed for the season.",
        "",
    ]
    for reg in sorted({r.park.region for r in rows}):
        group = sorted(
            (r for r in rows if r.park.region == reg), key=lambda r: (r.park.operator, r.park.name)
        )
        out += [
            f"## {reg.replace('_', ' ').title()} ({len(group)} parks)",
            "",
            "| Park | Country | Operator | QT ID | QT rides | TW attractions | TW schedule days |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in group:
            cells = [
                r.park.name,
                r.park.country,
                r.park.operator,
                _cell(r.park.queue_times_id),
                _cell(r.qt_rides),
                _cell(r.tw_attractions),
                _cell(r.tw_schedule_days),
            ]
            out.append("| " + " | ".join(cells) + " |")
        out.append("")

    missing = [r for r in rows if r.missing_sources]
    names = [(r, n) for r in rows if (n := renamed(r))]
    errors = [(r.park.name, e) for r in rows for e in r.errors]
    both = sum(1 for r in rows if r.qt and r.tw)
    tw_only = sum(1 for r in rows if r.tw and not r.park.covers("queue_times"))
    out += [
        f"**Summary:** {len(rows)} parks. Listed by both sources: {both}. "
        f"ThemeParks.wiki only, by design: {tw_only}. "
        f"No longer listed where config expects them: {len(missing)}.",
        "",
        "## Parks a source no longer lists",
        "",
    ]
    if missing:
        out += ["These need attention: collection from that source has stopped for them.", ""]
        out += [
            f"- **{r.park.name}** (`{r.park.key}`): not found in {', '.join(r.missing_sources)}."
            for r in missing
        ]
    else:
        out.append("None: every configured ID is still listed.")
    out += ["", "## Names that differ from ours", "", "For review only; matching is by ID.", ""]
    out += [f"- {r.park.name}: {'; '.join(n)}" for r, n in names] or ["None."]
    out += ["", "## Request errors", ""]
    if errors:
        out += ["These requests failed after retries; re-run before relying on them.", ""]
        out += [f"- {name}: {e}" for name, e in errors]
    else:
        out.append("None.")
    out.append("")

    collected = {r.park.queue_times_id for r in rows if r.park.queue_times_id is not None}
    extras = sorted(
        (p for p in qt_parks if p.id not in collected and (region is None or p.region == region)),
        key=lambda p: (p.region, p.group, p.name),
    )
    out += [
        "## Other parks Queue-Times lists that we don't collect",
        "",
        "For scope decisions. Presence here is not a recommendation, and ThemeParks.wiki coverage "
        "for these has not been checked. Water parks are out of scope (ADR-009).",
        "",
        "| Park | Country | Region | Operator group | QT ID |",
        "|---|---|---|---|---|",
    ]
    out += [f"| {p.name} | {p.country} | {p.region} | {p.group} | {p.id} |" for p in extras]
    out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
def build_rows(
    client: HttpClient,
    parks: Sequence[Park],
    qt_parks: Sequence[QtPark],
    tw_parks: Sequence[TwPark],
    today: date,
) -> list[Row]:
    rows: list[Row] = []
    for park in parks:
        row = locate(park, qt_parks, tw_parks)
        # A failure at one park must never stop the others.
        if row.qt:
            try:
                row.qt_rides = count_qt_rides(
                    client.get_json(f"{QT_BASE}/parks/{row.qt.id}/queue_times.json")
                )
            except SourceUnreachable as e:
                row.errors.append(f"Queue-Times rides: {e}")
        if row.tw:
            try:
                row.tw_attractions = count_tw_attractions(
                    client.get_json(f"{TW_BASE}/entity/{row.tw.id}/live")
                )
            except SourceUnreachable as e:
                row.errors.append(f"ThemeParks.wiki live: {e}")
            try:
                row.tw_schedule_days = count_tw_schedule_days(
                    client.get_json(f"{TW_BASE}/entity/{row.tw.id}/schedule"),
                    today,
                    SCHEDULE_WINDOW_DAYS,
                )
            except SourceUnreachable as e:
                row.errors.append(f"ThemeParks.wiki schedule: {e}")
        rows.append(row)
    return rows


def run_discover(
    output: Path,
    parks_path: Path = Path("config/parks.yaml"),
    region: str | None = None,
    client: HttpClient | None = None,
    today: date | None = None,
) -> int:
    """Exit 0 when every configured park is still listed, 1 when one isn't or a list is down,
    2 for a bad --region."""
    if region is not None and region not in REGIONS:
        print(f"error: region must be one of {', '.join(sorted(REGIONS))}")
        return 2
    client = client or HttpClient(user_agent(os.environ.get("CONTACT_EMAIL")))
    today = today or date.today()
    if "CONTACT_EMAIL" not in os.environ:
        print("warning: CONTACT_EMAIL is not set; the User-Agent has no contact address.")
    parks = [p for p in load_parks(parks_path) if region is None or p.region == region]

    try:
        qt_parks = parse_qt_parks(client.get_json(f"{QT_BASE}/parks.json"))
    except SourceUnreachable as e:
        print(f"error: Queue-Times park list unreachable ({e}). Nothing written.")
        return 1
    try:
        tw_parks = parse_tw_destinations(client.get_json(f"{TW_BASE}/destinations"))
    except SourceUnreachable as e:
        print(f"error: ThemeParks.wiki destinations unreachable ({e}). Nothing written.")
        return 1

    rows = build_rows(client, parks, qt_parks, tw_parks, today)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_markdown(rows, qt_parks, region, today), encoding="utf-8")
    print(f"Wrote {output} ({client.requests_made} requests, {len(rows)} parks).")
    for r in rows:
        if r.missing_sources:
            print(f"  NOT LISTED: {r.park.name} ({r.park.key}) in {', '.join(r.missing_sources)}")
    return 1 if any(r.missing_sources for r in rows) else 0
