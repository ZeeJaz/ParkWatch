from pathlib import Path

import pytest

from ops_index.config import ConfigError, load_parks

REPO = Path(__file__).parent.parent

VALID = """
parks:
  - key: thorpe_park
    name: "Thorpe Park"
    country: UK
    queue_times_id: 2
    themeparks_wiki_id: b08d9272-d070-4580-9fcd-375270b191a7
    timezone: Europe/London
    latitude: 51.40
    longitude: -0.51
    winter_ops: "No"
    season: null
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "parks.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_real_config_loads_with_17_parks() -> None:
    parks = load_parks(REPO / "config" / "parks.yaml")
    assert len(parks) == 17
    assert "drayton_manor" not in {p.key for p in parks}
    assert all(p.winter_ops in {"Yes", "No", "Partial", "Christmas"} for p in parks)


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
        ("    country: UK\n", "", "missing required field 'country'"),
        ('winter_ops: "No"', "winter_ops: null", "missing required field 'winter_ops'"),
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


def test_real_config_parks_all_cover_both_sources_today() -> None:
    assert all(
        p.covers("queue_times") and p.covers("themeparks_wiki")
        for p in load_parks(REPO / "config" / "parks.yaml")
    )
