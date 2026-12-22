"""ThemeParks.wiki parser. Endpoint: GET /v1/entity/{parkId}/live

Response: {"id", "name", "timezone", "liveData": [entity, ...]}
entity:   {"id", "name", "entityType", "status", "lastUpdated",
           "queue": {"STANDBY": {"waitTime": int | null}, ...}}

Only ATTRACTION entities are rides; restaurants and shows are ignored. Observed 2026-12-21:
- `queue` can be absent (walkthroughs) and `STANDBY.waitTime` can be null on an OPERATING ride.
- Closed rides report `lastUpdated` values days old, so `source_updated_at` is kept as given.
- `status` is OPERATING, DOWN, CLOSED or REFURBISHMENT. Only OPERATING counts as open.
"""

from __future__ import annotations

from typing import Any

from ops_index.config import Park
from ops_index.models import ParseError, ParseResult, Snapshot
from ops_index.sources.base import Source

NAME = "themeparks_wiki"
BASE = "https://api.themeparks.wiki/v1"
OPEN_STATUS = "OPERATING"


def url(park: Park) -> str:
    return f"{BASE}/entity/{park.themeparks_wiki_id}/live"


def _entity(raw: dict[str, Any], park: Park, polled_at: str) -> Snapshot | None:
    rid, name, status = raw.get("id"), raw.get("name"), raw.get("status")
    updated = raw.get("lastUpdated")
    if not isinstance(rid, str) or not rid or not isinstance(name, str) or not name:
        return None
    if not isinstance(status, str) or not status:
        return None
    if updated is not None and not isinstance(updated, str):
        return None
    queue = raw.get("queue")
    standby = queue.get("STANDBY") if isinstance(queue, dict) else None
    wait = standby.get("waitTime") if isinstance(standby, dict) else None
    if wait is not None and (isinstance(wait, bool) or not isinstance(wait, int) or wait < 0):
        return None
    is_open = status == OPEN_STATUS
    return Snapshot(
        polled_at=polled_at,
        source=NAME,
        park_id=park.key,
        source_park_id=park.themeparks_wiki_id,
        ride_id=f"src:{NAME}:{rid}",
        source_ride_id=rid,
        ride_name=name,
        is_open=is_open,
        wait_minutes=wait if is_open else None,
        source_updated_at=updated,
        status_raw=status,
    )


def parse(payload: Any, park: Park, polled_at: str) -> ParseResult:
    if not isinstance(payload, dict) or not isinstance(payload.get("liveData"), list):
        raise ParseError("ThemeParks.wiki: response has no 'liveData' list")
    if payload.get("id") != park.themeparks_wiki_id:
        # Guards against storing another park's rides under this park's ID.
        raise ParseError(
            f"ThemeParks.wiki: response is for {payload.get('id')!r}, "
            f"expected {park.themeparks_wiki_id!r}"
        )
    rows: list[Snapshot] = []
    seen: set[str] = set()
    skipped = 0
    for raw in payload["liveData"]:
        if not isinstance(raw, dict) or raw.get("entityType") != "ATTRACTION":
            continue
        row = _entity(raw, park, polled_at)
        if row is None or row.source_ride_id in seen:
            skipped += 1
            continue
        seen.add(row.source_ride_id)
        rows.append(row)
    if not rows:
        raise ParseError(
            f"ThemeParks.wiki: no usable attractions in response ({skipped} malformed)"
        )
    return ParseResult(rows, skipped)


SOURCE = Source(NAME, url, parse)
