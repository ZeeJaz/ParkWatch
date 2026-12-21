"""Discovery tests run on recorded fixtures (tests/fixtures/); no live API calls."""

import json
import urllib.error
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from ops_index.discover import (
    CANDIDATES,
    HttpClient,
    SourceUnreachable,
    build_rows,
    count_qt_rides,
    count_tw_attractions,
    count_tw_schedule_days,
    match_qt,
    match_tw,
    near_misses,
    normalise,
    parse_qt_parks,
    parse_tw_destinations,
    render_markdown,
    run_discover,
    user_agent,
)

FIX = Path(__file__).parent / "fixtures"


def load(name: str) -> Any:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def cand(key: str):
    return next(c for c in CANDIDATES if c.key == key)


def test_normalise_strips_accents_case_and_punctuation() -> None:
    assert normalise("Parc Astérix") == normalise("PARC ASTERIX") == "parcasterix"
    assert normalise("Europa-Park") == "europapark"
    assert normalise("LEGOLAND® Korea") == "legolandkorea"


def test_match_is_exact_not_substring() -> None:
    """Legoland Billund must never satisfy the Legoland Windsor candidate."""
    qt = parse_qt_parks(load("qt_parks.json"))
    assert match_qt(cand("legoland_windsor"), qt).id == 27  # type: ignore[union-attr]
    tw = parse_tw_destinations(load("tw_destinations.json"))
    assert match_tw(cand("legoland_windsor"), tw).name == "LEGOLAND Windsor"  # type: ignore[union-attr]


def test_europa_park_does_not_match_rulantica() -> None:
    qt = parse_qt_parks(load("qt_parks.json"))
    assert match_qt(cand("europa_park"), qt).id == 51  # type: ignore[union-attr]


def test_disney_parks_matched_by_destination_and_renamed_park() -> None:
    qt = parse_qt_parks(load("qt_parks.json"))
    tw = parse_tw_destinations(load("tw_destinations.json"))
    assert match_qt(cand("disneyland_paris"), qt).id == 4  # type: ignore[union-attr]
    assert match_qt(cand("disney_adventure_world"), qt).id == 28  # type: ignore[union-attr]
    assert match_tw(cand("disneyland_paris"), tw).name == "Disneyland Park"  # type: ignore[union-attr]
    assert match_tw(cand("disney_adventure_world"), tw).name == "Disney Adventure World"  # type: ignore[union-attr]


def test_toverland_matches_via_alias() -> None:
    tw = parse_tw_destinations(load("tw_destinations.json"))
    assert match_tw(cand("toverland"), tw).name == "Attractiepark Toverland"  # type: ignore[union-attr]


def test_unmatched_returns_none_and_lists_near_misses() -> None:
    qt = parse_qt_parks(load("qt_parks.json"))
    tw = parse_tw_destinations(load("tw_destinations.json"))
    c = cand("drayton_manor")
    assert match_qt(c, qt) is None
    assert match_tw(c, tw) is None
    assert near_misses(c, qt, tw) == {"queue_times": [], "themeparks_wiki": []}


def test_ambiguous_name_is_not_matched() -> None:
    qt = parse_qt_parks(
        [
            {
                "id": 1,
                "name": "Efteling",
                "parks": [{"id": 1, "name": "Efteling", "country": "NL"}],
            },
            {"id": 2, "name": "Other", "parks": [{"id": 2, "name": "EFTELING", "country": "NL"}]},
        ]
    )
    assert match_qt(cand("efteling"), qt) is None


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


# ------------------------------ HTTP behaviour (stubbed opener) ------------------------------
class FakeResp:
    def __init__(self, body: Any) -> None:
        self._b = json.dumps(body).encode()

    def read(self, *_: Any) -> bytes:
        return self._b

    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "err", {}, None)  # type: ignore[arg-type]


def test_client_retries_429_then_succeeds_and_sets_ua() -> None:
    seen: list[Any] = []
    script: list[Any] = [http_error(429), http_error(503), FakeResp({"ok": 1})]

    def opener(req: Any, timeout: float) -> Any:
        seen.append((req.get_header("User-agent"), timeout))
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    sleeps: list[float] = []
    client = HttpClient("UA-test", sleep=sleeps.append, opener=opener)
    assert client.get_json("http://x") == {"ok": 1}
    assert client.requests_made == 3
    assert seen[0] == ("UA-test", 10)
    assert 2.0 in sleeps and 4.0 in sleeps  # exponential backoff


def test_client_does_not_retry_404() -> None:
    def opener(req: Any, timeout: float) -> Any:
        raise http_error(404)

    client = HttpClient("UA", sleep=lambda _: None, opener=opener)
    with pytest.raises(SourceUnreachable):
        client.get_json("http://x")
    assert client.requests_made == 1


def test_client_gives_up_after_retries() -> None:
    def opener(req: Any, timeout: float) -> Any:
        raise urllib.error.URLError("down")

    client = HttpClient("UA", sleep=lambda _: None, opener=opener)
    with pytest.raises(SourceUnreachable):
        client.get_json("http://x")
    assert client.requests_made == 4  # first try + 3 retries


# ------------------------------ orchestration and rendering ------------------------------
class RoutedClient(HttpClient):
    """Serves fixtures by URL; configured URLs raise to simulate a failing park."""

    def __init__(self, routes: dict[str, Any], failing: set[str] | None = None) -> None:
        super().__init__("UA", sleep=lambda _: None)
        self.routes, self.failing = routes, failing or set()

    def get_json(self, url: str) -> Any:
        self.requests_made += 1
        if url in self.failing:
            raise SourceUnreachable(f"{url}: HTTP 500")
        return self.routes[url]


def make_routes() -> dict[str, Any]:
    tw = parse_tw_destinations(load("tw_destinations.json"))
    routes: dict[str, Any] = {}
    for p in tw:
        routes[f"https://api.themeparks.wiki/v1/entity/{p.id}/live"] = load(
            "tw_live_thorpe_trimmed.json"
        )
        routes[f"https://api.themeparks.wiki/v1/entity/{p.id}/schedule"] = load(
            "tw_schedule_dlp_trimmed.json"
        )
    for q in parse_qt_parks(load("qt_parks.json")):
        routes[f"https://queue-times.com/parks/{q.id}/queue_times.json"] = load(
            "qt_park_thorpe_trimmed.json"
        )
    return routes


def test_one_failing_park_does_not_stop_others_and_is_reported() -> None:
    qt = parse_qt_parks(load("qt_parks.json"))
    tw = parse_tw_destinations(load("tw_destinations.json"))
    bad = "https://queue-times.com/parks/2/queue_times.json"  # Thorpe Park
    rows = build_rows(RoutedClient(make_routes(), {bad}), qt, tw, date(2026, 12, 21))
    by = {r.candidate.key: r for r in rows}
    assert by["thorpe_park"].qt_rides is None
    assert by["thorpe_park"].errors and "HTTP 500" in by["thorpe_park"].errors[0]
    assert by["efteling"].qt_rides == 6  # later parks still collected
    md = render_markdown(rows, qt, tw, date(2026, 12, 21))
    assert "## Request errors" in md and "Thorpe Park: Queue-Times rides" in md


def test_render_lists_unmatched_explicitly() -> None:
    qt = parse_qt_parks(load("qt_parks.json"))
    tw = parse_tw_destinations(load("tw_destinations.json"))
    rows = build_rows(RoutedClient(make_routes()), qt, tw, date(2026, 12, 21))
    md = render_markdown(rows, qt, tw, date(2026, 12, 21))
    assert "## Unmatched parks" in md
    assert "**Drayton Manor**: no match in Queue-Times and ThemeParks.wiki" in md
    assert "| Efteling | NL | Yes | 160 |" in md


def test_discover_writes_nothing_when_source_unreachable(tmp_path: Path) -> None:
    class Down(HttpClient):
        def get_json(self, url: str) -> Any:
            raise SourceUnreachable(f"{url}: refused")

    out = tmp_path / "coverage.md"
    assert run_discover(out, client=Down("UA"), today=date(2026, 12, 21)) == 1
    assert not out.exists()  # no fabricated matrix
