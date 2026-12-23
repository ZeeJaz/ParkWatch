"""Schedule parser tests on responses recorded from the live API on 2026-12-23."""

import json
from pathlib import Path
from typing import Any

import pytest

from ops_index.config import Park
from ops_index.models import ParseError, ScheduleEntry, ScheduleRecord
from ops_index.sources import themeparks_wiki_schedule as src

FIX = Path(__file__).parent / "fixtures"
DLP_ID = "dae968d5-630d-4719-8b06-3d107e944401"
EUROPA_ID = "639738d3-9574-4f60-ab5b-4c392901320b"
ALTON_ID = "0d8ea921-37b1-4a9a-b8ef-5b45afea847b"
THORPE_ID = "b08d9272-d070-4580-9fcd-375270b191a7"


def park(key: str, tw_id: str, tz: str) -> Park:
    return Park(key, key, "XX", 1, tw_id, tz, 0.0, 0.0, "europe")


DLP = park("disneyland_paris", DLP_ID, "Europe/Paris")
EUROPA = park("europa_park", EUROPA_ID, "Europe/Berlin")
ALTON = park("alton_towers", ALTON_ID, "Europe/London")
THORPE = park("thorpe_park", THORPE_ID, "Europe/London")


def load(name: str) -> Any:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_disney_has_operating_and_extra_hours_kept_as_given() -> None:
    """Fixture: 3 dates x (EXTRA_HOURS + OPERATING) = 6 entries, all kept, none skipped."""
    res = src.parse(load("tw_schedule_dlp_overnight.json"), DLP)
    assert len(res.entries) == 6 and res.skipped == 0
    kinds = [e.type for e in res.entries]
    assert kinds.count("OPERATING") == 3 and kinds.count("EXTRA_HOURS") == 3
    extra = next(e for e in res.entries if e.type == "EXTRA_HOURS")
    assert extra.notes == "Extra Magic Hours"
    operating = next(e for e in res.entries if e.type == "OPERATING")
    assert operating.notes is None


def test_overnight_closing_keeps_its_own_offset_and_next_date() -> None:
    res = src.parse(load("tw_schedule_dlp_overnight.json"), DLP)
    nye = next(e for e in res.entries if e.type == "OPERATING" and e.date == "2026-12-31")
    assert nye.opens_at_local == "2026-12-31T09:00:00+01:00"
    assert nye.closes_at_local == "2027-01-01T01:00:00+01:00"  # 16 hours, closes on the next date


def test_uk_winter_offset_is_plus_zero() -> None:
    """Alton Towers in December is GMT: offset +00:00, preserved exactly."""
    (entry,) = src.parse(load("tw_schedule_alton_gmt.json"), ALTON).entries
    assert entry.opens_at_local == "2026-12-23T10:00:00+00:00"
    assert entry.closes_at_local == "2026-12-23T17:00:00+00:00"


def test_empty_schedule_is_valid_not_an_error() -> None:
    """Thorpe Park is closed for the season, so the API returns an empty list. That is an answer."""
    res = src.parse(load("tw_schedule_thorpe_empty.json"), THORPE)
    assert res.entries == () and res.skipped == 0


def test_a_date_missing_inside_the_range_is_simply_absent() -> None:
    """Europa-Park: 23 and 26 December are present, 24 and 25 are not.
    Nothing is invented for the missing days."""
    res = src.parse(load("tw_schedule_europa_gap.json"), EUROPA)
    assert sorted({e.date for e in res.entries}) == ["2026-12-23", "2026-12-26"]


def test_url() -> None:
    assert src.url(DLP) == f"https://api.themeparks.wiki/v1/entity/{DLP_ID}/schedule"


def entry(**over: Any) -> dict[str, Any]:
    base = {
        "date": "2026-12-23",
        "type": "OPERATING",
        "openingTime": "2026-12-23T10:00:00+00:00",
        "closingTime": "2026-12-23T17:00:00+00:00",
    }
    return {**base, **over}


def payload(*entries: Any, park_id: str = ALTON_ID) -> dict[str, Any]:
    return {"id": park_id, "schedule": list(entries)}


@pytest.mark.parametrize(
    "bad",
    [
        entry(openingTime="2026-12-23T10:00:00"),  # naive timestamp: never assume a timezone
        entry(closingTime="2026-12-23T17:00:00"),
        entry(openingTime="not a time"),
        entry(openingTime=None),
        entry(date="23/12/2026"),
        entry(date=None),
        entry(type=""),
        entry(type=7),
        entry(closingTime="2026-12-23T09:00:00+00:00"),  # closes before it opens
        entry(closingTime="2026-12-23T10:00:00+00:00"),  # zero length
        entry(closingTime="2026-12-25T10:00:00+00:00"),  # 48 hours
        "junk",
        None,
    ],
)
def test_malformed_entries_are_counted_not_silent(bad: Any) -> None:
    res = src.parse(payload(entry(), bad), ALTON)
    assert len(res.entries) == 1 and res.skipped == 1


def test_duplicate_entries_are_dropped_and_counted() -> None:
    res = src.parse(payload(entry(), entry()), ALTON)
    assert len(res.entries) == 1 and res.skipped == 1


def test_two_operating_entries_on_one_day_are_both_kept() -> None:
    """Split hours (a park that closes for a break) must not be collapsed or lost."""
    second = entry(openingTime="2026-12-23T19:00:00+00:00", closingTime="2026-12-23T22:00:00+00:00")
    res = src.parse(payload(entry(), second), ALTON)
    assert [e.opens_at_local[11:16] for e in res.entries] == ["10:00", "19:00"]


@pytest.mark.parametrize(
    "bad", [[], {"error": "x"}, {"id": ALTON_ID}, {"id": ALTON_ID, "schedule": "no"}, None]
)
def test_unrecognised_shapes_raise(bad: Any) -> None:
    with pytest.raises(ParseError):
        src.parse(bad, ALTON)


def test_response_for_another_park_raises() -> None:
    with pytest.raises(ParseError, match="expected"):
        src.parse(payload(entry(), park_id="00000000-0000-0000-0000-000000000000"), ALTON)


def test_record_json_round_trip() -> None:
    record = ScheduleRecord(
        "disneyland_paris",
        "2026-12-23T14:00:00Z",
        (
            ScheduleEntry(
                "2026-12-31", "OPERATING", "2026-12-31T09:00:00+01:00", "2027-01-01T01:00:00+01:00"
            ),
            ScheduleEntry(
                "2026-12-31",
                "EXTRA_HOURS",
                "2026-12-31T08:00:00+01:00",
                "2026-12-31T09:00:00+01:00",
                "Extra Magic Hours",
            ),
        ),
    )
    line = record.to_json()
    assert "\n" not in line
    assert ScheduleRecord.from_json(line) == record
    assert record.fetch_date.isoformat() == "2026-12-23"
    assert record.schedule_source == "official"
