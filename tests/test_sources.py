"""Parser tests on recorded fixtures (tests/fixtures/, Disneyland Paris recorded 2026-12-21)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from ops_index.config import Park
from ops_index.models import ParseError, Snapshot
from ops_index.sources import queue_times, themeparks_wiki

FIX = Path(__file__).parent / "fixtures"
POLLED = "2026-12-21T17:45:00Z"
DLP_TW_ID = "dae968d5-630d-4719-8b06-3d107e944401"

PARK = Park(
    key="disneyland_paris",
    name="Disneyland Park",
    country="FR",
    queue_times_id=4,
    themeparks_wiki_id=DLP_TW_ID,
    timezone="Europe/Paris",
    latitude=48.87,
    longitude=2.77,
    winter_ops="Yes",
)


def load(name: str) -> Any:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def by_id(rows: list[Snapshot]) -> dict[str, Snapshot]:
    return {r.source_ride_id: r for r in rows}


# ------------------------------------- Queue-Times -------------------------------------
def test_qt_open_closed_and_zero_wait() -> None:
    """Fixture has 6 rides in 2 lands: 4 open, 2 closed.
    Open with wait 20 and 5 -> wait kept. Open with wait 0 -> a real posted 0, kept as 0.
    Closed rides report 0 in the feed but have no posted wait -> None, so a closed ride is never
    read as a zero-minute wait."""
    res = queue_times.parse(load("qt_dlp_trimmed.json"), PARK, POLLED)
    rows = by_id(res.rows)
    assert len(res.rows) == 6 and res.skipped == 0
    assert (rows["2"].is_open, rows["2"].wait_minutes) == (True, 20)
    assert (rows["7306"].is_open, rows["7306"].wait_minutes) == (True, 5)
    assert (rows["2702"].is_open, rows["2702"].wait_minutes) == (True, 0)
    assert (rows["2705"].is_open, rows["2705"].wait_minutes) == (False, None)
    assert (rows["2706"].is_open, rows["2706"].wait_minutes) == (False, None)


def test_qt_fields_and_ids() -> None:
    row = by_id(queue_times.parse(load("qt_dlp_trimmed.json"), PARK, POLLED).rows)["2"]
    assert row.polled_at == POLLED
    assert row.source == "queue_times"
    assert row.park_id == "disneyland_paris"
    assert row.source_park_id == "4"
    assert row.ride_id == "src:queue_times:2"  # unmapped until M2 builds the catalogue
    assert row.ride_name == "Indiana Jones™ and the Temple of Peril"  # unicode preserved
    assert row.source_updated_at == "2026-12-21T17:40:05.000Z"
    assert row.status_raw is None


def test_qt_missing_lands_uses_top_level_rides() -> None:
    payload: dict[str, Any] = {"rides": [{"id": 1, "name": "A", "is_open": True, "wait_time": 10}]}
    res = queue_times.parse(payload, PARK, POLLED)
    assert [r.source_ride_id for r in res.rows] == ["1"]
    assert res.rows[0].source_updated_at is None


def test_qt_lands_and_top_level_both_read() -> None:
    payload: dict[str, Any] = {
        "lands": [{"id": 1, "name": "L", "rides": [{"id": 1, "name": "A", "is_open": True}]}],
        "rides": [{"id": 2, "name": "B", "is_open": False, "wait_time": 0}],
    }
    assert [r.source_ride_id for r in queue_times.parse(payload, PARK, POLLED).rows] == ["1", "2"]


def test_qt_null_wait_on_open_ride() -> None:
    payload: dict[str, Any] = {
        "lands": [{"rides": [{"id": 1, "name": "A", "is_open": True, "wait_time": None}]}]
    }
    row = queue_times.parse(payload, PARK, POLLED).rows[0]
    assert (row.is_open, row.wait_minutes) == (True, None)


@pytest.mark.parametrize(
    "payload",
    [{"lands": [], "rides": []}, {"lands": [{"id": 1, "rides": []}], "rides": []}],
)
def test_qt_empty_park_raises(payload: Any) -> None:
    with pytest.raises(ParseError, match="no usable rides"):
        queue_times.parse(payload, PARK, POLLED)


@pytest.mark.parametrize("payload", [[], {"error": "nope"}, "html", None])
def test_qt_unrecognised_shape_raises(payload: Any) -> None:
    with pytest.raises(ParseError):
        queue_times.parse(payload, PARK, POLLED)


def test_qt_malformed_and_duplicate_rides_are_counted_not_silent() -> None:
    good = {"id": 1, "name": "A", "is_open": True, "wait_time": 5}
    payload: dict[str, Any] = {
        "lands": [
            {
                "rides": [
                    good,
                    dict(good),  # duplicate id
                    {"id": "x", "name": "B", "is_open": True},  # bad id
                    {"id": 3, "name": "", "is_open": True},  # empty name
                    {"id": 4, "name": "C", "is_open": "yes"},  # non-bool is_open
                    {"id": 5, "name": "D", "is_open": True, "wait_time": -3},  # negative wait
                    "junk",
                ]
            }
        ]
    }
    res = queue_times.parse(payload, PARK, POLLED)
    assert [r.source_ride_id for r in res.rows] == ["1"]
    assert res.skipped == 6


def test_qt_url() -> None:
    assert queue_times.url(PARK) == "https://queue-times.com/parks/4/queue_times.json"


# ---------------------------------- ThemeParks.wiki ----------------------------------
def test_tw_status_mapping_and_waits() -> None:
    """Fixture has 8 entities: 6 ATTRACTION, 1 RESTAURANT, 1 SHOW. Only the 6 attractions are rides.
    OPERATING + waitTime 75 -> open, 75.  OPERATING + waitTime 0 -> open, 0 (a real posted 0).
    OPERATING + waitTime null -> open, None.  OPERATING with no queue at all -> open, None.
    CLOSED + waitTime null -> not open, None."""
    res = themeparks_wiki.parse(load("tw_dlp_live_trimmed.json"), PARK, POLLED)
    rows = {r.ride_name: r for r in res.rows}
    assert len(res.rows) == 6 and res.skipped == 0
    assert (
        rows["Buzz Lightyear Laser Blast"].is_open,
        rows["Buzz Lightyear Laser Blast"].wait_minutes,
    ) == (True, 75)
    assert rows["Le Passage Enchanté d'Aladdin"].wait_minutes == 0
    assert (
        rows["Mickey\u2019s PhilharMagic"].is_open,
        rows["Mickey\u2019s PhilharMagic"].wait_minutes,
    ) == (
        True,
        None,
    )
    gallery = rows["La Galerie de la Belle au Bois Dormant"]
    assert (gallery.is_open, gallery.wait_minutes, gallery.status_raw) == (True, None, "OPERATING")
    closed = rows["Frontierland Playground"]
    assert (closed.is_open, closed.wait_minutes, closed.status_raw) == (False, None, "CLOSED")


def test_tw_ignores_restaurants_and_shows() -> None:
    names = {
        r.ride_name
        for r in themeparks_wiki.parse(load("tw_dlp_live_trimmed.json"), PARK, POLLED).rows
    }
    assert "The Lucky Nugget Saloon" not in names
    assert "Disney Princess Holiday Season Celebration" not in names


def test_tw_fields_and_ids() -> None:
    res = themeparks_wiki.parse(load("tw_dlp_live_trimmed.json"), PARK, POLLED)
    row = next(r for r in res.rows if r.ride_name == "Buzz Lightyear Laser Blast")
    assert row.source == "themeparks_wiki"
    assert row.source_park_id == DLP_TW_ID
    assert row.source_ride_id == "03992704-698d-474b-a721-a5ac3498edb9"
    assert row.ride_id == f"src:themeparks_wiki:{row.source_ride_id}"
    assert row.source_updated_at == "2026-12-21T17:41:17.928Z"


@pytest.mark.parametrize("status", ["DOWN", "REFURBISHMENT", "CLOSED", "SOMETHING_NEW"])
def test_tw_only_operating_counts_as_open(status: str) -> None:
    payload = {
        "id": DLP_TW_ID,
        "liveData": [
            {
                "id": "r1",
                "name": "A",
                "entityType": "ATTRACTION",
                "status": status,
                "queue": {"STANDBY": {"waitTime": 30}},
            }
        ],
    }
    row = themeparks_wiki.parse(payload, PARK, POLLED).rows[0]
    assert (row.is_open, row.wait_minutes, row.status_raw) == (False, None, status)


def test_tw_empty_park_raises() -> None:
    payload = load("tw_dlp_live_trimmed.json")
    payload["liveData"] = [e for e in payload["liveData"] if e["entityType"] != "ATTRACTION"]
    with pytest.raises(ParseError, match="no usable attractions"):
        themeparks_wiki.parse(payload, PARK, POLLED)


def test_tw_wrong_park_in_response_raises() -> None:
    payload = copy.deepcopy(load("tw_dlp_live_trimmed.json"))
    payload["id"] = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(ParseError, match="expected"):
        themeparks_wiki.parse(payload, PARK, POLLED)


@pytest.mark.parametrize("payload", [[], {"error": "x"}, {"id": DLP_TW_ID, "liveData": "no"}, None])
def test_tw_unrecognised_shape_raises(payload: Any) -> None:
    with pytest.raises(ParseError):
        themeparks_wiki.parse(payload, PARK, POLLED)


def test_tw_malformed_and_duplicate_entities_are_counted() -> None:
    good = {"id": "r1", "name": "A", "entityType": "ATTRACTION", "status": "OPERATING"}
    payload = {
        "id": DLP_TW_ID,
        "liveData": [
            good,
            dict(good),  # duplicate id
            {**good, "id": "r2", "status": None},  # no status
            {**good, "id": "r3", "queue": {"STANDBY": {"waitTime": "ten"}}},  # non-int wait
            {**good, "id": "", "name": "B"},  # empty id
        ],
    }
    res = themeparks_wiki.parse(payload, PARK, POLLED)
    assert [r.source_ride_id for r in res.rows] == ["r1"]
    assert res.skipped == 4


def test_tw_url() -> None:
    assert themeparks_wiki.url(PARK) == f"https://api.themeparks.wiki/v1/entity/{DLP_TW_ID}/live"


def test_snapshot_json_roundtrip_preserves_nulls_and_unicode() -> None:
    row = themeparks_wiki.parse(load("tw_dlp_live_trimmed.json"), PARK, POLLED).rows[3]
    line = row.to_json()
    assert "\n" not in line and "\\u" not in line
    assert Snapshot.from_json(line) == row


def test_qt_url_refuses_a_park_queue_times_does_not_list() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="no Queue-Times ID"):
        queue_times.url(replace(PARK, queue_times_id=None))
