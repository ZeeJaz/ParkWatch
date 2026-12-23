"""Queue-Times parser. Docs: https://queue-times.com/pages/api

Response: {"lands": [{"id", "name", "rides": [ride, ...]}, ...], "rides": [ride, ...]}
ride:     {"id": int, "name": str, "is_open": bool, "wait_time": int, "last_updated": ISO-8601 UTC}

Observed 2026-12-21: closed rides carry wait_time 0 and some parks nest every ride under a land,
so we read both `lands[].rides` and top-level `rides`.
"""

from __future__ import annotations

from typing import Any

from ops_index.config import Park
from ops_index.models import ParseError, ParseResult, Snapshot
from ops_index.sources.base import Source

NAME = "queue_times"
BASE = "https://queue-times.com"


def url(park: Park) -> str:
    if park.queue_times_id is None:
        raise ValueError(f"{park.key} has no Queue-Times ID; check park.covers() first")
    return f"{BASE}/parks/{park.queue_times_id}/queue_times.json"


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _ride(raw: Any, park: Park, polled_at: str) -> Snapshot | None:
    """None means malformed. The caller counts it so schema drift is visible, not silent."""
    if not isinstance(raw, dict):
        return None
    rid, name, is_open = raw.get("id"), raw.get("name"), raw.get("is_open")
    wait, updated = raw.get("wait_time"), raw.get("last_updated")
    if not _int(rid) or not isinstance(name, str) or not name or not isinstance(is_open, bool):
        return None
    if wait is not None and (not _int(wait) or wait < 0):
        return None
    if updated is not None and not isinstance(updated, str):
        return None
    return Snapshot(
        polled_at=polled_at,
        source=NAME,
        park_id=park.key,
        source_park_id=str(park.queue_times_id),
        ride_id=f"src:{NAME}:{rid}",
        source_ride_id=str(rid),
        ride_name=name,
        is_open=is_open,
        wait_minutes=wait if is_open else None,
        source_updated_at=updated,
        status_raw=None,
    )


def parse(payload: Any, park: Park, polled_at: str) -> ParseResult:
    if not isinstance(payload, dict) or ("lands" not in payload and "rides" not in payload):
        raise ParseError("Queue-Times: response has neither 'lands' nor 'rides'")
    lands = payload.get("lands") or []
    top_level = payload.get("rides") or []
    if not isinstance(lands, list) or not isinstance(top_level, list):
        raise ParseError("Queue-Times: 'lands' and 'rides' must be lists")
    candidates: list[Any] = []
    for land in lands:
        inner = land.get("rides") or [] if isinstance(land, dict) else []
        candidates.extend(inner if isinstance(inner, list) else [None])
    candidates.extend(top_level)

    rows: list[Snapshot] = []
    seen: set[str] = set()
    skipped = 0
    for raw in candidates:
        row = _ride(raw, park, polled_at)
        if row is None or row.source_ride_id in seen:
            skipped += 1
            continue
        seen.add(row.source_ride_id)
        rows.append(row)
    if not rows:
        raise ParseError(f"Queue-Times: no usable rides in response ({skipped} malformed)")
    return ParseResult(rows, skipped)


SOURCE = Source(NAME, url, parse)
