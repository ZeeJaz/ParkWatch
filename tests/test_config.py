from pathlib import Path

import pytest

from ops_index.config import ConfigError, load_parks

REPO = Path(__file__).parent.parent

VALID = """
parks:
  - key: thorpe_park
    name: "Thorpe Park"
    country: GB
    queue_times_id: 2
    themeparks_wiki_id: b08d9272-d070-4580-9fcd-375270b191a7
    timezone: Europe/London
    latitude: 51.40
    longitude: -0.51
    region: europe
    operator: "Merlin"
    season: null
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "parks.yaml"
    p.write_text(text, encoding="utf-8")
    return p


ORIGINAL_17 = {
    "thorpe_park": (2, "b08d9272-d070-4580-9fcd-375270b191a7"),
    "alton_towers": (1, "0d8ea921-37b1-4a9a-b8ef-5b45afea847b"),
    "disneyland_paris": (4, "dae968d5-630d-4719-8b06-3d107e944401"),
    "efteling": (160, "30713cf6-69a9-47c9-a505-52bb965f01be"),
    "europa_park": (51, "639738d3-9574-4f60-ab5b-4c392901320b"),
}


def test_real_config_loads_with_70_parks() -> None:
    """17 European parks from Gate 0 plus 53 from the global expansion (ADR-009)."""
    parks = load_parks(REPO / "config" / "parks.yaml")
    assert len(parks) == 70
    assert "drayton_manor" not in {p.key for p in parks}
    assert sum(p.region == "europe" for p in parks) == 17


def test_original_keys_and_ids_are_unchanged() -> None:
    """Keys are storage paths for data already collected, so they must never change."""
    by = {p.key: p for p in load_parks(REPO / "config" / "parks.yaml")}
    for key, (qt, tw) in ORIGINAL_17.items():
        assert (by[key].queue_times_id, by[key].themeparks_wiki_id) == (qt, tw)


def test_two_parks_are_themeparks_wiki_only() -> None:
    parks = load_parks(REPO / "config" / "parks.yaml")
    assert sorted(p.key for p in parks if not p.covers("queue_times")) == [
        "six_flags_america",
        "universal_studios_singapore",
    ]


def test_source_timezone_disagreements_use_themeparks_wiki() -> None:
    """Queue-Times lists these with the wrong zone (checked 2026-12-23); config keeps TW's."""
    by = {p.key: p for p in load_parks(REPO / "config" / "parks.yaml")}
    assert by["seaworld_san_antonio"].timezone == "America/Chicago"  # QT: America/Denver
    assert by["six_flags_mexico"].timezone == "America/Mexico_City"  # QT: America/Toronto
    assert by["michigans_adventure"].timezone == "America/Detroit"  # QT: America/New_York
    assert by["efteling"].timezone == "Europe/Amsterdam"  # QT: Europe/Berlin


def test_epic_universe_is_in_florida_not_the_other_side_of_the_world() -> None:
    """Queue-Times gives longitude +81.45 (wrong sign); ThemeParks.wiki gives -81.45 (Orlando)."""
    epic = {p.key: p for p in load_parks(REPO / "config" / "parks.yaml")}["epic_universe"]
    assert 28 < epic.latitude < 29 and -82 < epic.longitude < -81


def test_every_region_has_parks_and_coordinates_are_on_land_roughly() -> None:
    parks = load_parks(REPO / "config" / "parks.yaml")
    assert {p.region for p in parks} == {"europe", "north_america", "asia", "middle_east"}
    for p in parks:
        if p.region == "north_america":
            assert p.longitude < -60, p.key
        if p.region == "europe":
            assert -10 < p.longitude < 30, p.key
        if p.region == "asia":
            assert 100 < p.longitude < 145, p.key


def test_valid_minimal(tmp_path: Path) -> None:
    (park,) = load_parks(write(tmp_path, VALID))
    assert (park.key, park.queue_times_id, park.timezone) == ("thorpe_park", 2, "Europe/London")
    assert park.season is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("key: thorpe_park", "key: Thorpe Park", "key must match"),
        ("key: thorpe_park", "key: ../etc", "key must match"),
        ("queue_times_id: 2", "queue_times_id: two", "positive integer or null"),
        ("queue_times_id: 2", "queue_times_id: 0", "positive integer or null"),
        ("queue_times_id: 2", "queue_times_id: true", "positive integer or null"),
        ("Europe/London", "Europe/Nowhere", "unknown timezone"),
        ("latitude: 51.40", "latitude: 91", "latitude"),
        ("longitude: -0.51", "longitude: '1.0'", "longitude"),
        ("    country: GB\n", "", "missing required field 'country'"),
        ("region: europe", "region: mars", "region must be one of"),
        ("region: europe", "region: null", "missing required field 'region'"),
        ("country: GB", "country: UK", "not an ISO code; use GB"),
        ("country: GB", "country: GBR", "two-letter ISO code"),
        ("country: GB", "country: gb", "two-letter ISO code"),
    ],
)
def test_invalid_values_are_rejected(tmp_path: Path, old: str, new: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_parks(write(tmp_path, VALID.replace(old, new)))


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    body = VALID.split("parks:\n")[1]
    with pytest.raises(ConfigError, match="duplicate key"):
        load_parks(write(tmp_path, "parks:\n" + body + body))
    other = body.replace("key: thorpe_park", "key: other")
    with pytest.raises(ConfigError, match="duplicate queue_times_id"):
        load_parks(write(tmp_path, "parks:\n" + body + other))


@pytest.mark.parametrize("text", ["", "parks: []", "parks: nope", "- just a list", "parks: [\n"])
def test_malformed_files_are_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        load_parks(write(tmp_path, text))


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_parks(tmp_path / "absent.yaml")


def test_queue_times_id_may_be_null_for_a_park_it_does_not_list(tmp_path: Path) -> None:
    (park,) = load_parks(
        write(tmp_path, VALID.replace("queue_times_id: 2", "queue_times_id: null"))
    )
    assert park.queue_times_id is None
    assert park.covers("themeparks_wiki") and not park.covers("queue_times")


def test_queue_times_id_may_be_omitted(tmp_path: Path) -> None:
    (park,) = load_parks(write(tmp_path, VALID.replace("    queue_times_id: 2\n", "")))
    assert park.queue_times_id is None


def test_several_parks_without_a_queue_times_id_are_not_duplicates(tmp_path: Path) -> None:
    body = VALID.split("parks:\n")[1].replace("queue_times_id: 2", "queue_times_id: null")
    other = body.replace("key: thorpe_park", "key: other").replace(
        "b08d9272-d070-4580-9fcd-375270b191a7", "11111111-1111-1111-1111-111111111111"
    )
    assert len(load_parks(write(tmp_path, "parks:\n" + body + other))) == 2


def test_real_config_source_coverage() -> None:
    """Every park is on ThemeParks.wiki; Queue-Times covers all but the two TW-only parks."""
    parks = load_parks(REPO / "config" / "parks.yaml")
    assert all(p.covers("themeparks_wiki") for p in parks)
    assert sum(p.covers("queue_times") for p in parks) == 68


def test_the_removed_winter_ops_field_is_rejected(tmp_path: Path) -> None:
    text = VALID.replace("    season: null", '    winter_ops: "No"\n    season: null')
    with pytest.raises(ConfigError, match="winter_ops' was removed"):
        load_parks(write(tmp_path, text))
