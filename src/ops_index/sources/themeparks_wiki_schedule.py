"""ThemeParks.wiki schedule parser. Endpoint: GET /v1/entity/{parkId}/schedule

Response: {"id", "name", "timezone", "schedule": [entry, ...]}
entry:    {"date": "YYYY-MM-DD", "type": "OPERATING", "openingTime": ISO-8601 with offset,
           "closingTime": ISO-8601 with offset, "description": str (optional)}

Observed 2026-12-23 across all 17 parks (see tests/fixtures/tw_schedule_*.json):
- About 30 days ahead from today, never past dates. A closed-for-season park returns an empty list
  (Thorpe, Blackpool, Heide), which is a valid answer and not an error.
- Types seen: OPERATING (324 - 78 = 246 entries) and EXTRA_HOURS (78: Disney "Extra Magic Hours",
  Europa-Park "Open To Hotel Guests"). The API documentation could not be fetched, so any other
  type is kept as given and ignored for operating windows.
- A date can be missing inside the published range (Europa-Park 24 and 25 December). Whether that
  means closed or unpublished is not stated, so the collector treats it as "no schedule".
- closingTime can be on the next date (Disneyland Paris closes 01:00 on 1 January for 31 December).
- Never more than one OPERATING entry per park per date so far, but several are allowed here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ops_index.config import Park
from ops_index.models import ParseError, ScheduleEntry
from ops_index.sources.themeparks_wiki import BASE

MAX_ENTRY_HOURS = 24


def url(park: Park) -> str:
    return f"{BASE}/entity/{park.themeparks_wiki_id}/schedule"


@dataclass(frozen=True)
class ScheduleParse:
    entries: tuple[ScheduleEntry, ...]
    skipped: int = 0  # malformed or duplicate entries, surfaced in the run summary


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def _entry(raw: Any) -> ScheduleEntry | None:
    """None means malformed. Naive timestamps are rejected rather than assumed to be local."""
    if not isinstance(raw, dict):
        return None
    day, kind = raw.get("date"), raw.get("type")
    opens, closes = _aware(raw.get("openingTime")), _aware(raw.get("closingTime"))
    if not isinstance(day, str) or not isinstance(kind, str) or not kind:
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    if (
        opens is None
        or closes is None
        or not timedelta(0) < closes - opens <= timedelta(hours=MAX_ENTRY_HOURS)
    ):
        return None
    note = raw.get("description")
    return ScheduleEntry(
        date=day,
        type=kind,
        opens_at_local=str(raw["openingTime"]),
        closes_at_local=str(raw["closingTime"]),
        notes=note if isinstance(note, str) and note else None,
    )


def parse(payload: Any, park: Park) -> ScheduleParse:
    if not isinstance(payload, dict) or not isinstance(payload.get("schedule"), list):
        raise ParseError("ThemeParks.wiki schedule: response has no 'schedule' list")
    if payload.get("id") != park.themeparks_wiki_id:
        raise ParseError(
            f"ThemeParks.wiki schedule: response is for {payload.get('id')!r}, "
            f"expected {park.themeparks_wiki_id!r}"
        )
    entries: list[ScheduleEntry] = []
    seen: set[ScheduleEntry] = set()
    skipped = 0
    for raw in payload["schedule"]:
        entry = _entry(raw)
        if entry is None or entry in seen:
            skipped += 1
            continue
        seen.add(entry)
        entries.append(entry)
    return ScheduleParse(tuple(entries), skipped)
