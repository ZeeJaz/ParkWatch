"""K6 completeness and health-check tests. Every expected count is worked out by hand.

Slot arithmetic used throughout: polls are on the 15-minute slots :07 :22 :37 :52 (UTC). The
default window is 08:00 <= local < 23:00, so it holds the slots 08:07 ... 22:52 local: hours 8 to
22 inclusive = 15 hours x 4 slots = 60 expected polls per park per day, whatever the UTC offset.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from ops_index import health_cli
from ops_index.config import Park
from ops_index.health import (
    check_day,
    default_check_date,
    parse_snapshot_key,
    render_report,
)
from ops_index.models import Snapshot
from ops_index.schedule import expected_slots
from ops_index.storage import Storage

BUCKET = "ops-index-data"
SOURCES = ["queue_times", "themeparks_wiki"]
QT, TW = SOURCES


def park(key: str = "thorpe_park", tz: str = "Europe/London") -> Park:
    return Park(key, key.replace("_", " ").title(), "XX", 1, "t", tz, 0.0, 0.0, "europe")


LONDON = park("thorpe_park", "Europe/London")
PARIS = park("efteling_like", "Europe/Paris")


def utc(y: int, mo: int, d: int, h: int, mi: int) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def row() -> Snapshot:
    return Snapshot("2027-01-20T08:07:00Z", "queue_times", "thorpe_park", "1", "r", "1", "N",
                    True, 5, None, None)  # fmt: skip


@pytest.fixture
def storage() -> Iterator[Storage]:
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield Storage(client, BUCKET)


def fill(storage: Storage, p: Park, source: str, slots: list[datetime]) -> None:
    for s in slots:
        storage.put_snapshots(source, p.key, s, [row()])


JAN20 = date(2027, 1, 20)


# ----------------------------------- expected slots -----------------------------------
def test_expected_slots_winter_london_is_60() -> None:
    """London in January is UTC+0: 08:07Z ... 22:52Z, 15 hours x 4 = 60."""
    slots = expected_slots(LONDON, JAN20)
    assert len(slots) == 60
    assert slots[0] == utc(2027, 1, 20, 8, 7) and slots[-1] == utc(2027, 1, 20, 22, 52)


def test_expected_slots_paris_winter_is_shifted_one_hour_but_still_60() -> None:
    """Paris in January is UTC+1: window 07:00Z-22:00Z, slots 07:07Z ... 21:52Z."""
    slots = expected_slots(PARIS, JAN20)
    assert len(slots) == 60
    assert slots[0] == utc(2027, 1, 20, 7, 7) and slots[-1] == utc(2027, 1, 20, 21, 52)


def test_expected_slots_on_the_23_hour_spring_changeover_day() -> None:
    """28 March 2027: the UK day has 23 hours (00:00 GMT -> 01:00 jumps to 02:00 BST). The window
    is in local time, so it is still 08:00-23:00 BST = 07:00Z-22:00Z: 60 slots, 07:07Z first."""
    slots = expected_slots(LONDON, date(2027, 3, 28))
    assert len(slots) == 60 and slots[0] == utc(2027, 3, 28, 7, 7)
    assert slots[-1] == utc(2027, 3, 28, 21, 52)


def test_expected_slots_on_the_25_hour_autumn_changeover_day() -> None:
    """31 October 2027: the UK day has 25 hours (02:00 BST falls back to 01:00 GMT). Window
    08:00-23:00 GMT = 08:00Z-23:00Z: 60 slots, 08:07Z first, 22:52Z last."""
    slots = expected_slots(LONDON, date(2027, 10, 31))
    assert len(slots) == 60 and slots[0] == utc(2027, 10, 31, 8, 7)
    assert slots[-1] == utc(2027, 10, 31, 22, 52)


def test_expected_slots_for_a_window_that_crosses_utc_midnight() -> None:
    """Not a European case, but it proves the date handling: Auckland in June is UTC+12, so the
    local day 2027-06-15 window 08:00-23:00 is 20:00Z on the 14th to 11:00Z on the 15th.
    Slots: 20:07..23:52 on the 14th = 4 hours x 4 = 16,
    and 00:07..10:52 on the 15th = 11 hours x 4 = 44."""
    slots = expected_slots(park("nz", "Pacific/Auckland"), date(2027, 6, 15))
    assert len(slots) == 60
    assert sum(s.date() == date(2027, 6, 14) for s in slots) == 16
    assert sum(s.date() == date(2027, 6, 15) for s in slots) == 44


def test_expected_slots_empty_when_window_says_closed() -> None:
    assert expected_slots(LONDON, JAN20, window=lambda _p, _s: False) == []


# ------------------------------------ completeness ------------------------------------
def test_full_day_both_sources_is_healthy(storage: Storage) -> None:
    slots = expected_slots(LONDON, JAN20)
    for src in SOURCES:
        fill(storage, LONDON, src, slots)
    report = check_day(storage, [LONDON], SOURCES, JAN20)
    (ph,) = report.parks
    assert (len(ph.expected), len(ph.received_any), ph.completeness) == (60, 60, 1.0)
    assert report.healthy and report.flagged == [] and not report.no_data


def test_exactly_90_percent_passes_and_just_under_is_flagged(storage: Storage) -> None:
    """60 expected. Missing 6 -> 54/60 = 90.0% exactly: passes.
    Missing 7 -> 53/60 = 88.3%: flagged."""
    slots = expected_slots(LONDON, JAN20)
    for src in SOURCES:
        fill(storage, LONDON, src, slots[:12] + slots[18:])  # drops slots 12..17 = 6 polls
    ok = check_day(storage, [LONDON], SOURCES, JAN20)
    assert len(ok.parks[0].received_any) == 54 and ok.healthy

    other = park("other", "Europe/London")
    for src in SOURCES:
        fill(storage, other, src, slots[:12] + slots[19:])  # drops 7 polls
    bad = check_day(storage, [other], SOURCES, JAN20)
    ph = bad.parks[0]
    assert len(ph.received_any) == 53 and ph.below_threshold and not bad.healthy
    assert bad.flagged == [ph] and bad.title.endswith("gaps on 2027-01-20")


def test_a_slot_counts_for_the_park_if_either_source_stored_it(storage: Storage) -> None:
    """Queue-Times has slots 0-29, ThemeParks.wiki has 30-59: the park has all 60 between them,
    but each source is only 50%, so the park figure is 100% yet both sources are flagged."""
    slots = expected_slots(LONDON, JAN20)
    fill(storage, LONDON, QT, slots[:30])
    fill(storage, LONDON, TW, slots[30:])
    report = check_day(storage, [LONDON], SOURCES, JAN20)
    ph = report.parks[0]
    assert ph.completeness == 1.0 and not ph.below_threshold
    assert ph.sources_below_threshold(SOURCES) == [QT, TW]
    assert not report.healthy


def test_one_dead_source_is_flagged_though_the_park_figure_is_fine(storage: Storage) -> None:
    fill(storage, LONDON, QT, expected_slots(LONDON, JAN20))
    report = check_day(storage, [LONDON], SOURCES, JAN20)
    ph = report.parks[0]
    assert ph.completeness == 1.0 and ph.source_completeness(TW) == 0.0
    assert report.flagged == [ph] and not report.healthy
    assert "source gap: ThemeParks.wiki" in render_report(report)


def test_no_data_at_all_is_reported_as_no_data(storage: Storage) -> None:
    report = check_day(storage, [LONDON, PARIS], SOURCES, JAN20)
    assert report.no_data and not report.healthy
    assert report.title == "Collector health: no data received on 2027-01-20"
    assert "No snapshots at all were found" in render_report(report)


def test_data_for_other_days_or_parks_is_not_counted(storage: Storage) -> None:
    fill(storage, LONDON, QT, expected_slots(LONDON, date(2027, 1, 19)))  # wrong day
    fill(storage, PARIS, QT, expected_slots(LONDON, JAN20))  # wrong park
    report = check_day(storage, [LONDON], SOURCES, JAN20)
    assert report.no_data and len(report.parks[0].received_any) == 0


def test_slots_outside_the_window_do_not_inflate_the_count(storage: Storage) -> None:
    """A snapshot at 03:07 is not in the 08:00-23:00 window, so it must not make up for a gap."""
    slots = expected_slots(LONDON, JAN20)
    fill(storage, LONDON, QT, [*slots[:30], utc(2027, 1, 20, 3, 7), utc(2027, 1, 20, 3, 22)])
    ph = check_day(storage, [LONDON], SOURCES, JAN20).parks[0]
    assert len(ph.received_any) == 30 and ph.completeness == 0.5


def test_only_parsed_snapshots_count_not_raw_responses(storage: Storage) -> None:
    for s in expected_slots(LONDON, JAN20):
        storage.put_raw_response(QT, LONDON.key, s, b"{}")
    report = check_day(storage, [LONDON], SOURCES, JAN20)
    assert report.no_data


def test_a_park_with_nothing_expected_is_not_a_failure(storage: Storage) -> None:
    report = check_day(storage, [LONDON], SOURCES, JAN20, window=lambda _p, _s: False)
    ph = report.parks[0]
    assert ph.completeness is None and not ph.below_threshold
    assert report.healthy and not report.no_data


def test_window_crossing_utc_midnight_reads_both_storage_dates(storage: Storage) -> None:
    nz = park("nz", "Pacific/Auckland")
    for src in SOURCES:
        fill(storage, nz, src, expected_slots(nz, date(2027, 6, 15)))
    assert check_day(storage, [nz], SOURCES, date(2027, 6, 15)).healthy


def test_a_park_with_many_gaps_is_reported_and_others_are_not(storage: Storage) -> None:
    slots = expected_slots(LONDON, JAN20)
    for src in SOURCES:
        fill(storage, PARIS, src, expected_slots(PARIS, JAN20))
        fill(storage, LONDON, src, slots[:20])
    report = check_day(storage, [LONDON, PARIS], SOURCES, JAN20)
    assert [p.park.key for p in report.flagged] == ["thorpe_park"]


# ------------------------------------ report text ------------------------------------
def test_missing_runs_are_shown_in_the_parks_local_time(storage: Storage) -> None:
    """Paris in January is UTC+1. Missing 11:07Z and 11:22Z is 12:07-12:22 local (2 polls);
    missing 15:37Z alone is 16:37 local (1 poll)."""
    slots = expected_slots(PARIS, JAN20)
    gone = {utc(2027, 1, 20, 11, 7), utc(2027, 1, 20, 11, 22), utc(2027, 1, 20, 15, 37)}
    keep = [s for s in slots if s not in gone]
    for src in SOURCES:
        fill(storage, PARIS, src, keep[:30])  # only 30 kept: well under 90%
    text = render_report(check_day(storage, [PARIS], SOURCES, JAN20))
    assert "Missing polls (local time" in text
    assert "below 90%: excluded under K6" in text
    assert "| Efteling Like | 2027-01-20 | 60 | 30 | 50.0% | 30/60 | 30/60 |" in text


def test_missing_run_formatting_for_consecutive_and_single_slots() -> None:
    from zoneinfo import ZoneInfo

    from ops_index.health import _runs

    missing = [utc(2027, 1, 20, 11, 7), utc(2027, 1, 20, 11, 22), utc(2027, 1, 20, 15, 37)]
    assert _runs(missing, ZoneInfo("Europe/Paris")) == ["12:07-12:22 (2 polls)", "16:37 (1 poll)"]
    assert _runs([], ZoneInfo("Europe/Paris")) == []


def test_report_says_it_describes_collection_not_park_performance(storage: Storage) -> None:
    text = render_report(check_day(storage, [LONDON], SOURCES, JAN20))
    assert "**ParkWatch's own data collection**, not how any park is running" in text


def test_default_check_date_is_yesterday_utc() -> None:
    assert default_check_date(utc(2027, 1, 21, 7, 17)) == date(2027, 1, 20)
    assert default_check_date(utc(2027, 1, 21, 0, 0)) == date(2027, 1, 20)
    assert default_check_date(utc(2027, 3, 1, 23, 59)) == date(2027, 2, 28)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (
            "raw/queue_times/2027/01/20/thorpe_park/0807.jsonl.gz",
            ("queue_times", "thorpe_park", utc(2027, 1, 20, 8, 7)),
        ),
        ("raw_response/queue_times/2027/01/20/thorpe_park/0807.json.gz", None),
        ("raw/queue_times/2027/13/20/thorpe_park/0807.jsonl.gz", None),  # month 13
        ("raw/queue_times/2027/01/20/thorpe_park/2507.jsonl.gz", None),  # hour 25
        ("raw/queue_times/2027/01/20/thorpe_park/0807.jsonl", None),
        ("raw/queue_times/2027/01/20/Thorpe Park/0807.jsonl.gz", None),
    ],
)
def test_parse_snapshot_key(key: str, expected: object) -> None:
    assert parse_snapshot_key(key) == expected


# ------------------------------------- command -------------------------------------
@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, storage: Storage) -> Storage:
    monkeypatch.setattr(health_cli.Storage, "from_env", classmethod(lambda cls, env: storage))
    return storage


def parks_file(tmp_path: Path) -> Path:
    p = tmp_path / "parks.yaml"
    p.write_text(
        """
parks:
  - key: thorpe_park
    name: "Thorpe Park"
    country: GB
    queue_times_id: 2
    themeparks_wiki_id: b08d9272-d070-4580-9fcd-375270b191a7
    timezone: Europe/London
    latitude: 51.4
    longitude: -0.5
    region: europe
    operator: "Merlin"
""",
        encoding="utf-8",
    )
    return p


def test_command_exit_0_when_healthy(wired: Storage, tmp_path: Path) -> None:
    for src in SOURCES:
        fill(wired, LONDON, src, expected_slots(LONDON, JAN20))
    assert health_cli.run_health_command(parks_file(tmp_path), JAN20, None, None) == 0


def test_command_exit_10_and_writes_report_when_gaps(wired: Storage, tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    code = health_cli.run_health_command(parks_file(tmp_path), JAN20, None, out)
    assert code == 10
    assert out.read_text().startswith("# Collector health: no data received on 2027-01-20")


def test_not_before_skips_the_automatic_check(wired: Storage, tmp_path: Path) -> None:
    """With no --date the day is yesterday; a --not-before in the future means collection has not
    started, so nothing is checked and no report is written."""
    out = tmp_path / "report.md"
    code = health_cli.run_health_command(parks_file(tmp_path), None, date(2999, 1, 1), out)
    assert code == 0 and not out.exists()


def test_explicit_date_is_always_checked_even_before_not_before(
    wired: Storage, tmp_path: Path
) -> None:
    out = tmp_path / "report.md"
    code = health_cli.run_health_command(parks_file(tmp_path), JAN20, date(2999, 1, 1), out)
    assert code == 10 and out.exists()


def test_command_exit_1_when_storage_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from botocore.exceptions import EndpointConnectionError

    class Broken:
        def list_objects_v2(self, **_: object) -> None:
            raise EndpointConnectionError(endpoint_url="https://x")

    broken = Storage(Broken(), BUCKET)
    monkeypatch.setattr(health_cli.Storage, "from_env", classmethod(lambda cls, env: broken))
    assert health_cli.run_health_command(parks_file(tmp_path), JAN20, None, None) == 1
    assert "could not read storage" in capsys.readouterr().out


def test_command_exit_3_on_missing_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.delenv(k, raising=False)
    assert health_cli.run_health_command(parks_file(tmp_path), JAN20, None, None) == 3
    assert "R2_BUCKET" in capsys.readouterr().out


def test_bad_date_input_is_exit_2_from_argparse() -> None:
    """Argparse owns exit code 2, so a mistyped date can't be mistaken for a configuration error."""
    from ops_index.cli import main

    with pytest.raises(SystemExit) as exc:
        main(["health", "--date", "21/12/2026"])
    assert exc.value.code == 2


def test_next_day_data_after_midnight_utc_is_found(storage: Storage) -> None:
    """Sanity check that a day's slots never reach the following UTC date for UK/EU parks, so a
    check run just after midnight UTC sees a complete day."""
    last = max(expected_slots(PARIS, date(2027, 7, 20)))
    assert last + timedelta(minutes=15) < utc(2027, 7, 21, 0, 0)
