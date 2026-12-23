"""Load and validate config/parks.yaml.

Fails loudly on anything malformed: a typo in a park ID would otherwise show up weeks later as a
silent gap in the data. `key` becomes the `park_id` in storage paths, so it is restricted to
characters that are safe in an object key.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")  # ISO 3166-1 alpha-2
NOT_ISO = {"UK": "GB", "EL": "GR"}  # common codes that are not ISO 3166-1
REGIONS = frozenset({"europe", "north_america", "south_america", "asia", "middle_east", "oceania"})


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Park:
    key: str
    name: str
    country: str
    queue_times_id: int | None  # None: Queue-Times does not list this park
    themeparks_wiki_id: str
    timezone: str
    latitude: float
    longitude: float
    region: str = "europe"
    operator: str = ""
    season: Any = None

    def covers(self, source: str) -> bool:
        """Does `source` list this park? A source that doesn't is skipped, never a failure."""
        if source == "queue_times":
            return self.queue_times_id is not None
        return True  # themeparks_wiki_id is required for every park


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: object) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _parse_park(index: int, item: Any) -> Park:
    where = f"parks[{index}]"
    if not isinstance(item, dict):
        raise ConfigError(f"{where}: expected a mapping")
    key = item.get("key")
    if isinstance(key, str):
        where = f"parks[{index}] ({key})"
    for field in (
        "key",
        "name",
        "country",
        "themeparks_wiki_id",
        "timezone",
        "latitude",
        "longitude",
        "region",
        "operator",
    ):
        if item.get(field) is None:
            raise ConfigError(f"{where}: missing required field '{field}'")
    for field in ("key", "name", "country", "themeparks_wiki_id", "timezone", "region", "operator"):
        if not isinstance(item[field], str) or not item[field].strip():
            raise ConfigError(f"{where}: '{field}' must be a non-empty string")
    if not COUNTRY_RE.match(item["country"]):
        raise ConfigError(f"{where}: country must be a two-letter ISO code such as GB or US")
    if item["country"] in NOT_ISO:
        iso = NOT_ISO[item["country"]]
        raise ConfigError(f"{where}: country {item['country']!r} is not an ISO code; use {iso}")
    if item["region"] not in REGIONS:
        raise ConfigError(f"{where}: region must be one of {', '.join(sorted(REGIONS))}")
    if "winter_ops" in item:
        raise ConfigError(f"{where}: 'winter_ops' was removed (ADR-009); use the stored schedules")
    if not KEY_RE.match(item["key"]):
        raise ConfigError(f"{where}: key must match {KEY_RE.pattern} (it is used in storage paths)")
    qt_id = item.get("queue_times_id")
    if qt_id is not None and (not _is_int(qt_id) or qt_id <= 0):
        raise ConfigError(f"{where}: queue_times_id must be a positive integer or null")
    for field, limit in (("latitude", 90), ("longitude", 180)):
        v = item[field]
        if not _is_number(v) or not -limit <= v <= limit:
            raise ConfigError(f"{where}: {field} must be a number between -{limit} and {limit}")
    try:
        ZoneInfo(item["timezone"])
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"{where}: unknown timezone {item['timezone']!r}") from e
    return Park(
        key=item["key"],
        name=item["name"],
        country=item["country"],
        queue_times_id=qt_id,
        themeparks_wiki_id=item["themeparks_wiki_id"],
        timezone=item["timezone"],
        latitude=float(item["latitude"]),
        longitude=float(item["longitude"]),
        region=item["region"],
        operator=item["operator"],
        season=item.get("season"),
    )


def load_parks(path: Path) -> list[Park]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    if not isinstance(raw, dict) or not isinstance(raw.get("parks"), list) or not raw["parks"]:
        raise ConfigError(f"{path}: expected a non-empty 'parks' list")
    parks = [_parse_park(i, item) for i, item in enumerate(raw["parks"])]
    for attr in ("key", "queue_times_id", "themeparks_wiki_id"):
        seen: set[object] = set()
        for p in parks:
            value = getattr(p, attr)
            if value is None:  # a park a source doesn't list has no ID there; not a duplicate
                continue
            if value in seen:
                raise ConfigError(f"{path}: duplicate {attr} {value!r}")
            seen.add(value)
    return parks
