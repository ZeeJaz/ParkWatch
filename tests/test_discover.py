"""Discovery tests on recorded fixtures (tests/fixtures/); no live API calls.

Discovery now looks parks up by the IDs in config (ADR-009), so these tests check that: a park is
found by ID even when the source's name is completely different, a vanished ID is reported loudly,
and names are only compared for an informational "renamed" note.
"""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from ops_index.config import Park
from ops_index.discover import (
    HttpClient,
    QtPark,
    SourceUnreachable,
    TwPark,
    build_rows,
    count_qt_rides,
    count_tw_attractions,
    count_tw_schedule_days,
    locate,
    normalise,
    parse_qt_parks,
    parse_tw_destinations,
    renamed,
    render_markdown,
    run_discover,
)
from ops_index.http import user_agent

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 21)
THORPE_TW = "b08d9272-d070-4580-9fcd-375270b191a7"
WINDSOR_TW = "a4f71074-e616-4de4-9278-72fdecbdc995"


def load(name: str) -> Any:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def park(key: str, name: str, qt: int | None, tw: str, region: str = "europe") -> Park:
    return Park(key, name, "GB", qt, tw, "Europe/London", 51.4, -0.5, region, "Merlin")


THORPE = park("thorpe_park", "Thorpe Park", 2, THORPE_TW)
WINDSOR = park("legoland_windsor", "Legoland Windsor", 27, WINDSOR_TW)


def lists() -> tuple[list[QtPark], list[TwPark]]:
    return parse_qt_parks(load("qt_parks.json")), parse_tw_destinations(
        load("tw_destinations.json")
    )


# ------------------------------------- pure functions -------------------------------------
def test_normalise_strips_accents_case_and_punctuation() -> None:
    assert normalise("Parc Astérix") == normalise("PARC ASTERIX") == "parcasterix"
    assert normalise("Europa-Park") == "europapark"
    assert normalise("LEGOLAND® Korea") == "legolandkorea"


def test_counts_from_fixtures() -> None:
    """Trimmed fixtures: Thorpe QT has 2 lands x 3 rides = 6.
    TW live has 1 ATTRACTION + 5 RESTAURANT, and only the ATTRACTION counts."""
    assert count_qt_rides(load("qt_park_thorpe_trimmed.json")) == 6
    assert count_tw_attractions(load("tw_live_thorpe_trimmed.json")) == 1


def test_schedule_days_counts_distinct_operating_dates_in_window() -> None:
    """Fixture has EXTRA_HOURS + OPERATING on each date; only OPERATING counts, once per date.
    8 entries = 4 dates (21-24 Dec) x 2 types -> 4 operating days with today = 21 Dec."""
    payload = load("tw_schedule_dlp_trimmed.json")
    assert count_tw_schedule_days(payload, date(2026, 12, 21), 30) == 4
    assert count_tw_schedule_days(payload, date(2026, 12, 23), 30) == 2  # past dates excluded
    assert count_tw_schedule_days(payload, date(2026, 12, 21), 1) == 2  # window end inclusive
    assert count_tw_schedule_days({"schedule": []}, date(2026, 12, 21), 30) == 0


def test_user_agent_includes_contact_when_set() -> None:
    assert "me@example.org" in user_agent("me@example.org")
    assert "not configured" in user_agent(None)


# ---------------------------------------- locate by ID ----------------------------------------
def test_parks_are_found_by_configured_id() -> None:
    qt, tw = lists()
    row = locate(WINDSOR, qt, tw)
    assert row.qt is not None and row.qt.id == 27
    assert row.tw is not None and row.tw.name == "LEGOLAND Windsor"
    assert row.missing_sources == []


def test_id_match_ignores_names_entirely() -> None:
    """Our name 'Something Else' matches neither source's name, but the IDs still find it. This
    is the case that broke name matching: 'Magic Kingdom' vs 'Disney Magic Kingdom'."""
    qt, tw = lists()
    row = locate(park("x", "Something Else", 2, THORPE_TW), qt, tw)
    assert row.qt is not None and row.tw is not None and row.missing_sources == []
    assert renamed(row) == [
        "Queue-Times calls it 'Thorpe Park'",
        "ThemeParks.wiki calls it 'Thorpe Park'",
    ]


def test_a_similar_name_is_not_flagged_as_renamed() -> None:
    """'Legoland Windsor' vs 'LEGOLAND Windsor': same after normalising, so no note."""
    qt, tw = lists()
    assert renamed(locate(WINDSOR, qt, tw)) == []


def test_a_vanished_id_is_reported_per_source() -> None:
    qt, tw = lists()
    gone = park("gone", "Gone Park", 99999, "00000000-0000-0000-0000-000000000000")
    assert locate(gone, qt, tw).missing_sources == ["Queue-Times", "ThemeParks.wiki"]


def test_a_park_queue_times_does_not_list_is_not_missing() -> None:
    """queue_times_id null is a deliberate config choice, not a vanished ID."""
    qt, tw = lists()
    assert locate(park("tw_only", "Thorpe Park", None, THORPE_TW), qt, tw).missing_sources == []


def test_qt_regions_map_from_continents() -> None:
    assert QtPark(1, "A", "United States", "G", "North America").region == "north_america"
    assert QtPark(1, "A", "Saudi Arabia", "G", "Asia").region == "middle_east"
    assert QtPark(1, "A", "Japan", "G", "Asia").region == "asia"
    assert QtPark(1, "A", "Australia", "G", "Australia").region == "oceania"
    assert QtPark(1, "A", "Nowhere", "G", "").region == "unknown"


# -------------------------------------- orchestration --------------------------------------
class RoutedClient(HttpClient):
    """Serves fixtures by URL; configured URLs raise to simulate a failing request."""

    def __init__(self, failing: set[str] | None = None) -> None:
        super().__init__("UA", sleep=lambda _: None)
        self.failing = failing or set()

    def get_json(self, url: str) -> Any:
        self.requests_made += 1
        if url in self.failing:
            raise SourceUnreachable(f"{url}: HTTP 500")
        if url.endswith("/parks.json"):
            return load("qt_parks.json")
        if url.endswith("/destinations"):
            return load("tw_destinations.json")
        if url.endswith("/queue_times.json"):
            return load("qt_park_thorpe_trimmed.json")
        if url.endswith("/live"):
            return load("tw_live_thorpe_trimmed.json")
        if url.endswith("/schedule"):
            return load("tw_schedule_dlp_trimmed.json")
        raise AssertionError(f"unexpected URL {url}")


def test_one_failing_request_does_not_stop_other_parks_and_is_reported() -> None:
    qt, tw = lists()
    bad = "https://queue-times.com/parks/2/queue_times.json"  # Thorpe Park
    rows = build_rows(RoutedClient({bad}), [THORPE, WINDSOR], qt, tw, TODAY)
    by = {r.park.key: r for r in rows}
    assert by["thorpe_park"].qt_rides is None and "HTTP 500" in by["thorpe_park"].errors[0]
    assert by["legoland_windsor"].qt_rides == 6  # the next park is still measured
    md = render_markdown(rows, qt, None, TODAY)
    assert "## Request errors" in md and "Thorpe Park: Queue-Times rides" in md


def test_report_groups_by_region_and_lists_vanished_ids() -> None:
    qt, tw = lists()
    gone = park("gone", "Gone Park", 99999, "00000000-0000-0000-0000-000000000000", "asia")
    rows = build_rows(RoutedClient(), [THORPE, WINDSOR, gone], qt, tw, TODAY)
    md = render_markdown(rows, qt, None, TODAY)
    assert "## Asia (1 parks)" in md and "## Europe (2 parks)" in md
    assert "**Gone Park** (`gone`): not found in Queue-Times, ThemeParks.wiki." in md
    assert "No longer listed where config expects them: 1." in md
    assert "| Thorpe Park | GB | Merlin | 2 | 6 | 1 | 4 |" in md


def test_report_lists_queue_times_parks_we_do_not_collect() -> None:
    """The fixture's Queue-Times list has 10 parks. We configure Thorpe (2) and Windsor (27), so
    the other 8 appear under 'we don't collect', and our two do not."""
    qt, tw = lists()
    rows = build_rows(RoutedClient(), [THORPE, WINDSOR], qt, tw, TODAY)
    md = render_markdown(rows, qt, None, TODAY)
    section = md.split("## Other parks Queue-Times lists that we don't collect")[1]
    table = [line for line in section.splitlines() if line.startswith("| ") and "QT ID" not in line]
    assert len(table) == 8
    assert "| Efteling |" in section and "| Thorpe Park |" not in section


def test_region_filter_limits_both_sections() -> None:
    qt, tw = lists()
    rows = build_rows(RoutedClient(), [THORPE], qt, tw, TODAY)
    md = render_markdown(rows, qt, "north_america", TODAY)
    assert "for region `north_america`" in md
    section = md.split("## Other parks Queue-Times lists that we don't collect")[1]
    assert "| europe |" not in section  # the fixture list is all European


# ------------------------------------- the command -------------------------------------
def write_parks(tmp_path: Path, *parks: Park) -> Path:
    body = "parks:\n" + "".join(
        f"""  - key: {p.key}
    name: "{p.name}"
    country: {p.country}
    region: {p.region}
    operator: "{p.operator}"
    queue_times_id: {"null" if p.queue_times_id is None else p.queue_times_id}
    themeparks_wiki_id: {p.themeparks_wiki_id}
    timezone: {p.timezone}
    latitude: {p.latitude}
    longitude: {p.longitude}
"""
        for p in parks
    )
    path = tmp_path / "parks.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_command_writes_the_report_and_exits_0_when_everything_is_listed(tmp_path: Path) -> None:
    out = tmp_path / "coverage.md"
    code = run_discover(
        out, write_parks(tmp_path, THORPE, WINDSOR), client=RoutedClient(), today=TODAY
    )
    assert code == 0 and "# Source coverage" in out.read_text()


def test_command_exits_1_when_a_configured_park_has_vanished(tmp_path: Path) -> None:
    gone = park("gone", "Gone Park", 99999, "00000000-0000-0000-0000-000000000000")
    out = tmp_path / "coverage.md"
    code = run_discover(
        out, write_parks(tmp_path, THORPE, gone), client=RoutedClient(), today=TODAY
    )
    assert code == 1 and out.exists()  # the report is still written, so you can see why


def test_command_rejects_an_unknown_region(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "coverage.md"
    assert (
        run_discover(out, write_parks(tmp_path, THORPE), region="mars", client=RoutedClient()) == 2
    )
    assert not out.exists() and "region must be one of" in capsys.readouterr().out


def test_command_writes_nothing_when_a_source_list_is_unreachable(tmp_path: Path) -> None:
    class Down(HttpClient):
        def get_json(self, url: str) -> Any:
            raise SourceUnreachable(f"{url}: refused")

    out = tmp_path / "coverage.md"
    assert run_discover(out, write_parks(tmp_path, THORPE), client=Down("UA"), today=TODAY) == 1
    assert not out.exists()  # no fabricated report
