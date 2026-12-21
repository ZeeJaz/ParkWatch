"""M0.2 source discovery: match candidate parks against each source and write a coverage matrix.

Design notes
- Matching, parsing and rendering are pure functions so they can be tested against recorded
  fixtures. Only `HttpClient` touches the network.
- Nothing here is invented: a park that cannot be matched is listed as unmatched, and a request
  that fails is recorded as an error in the matrix, never filled in.
- Politeness (AGENTS.md "Collector safety"): descriptive User-Agent with the contact email,
  10s timeout, 1s delay between requests, back off on 429/5xx.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ops_index import __version__

QT_BASE = "https://queue-times.com"
TW_BASE = "https://api.themeparks.wiki/v1"
SCHEDULE_WINDOW_DAYS = 30
REQUEST_DELAY_S = 1.0
TIMEOUT_S = 10
MAX_RETRIES = 3


# --------------------------------------------------------------------------------------
# Candidate parks (PLAN §7 M0 table). Source names are aliases we accept; matching is on
# the normalised full name, never a substring, so "Legoland Billund" cannot match Windsor.
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Candidate:
    key: str
    name: str
    country: str
    winter_ops: str  # as stated in PLAN.md; not verified by this script
    qt_names: tuple[str, ...]
    tw_names: tuple[str, ...]
    tw_destination: str | None = None  # TW destination slug, to disambiguate shared names
    search_hint: str = ""  # token used to list near-misses when nothing matches


CANDIDATES: tuple[Candidate, ...] = (
    Candidate(
        "thorpe_park", "Thorpe Park", "UK", "No", ("Thorpe Park",), ("Thorpe Park",), None, "thorpe"
    ),
    Candidate(
        "alton_towers",
        "Alton Towers",
        "UK",
        "No",
        ("Alton Towers",),
        ("Alton Towers",),
        None,
        "alton",
    ),
    Candidate(
        "chessington",
        "Chessington World of Adventures",
        "UK",
        "No",
        ("Chessington World of Adventures",),
        ("Chessington World of Adventures",),
        None,
        "chessington",
    ),
    Candidate(
        "legoland_windsor",
        "Legoland Windsor",
        "UK",
        "No",
        ("Legoland Windsor",),
        ("Legoland Windsor",),
        None,
        "windsor",
    ),
    Candidate(
        "paultons_park",
        "Paultons Park",
        "UK",
        "No",
        ("Paultons Park",),
        ("Paultons Park",),
        None,
        "paultons",
    ),
    Candidate(
        "blackpool_pleasure_beach",
        "Blackpool Pleasure Beach",
        "UK",
        "No",
        ("Blackpool Pleasure Beach",),
        ("Blackpool Pleasure Beach",),
        None,
        "blackpool",
    ),
    Candidate(
        "drayton_manor",
        "Drayton Manor",
        "UK",
        "No",
        ("Drayton Manor",),
        ("Drayton Manor",),
        None,
        "drayton",
    ),
    Candidate(
        "disneyland_paris",
        "Disneyland Park (Paris)",
        "FR",
        "Yes",
        ("Disneyland Park Paris",),
        ("Disneyland Park",),
        "dlp",
        "disneyland",
    ),
    Candidate(
        "disney_adventure_world",
        "Walt Disney Studios Park (Paris; now Disney Adventure World)",
        "FR",
        "Yes",
        ("Disney Adventure World Paris", "Walt Disney Studios Park"),
        ("Disney Adventure World", "Walt Disney Studios Park"),
        "dlp",
        "adventure world",
    ),
    Candidate(
        "parc_asterix",
        "Parc Astérix",
        "FR",
        "Partial",
        ("Parc Asterix",),
        ("Parc Asterix",),
        None,
        "asterix",
    ),
    Candidate("efteling", "Efteling", "NL", "Yes", ("Efteling",), ("Efteling",), None, "efteling"),
    Candidate(
        "phantasialand",
        "Phantasialand",
        "DE",
        "Yes",
        ("Phantasialand",),
        ("Phantasialand",),
        None,
        "phantasia",
    ),
    Candidate(
        "europa_park",
        "Europa-Park",
        "DE",
        "Yes",
        ("Europa-Park",),
        ("Europa-Park",),
        "europapark",
        "europa",
    ),
    Candidate(
        "heide_park", "Heide Park", "DE", "No", ("Heide Park",), ("Heide Park",), None, "heide"
    ),
    Candidate(
        "portaventura_park",
        "PortAventura Park",
        "ES",
        "Partial",
        ("PortAventura Park",),
        ("PortAventura Park",),
        "portaventuraworld",
        "portaventura",
    ),
    Candidate(
        "liseberg", "Liseberg", "SE", "Christmas", ("Liseberg",), ("Liseberg",), None, "liseberg"
    ),
    Candidate(
        "gardaland", "Gardaland", "IT", "Partial", ("Gardaland",), ("Gardaland",), None, "gardaland"
    ),
    Candidate(
        "toverland",
        "Toverland",
        "NL",
        "Partial",
        ("Toverland",),
        ("Attractiepark Toverland", "Toverland"),
        None,
        "toverland",
    ),
)


def normalise(name: str) -> str:
    """Casefold, strip accents and drop punctuation/spaces, so 'Parc Astérix' == 'PARC ASTERIX'."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", stripped.casefold().replace("®", "").replace("™", ""))


# --------------------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class QtPark:
    id: int
    name: str
    country: str
    group: str


@dataclass(frozen=True)
class TwPark:
    id: str
    name: str
    destination_slug: str
    destination_name: str


def parse_qt_parks(payload: list[dict[str, Any]]) -> list[QtPark]:
    return [
        QtPark(int(p["id"]), p["name"], p.get("country", ""), group["name"])
        for group in payload
        for p in group.get("parks", [])
    ]


def parse_tw_destinations(payload: dict[str, Any]) -> list[TwPark]:
    return [
        TwPark(p["id"], p["name"], d.get("slug", ""), d.get("name", ""))
        for d in payload.get("destinations", [])
        for p in d.get("parks", [])
    ]


def match_qt(candidate: Candidate, parks: list[QtPark]) -> QtPark | None:
    wanted = {normalise(n) for n in candidate.qt_names}
    hits = [p for p in parks if normalise(p.name) in wanted]
    return hits[0] if len(hits) == 1 else None


def match_tw(candidate: Candidate, parks: list[TwPark]) -> TwPark | None:
    wanted = {normalise(n) for n in candidate.tw_names}
    hits = [
        p
        for p in parks
        if normalise(p.name) in wanted
        and (candidate.tw_destination is None or p.destination_slug == candidate.tw_destination)
    ]
    return hits[0] if len(hits) == 1 else None


def near_misses(candidate: Candidate, qt: list[QtPark], tw: list[TwPark]) -> dict[str, list[str]]:
    """Names containing the search hint, shown so a human can judge an unmatched park."""
    hint = normalise(candidate.search_hint)
    if not hint:
        return {"queue_times": [], "themeparks_wiki": []}
    return {
        "queue_times": [f"{p.name} (id {p.id})" for p in qt if hint in normalise(p.name)],
        "themeparks_wiki": [
            f"{p.name} [{p.destination_slug}]"
            for p in tw
            if hint in normalise(p.name + p.destination_name)
        ],
    }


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
    candidate: Candidate
    qt: QtPark | None = None
    tw: TwPark | None = None
    qt_rides: int | None = None
    tw_attractions: int | None = None
    tw_schedule_days: int | None = None
    errors: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------
class SourceUnreachable(RuntimeError):
    pass


def user_agent(contact: str | None) -> str:
    who = contact if contact else "contact email not configured; set CONTACT_EMAIL"
    return f"EuropeanParksOpsIndex/{__version__} (independent research; {who})"


class HttpClient:
    """GET JSON with a 1s gap between requests, a 10s timeout, and backoff on 429/5xx."""

    def __init__(
        self,
        ua: str,
        sleep: Callable[[float], None] = time.sleep,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        self.ua = ua
        self._sleep = sleep
        self._open = opener
        self._last = 0.0
        self.requests_made = 0

    def get_json(self, url: str) -> Any:
        last_err: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            wait = REQUEST_DELAY_S - (time.monotonic() - self._last)
            if self._last and wait > 0:
                self._sleep(wait)
            if attempt:
                self._sleep(2.0**attempt)  # 2s, 4s, 8s
            req = urllib.request.Request(
                url, headers={"User-Agent": self.ua, "Accept": "application/json"}
            )
            self._last = time.monotonic()
            self.requests_made += 1
            try:
                with self._open(req, timeout=TIMEOUT_S) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 429 or e.code >= 500:
                    continue
                raise SourceUnreachable(f"{url}: HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last_err = e
                continue
        raise SourceUnreachable(f"{url}: {last_err}")


# --------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------
def _cell(v: object) -> str:
    return "n/a" if v is None else str(v)


def render_markdown(
    rows: list[Row],
    qt_parks: list[QtPark],
    tw_parks: list[TwPark],
    generated_on: date,
) -> str:
    out: list[str] = []
    out.append("# Source coverage matrix")
    out.append("")
    out.append(
        f"Generated by `ops-index discover` on **{generated_on.isoformat()}** from the live "
        "Queue-Times and ThemeParks.wiki endpoints. Regenerate it rather than editing by hand."
    )
    out.append("")
    out.append("How to read it:")
    out.append("")
    out.append(
        "- **QT ID / TW park ID**: the source's own identifier for the park. Blank means no match "
        "by normalised name (see *Unmatched parks* below)."
    )
    out.append(
        "- **QT rides / TW attractions**: how many rides the source lists *right now*. These are "
        "source counts, not headline-ride counts; `headline` is decided in M2. TW counts only "
        "`ATTRACTION` entities (not restaurants or shows)."
    )
    out.append(
        f"- **TW schedule days**: distinct dates with an `OPERATING` entry in the next "
        f"{SCHEDULE_WINDOW_DAYS} days. `0` means none was published for the window. For a park "
        "closed for the season this is expected and says nothing about whether the source will "
        "publish a schedule once the season is announced."
    )
    out.append("- **Winter ops** is as stated in PLAN.md and has not been verified here.")
    out.append("")
    out.append(
        "| Park | Country | Winter ops (plan) | QT ID | TW park ID "
        "| QT rides | TW attractions | TW schedule days |"
    )
    out.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        out.append(
            "| "
            + " | ".join(
                [
                    r.candidate.name,
                    r.candidate.country,
                    r.candidate.winter_ops,
                    _cell(r.qt.id if r.qt else None).replace("n/a", ""),
                    f"`{r.tw.id}`" if r.tw else "",
                    _cell(r.qt_rides) if r.qt else "",
                    _cell(r.tw_attractions) if r.tw else "",
                    _cell(r.tw_schedule_days) if r.tw else "",
                ]
            )
            + " |"
        )
    out.append("")

    both = sum(1 for r in rows if r.qt and r.tw)
    qt_only = sum(1 for r in rows if r.qt and not r.tw)
    tw_only = sum(1 for r in rows if r.tw and not r.qt)
    neither = sum(1 for r in rows if not r.qt and not r.tw)
    out.append(
        f"**Summary:** {len(rows)} candidates. Both sources: {both}. Queue-Times only: {qt_only}. "
        f"ThemeParks.wiki only: {tw_only}. Neither: {neither}."
    )
    out.append("")

    out.append("## Unmatched parks")
    out.append("")
    unmatched = [r for r in rows if not r.qt or not r.tw]
    if not unmatched:
        out.append("None: every candidate matched in both sources.")
    else:
        for r in unmatched:
            missing = [s for s, v in (("Queue-Times", r.qt), ("ThemeParks.wiki", r.tw)) if not v]
            out.append(f"- **{r.candidate.name}**: no match in {' and '.join(missing)}.")
            nm = near_misses(r.candidate, qt_parks, tw_parks)
            for label, key, absent in (
                ("Queue-Times", "queue_times", r.qt is None),
                ("ThemeParks.wiki", "themeparks_wiki", r.tw is None),
            ):
                if absent:
                    found = nm[key]
                    out.append(
                        f"  - Possible near-misses in {label}: "
                        f"{'; '.join(found) if found else 'none found'}."
                    )
    out.append("")

    errors = [(r.candidate.name, e) for r in rows for e in r.errors]
    out.append("## Request errors")
    out.append("")
    if not errors:
        out.append("None.")
    else:
        out.append(
            "These requests failed after retries; the affected cells above show `n/a`. "
            "Re-run before relying on them."
        )
        out.append("")
        for name, e in errors:
            out.append(f"- {name}: {e}")
    out.append("")

    matched_ids = {r.qt.id for r in rows if r.qt}
    extras = sorted(
        (p for p in qt_parks if p.id not in matched_ids and p.country in _EUROPE_COUNTRIES),
        key=lambda p: (p.country, p.name),
    )
    out.append("## Other European parks Queue-Times lists (not in the candidate table)")
    out.append("")
    out.append(
        "For the park-list decision at Gate 0. Presence here is not a recommendation; "
        "ThemeParks.wiki coverage for these has not been checked."
    )
    out.append("")
    out.append("| Park | Country | Operator group | QT ID |")
    out.append("|---|---|---|---|")
    for p in extras:
        out.append(f"| {p.name} | {p.country} | {p.group} | {p.id} |")
    out.append("")
    return "\n".join(out)


_EUROPE_COUNTRIES = frozenset(
    {
        "England", "Scotland", "Wales", "Northern Ireland", "Ireland", "France", "Germany",
        "Netherlands", "Belgium", "Spain", "Italy", "Sweden", "Denmark", "Norway", "Finland",
        "Poland", "Austria", "Switzerland", "Portugal", "Czech Republic", "Hungary",
    }
)  # fmt: skip


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
def build_rows(
    client: HttpClient,
    qt_parks: list[QtPark],
    tw_parks: list[TwPark],
    today: date,
) -> list[Row]:
    rows: list[Row] = []
    for cand in CANDIDATES:
        row = Row(cand, qt=match_qt(cand, qt_parks), tw=match_tw(cand, tw_parks))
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


def run_discover(output: Path, client: HttpClient | None = None, today: date | None = None) -> int:
    client = client or HttpClient(user_agent(os.environ.get("CONTACT_EMAIL")))
    today = today or date.today()
    if "CONTACT_EMAIL" not in os.environ:
        print("warning: CONTACT_EMAIL is not set; the User-Agent has no contact address.")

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

    rows = build_rows(client, qt_parks, tw_parks, today)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_markdown(rows, qt_parks, tw_parks, today), encoding="utf-8")
    print(f"Wrote {output} ({client.requests_made} requests).")
    for r in rows:
        if not r.qt or not r.tw:
            print(
                f"  unmatched: {r.candidate.name} "
                f"(QT={'yes' if r.qt else 'no'}, TW={'yes' if r.tw else 'no'})"
            )
    return 0
