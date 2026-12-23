"""effective_window, schedules_for and the collect/health agreement (ADR-009 step 2).

Rule under test: a slot is polled if it is inside the default 08:00-23:00 local window OR inside
published OPERATING hours +/- 1h. It is never narrower than the default. Every expected value is
worked out by hand in the docstrings. Slots are :07 :22 :37 :52 UTC.
"""

import gzip
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from ops_index.config import Park
from ops_index.health import check_parks, last_complete_day
from ops_index.models import ScheduleEntry, ScheduleRecord, Snapshot
from ops_index.schedule import (
    default_window,
    effective_window,
    expected_slots,
    window_from,
)
from ops_index.schedule_store import schedules_for
from ops_index.storage import Storage, schedule_key

BUCKET = "ops-index-data"


def utc(y: int, mo: int, d: int, h: int, mi: int) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def park(key: str, tz: str) -> Park:
    return Park(key, key, "XX", 1, f"{key}-tw", tz, 0.0, 0.0, "europe")


def op(day: str, opens: str, closes: str, kind: str = "OPERATING") -> ScheduleEntry:
    """A schedule entry for local date `day`; times are 'HH:MM' on `day` at +01:00 (Paris winter),
    or a full ISO timestamp when the closing falls on another date."""

    def iso(t: str) -> str:
        return t if "T" in t else f"{day}T{t}:00+01:00"

    return ScheduleEntry(day, kind, iso(opens), iso(closes))


def rec(key: str, fetched: str, *entries: ScheduleEntry) -> ScheduleRecord:
    return ScheduleRecord(key, fetched, tuple(entries))


PARIS = park("dlp", "Europe/Paris")
LONDON = park("thorpe", "Europe/London")
LA = park("dlr", "America/Los_Angeles")

# Disneyland Paris, New Year's Eve: 09:00 +01:00 to 01:00 +01:00 on 1 Jan (= 08:00Z to 00:00Z).
NYE = rec(
    "dlp",
    "2026-12-31T05:47:00Z",
    op("2026-12-31", "09:00", "2027-01-01T01:00:00+01:00"),
)  # fmt: skip


# ------------------------------------- effective_window -------------------------------------
@pytest.mark.parametrize(
    ("slot", "expected", "why"),
    [
        (utc(2026, 12, 31, 12, 7), True, "13:07 local: inside the default window"),
        (utc(2026, 12, 31, 22, 7), True, "23:07 local: past the default, inside 01:00 + 1h"),
        (utc(2027, 1, 1, 0, 52), True, "01:52 local 1 Jan: last slot before 02:00 local"),
        (utc(2027, 1, 1, 1, 7), False, "02:07 local: past closing + 1h, outside the default"),
        (
            utc(2026, 12, 31, 6, 52),
            False,
            "07:52 local: before default, schedule opens 08:00Z-1h=07:00Z... ",
        ),
    ],
)
def test_effective_window_extends_past_the_default_for_late_hours(
    slot: datetime, expected: bool, why: str
) -> None:
    assert effective_window(PARIS, slot, NYE) is expected, why


def test_effective_window_is_the_published_margin_before_opening_too() -> None:
    """A park opening at 07:00 local publishes hours 07:00-17:00 +01:00 = 06:00Z-16:00Z, so with
    -1h the window starts at 05:00Z = 06:00 local, before the default 08:00. Slot 05:07Z = 06:07
    local is in; 04:52Z = 05:52 local is out."""
    early = rec(
        "dlp", "2027-01-10T05:47:00Z",
        op("2027-01-10", "07:00", "17:00"),
    )  # fmt: skip
    assert effective_window(PARIS, utc(2027, 1, 10, 5, 7), early) is True
    assert effective_window(PARIS, utc(2027, 1, 10, 4, 52), early) is False


def test_effective_window_is_never_narrower_than_the_default() -> None:
    """A short published day (10:00-16:00) must NOT cut polling at, say, 20:07 local, which the
    default window covers. Checked over every slot of the day: effective >= default everywhere."""
    short = rec(
        "dlp", "2027-01-10T05:47:00Z",
        op("2027-01-10", "10:00", "16:00"),
    )  # fmt: skip
    for i in range(96):
        slot = utc(2027, 1, 10, 0, 7) + timedelta(minutes=15 * i)
        if default_window(PARIS, slot):
            assert effective_window(PARIS, slot, short) is True, slot


def test_no_schedule_is_exactly_the_default_window() -> None:
    for i in range(96):
        slot = utc(2027, 1, 10, 0, 7) + timedelta(minutes=15 * i)
        assert effective_window(PARIS, slot, None) is default_window(PARIS, slot)


def test_extra_hours_do_not_extend_the_window() -> None:
    """Only OPERATING counts. EXTRA_HOURS 06:00-07:00 local must not pull the window earlier."""
    r = rec(
        "dlp", "2027-01-10T05:47:00Z",
        op("2027-01-10", "06:00", "07:00", "EXTRA_HOURS"),
        op("2027-01-10", "09:00", "22:00"),
    )  # fmt: skip
    # 06:07Z = 07:07 local: inside EXTRA_HOURS + 1h, but OPERATING 09:00 - 1h = 08:00 local: out.
    assert effective_window(PARIS, utc(2027, 1, 10, 6, 7), r) is False


def test_window_from_maps_each_park_to_its_own_schedule() -> None:
    w = window_from({"dlp": NYE, "thorpe": None})
    assert w(PARIS, utc(2026, 12, 31, 22, 7)) is True  # DLP late opening
    assert w(LONDON, utc(2026, 12, 31, 23, 7)) is False  # 23:07 London, no schedule: default only
    assert w(park("unknown", "Europe/Paris"), utc(2026, 12, 31, 12, 7)) is True  # not in map


# -------------------------------------- schedules_for --------------------------------------
@pytest.fixture
def storage() -> Iterator[Storage]:
    with mock_aws():
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket=BUCKET)
        yield Storage(c, BUCKET)


def test_schedules_for_uses_that_days_file(storage: Storage) -> None:
    storage.put_schedule(NYE)
    lookup = schedules_for(storage, [PARIS, LONDON], date(2026, 12, 31))
    assert lookup.schedules == {"dlp": NYE, "thorpe": None}
    assert lookup.found == 1 and lookup.errors == 0
    assert lookup.fetched_on == {"dlp": date(2026, 12, 31)}


def test_schedules_for_falls_back_to_an_earlier_day_within_the_lookback(storage: Storage) -> None:
    """Fetched on 29 Dec, asked for 31 Dec: 2 days back is inside the 3-day lookback."""
    older = rec("dlp", "2026-12-29T05:47:00Z", *NYE.entries)
    storage.put_schedule(older)
    lookup = schedules_for(storage, [PARIS], date(2026, 12, 31))
    assert lookup.schedules["dlp"] == older and lookup.fetched_on["dlp"] == date(2026, 12, 29)


def test_schedules_for_ignores_files_older_than_the_lookback(storage: Storage) -> None:
    """Fetched on 27 Dec, asked for 31 Dec: 4 days back is outside the 3-day lookback."""
    storage.put_schedule(rec("dlp", "2026-12-27T05:47:00Z", *NYE.entries))
    assert schedules_for(storage, [PARIS], date(2026, 12, 31)).schedules["dlp"] is None


def test_the_newest_file_wins(storage: Storage) -> None:
    storage.put_schedule(rec("dlp", "2026-12-29T05:47:00Z"))
    storage.put_schedule(NYE)
    assert schedules_for(storage, [PARIS], date(2026, 12, 31)).schedules["dlp"] == NYE


def test_a_corrupt_schedule_file_falls_back_to_default_and_is_counted(storage: Storage) -> None:
    key = schedule_key("themeparks_wiki", "dlp", date(2026, 12, 31))
    storage._client.put_object(Bucket=BUCKET, Key=key, Body=b"not gzip at all")
    lookup = schedules_for(storage, [PARIS], date(2026, 12, 31))
    assert lookup.schedules["dlp"] is None and lookup.errors == 1


def test_a_schedule_with_bad_json_falls_back_and_is_counted(storage: Storage) -> None:
    key = schedule_key("themeparks_wiki", "dlp", date(2026, 12, 31))
    storage._client.put_object(Bucket=BUCKET, Key=key, Body=gzip.compress(b'{"park_id": 1}'))
    lookup = schedules_for(storage, [PARIS], date(2026, 12, 31))
    assert lookup.schedules["dlp"] is None and lookup.errors == 1


def test_unreachable_storage_falls_back_to_default_for_every_park() -> None:
    from botocore.exceptions import EndpointConnectionError

    class Down:
        def list_objects_v2(self, **_: object) -> None:
            raise EndpointConnectionError(endpoint_url="https://x")

    lookup = schedules_for(Storage(Down(), BUCKET), [PARIS, LONDON], date(2026, 12, 31))
    assert lookup.schedules == {"dlp": None, "thorpe": None}
    assert lookup.errors == 4  # 1 list call per day: the day itself + 3 days back


def test_no_storage_means_default_for_every_park() -> None:
    assert schedules_for(None, [PARIS], date(2026, 12, 31)).schedules == {"dlp": None}


def test_other_parks_files_are_not_read(storage: Storage) -> None:
    storage.put_schedule(rec("someone_else", "2026-12-31T05:47:00Z"))
    assert schedules_for(storage, [PARIS], date(2026, 12, 31)).schedules == {"dlp": None}


# ---------------------------- collect and health must agree (K6) ----------------------------
def row() -> Snapshot:
    return Snapshot(
        "2026-12-31T22:07:00Z", "queue_times", "dlp", "4", "r", "1", "N", True, 5, None, None
    )  # fmt: skip


def test_health_expects_the_late_slots_the_collector_polls(storage: Storage) -> None:
    """DLP on 31 Dec with the New Year schedule (open until 01:00 local, so polled until 02:00).
    Paris is UTC+1. Default window 08:00-23:00 local = 07:00Z-22:00Z: slots 07:07Z..21:52Z = 60.
    The schedule adds 23:00-24:00 local on the 31st = 22:07, 22:22, 22:37, 22:52Z = 4 slots.
    Expected for local 31 Dec = 64, from 07:07Z to 22:52Z.
    (Hand-check correction: 23:07Z is already 00:07 local on 1 Jan, so it belongs to 1 Jan.)
    The collector polls exactly those slots, and health with full data reports 100%."""
    storage.put_schedule(NYE)
    window = window_from(schedules_for(storage, [PARIS], date(2026, 12, 31)).schedules)
    slots = expected_slots(PARIS, date(2026, 12, 31), window)
    assert len(slots) == 64
    assert slots[0] == utc(2026, 12, 31, 7, 7) and slots[-1] == utc(2026, 12, 31, 22, 52)

    for src in ("queue_times", "themeparks_wiki"):
        for s in slots:
            storage.put_snapshots(src, "dlp", s, [row()])
    report = check_parks(
        storage, [PARIS], ["queue_times", "themeparks_wiki"], {"dlp": date(2026, 12, 31)}
    )
    (ph,) = report.parks
    assert len(ph.expected) == 64 and ph.completeness == 1.0 and report.healthy


def test_after_midnight_late_slots_count_for_the_next_local_day(storage: Storage) -> None:
    """The same opening continues to 02:00 local on 1 Jan = 01:00Z. Slots 23:07Z on the 31st to
    00:52Z on the 1st are 00:07-01:52 local on 1 Jan: 8 slots. They are expected on **1 Jan**,
    on top of 1 Jan's own default 60, using the schedule fetched on 31 Dec (inside the lookback).
    So local 1 Jan expects 68 with the 31 Dec schedule, and 60 without any schedule."""
    storage.put_schedule(NYE)
    lookups = {
        d: schedules_for(storage, [PARIS], d) for d in (date(2026, 12, 31), date(2027, 1, 1))
    }
    from ops_index.health import _window_for

    slots = expected_slots(PARIS, date(2027, 1, 1), _window_for(lookups))
    after_midnight = [s for s in slots if s < utc(2027, 1, 1, 1, 0)]
    assert [s.strftime("%d %H:%M") for s in after_midnight] == [
        "31 23:07", "31 23:22", "31 23:37", "31 23:52",
        "01 00:07", "01 00:22", "01 00:37", "01 00:52",
    ]  # fmt: skip
    assert len(slots) == 68
    assert len(expected_slots(PARIS, date(2027, 1, 1))) == 60


def test_health_flags_missing_late_slots(storage: Storage) -> None:
    """Same 31 Dec, but the collector missed the 4 late slots (23:07-23:52 local).
    60 of 64 = 93.75%: at or above 90%, so the park passes, but the 4 slots are still counted as
    missing. Missing 7 or more of 64 (57/64 = 89.1%) would flag it. Both are checked."""
    storage.put_schedule(NYE)
    window = window_from(schedules_for(storage, [PARIS], date(2026, 12, 31)).schedules)
    slots = expected_slots(PARIS, date(2026, 12, 31), window)
    srcs = ["queue_times", "themeparks_wiki"]
    for src in srcs:
        for s in slots[:60]:
            storage.put_snapshots(src, "dlp", s, [row()])
    ph = check_parks(storage, [PARIS], srcs, {"dlp": date(2026, 12, 31)}).parks[0]
    assert len(ph.received_any) == 60 and len(ph.missing) == 4 and not ph.below_threshold

    other = park("dlp2", "Europe/Paris")
    storage.put_schedule(rec("dlp2", "2026-12-31T05:47:00Z", *NYE.entries))
    for src in srcs:
        for s in slots[:57]:
            storage.put_snapshots(src, "dlp2", s, [row()])
    ph2 = check_parks(storage, [other], srcs, {"dlp2": date(2026, 12, 31)}).parks[0]
    assert len(ph2.expected) == 64 and len(ph2.received_any) == 57 and ph2.below_threshold


def test_without_schedules_health_expects_the_default_60(storage: Storage) -> None:
    report = check_parks(storage, [PARIS], ["queue_times"], {"dlp": date(2026, 12, 31)})
    assert len(report.parks[0].expected) == 60


# ------------------------------ last complete local day (global) ------------------------------
@pytest.mark.parametrize(
    ("tz", "now", "expected", "why"),
    [
        ("Europe/London", utc(2027, 1, 21, 8, 17), date(2027, 1, 20), "08:17 GMT, yesterday"),
        ("Asia/Tokyo", utc(2027, 1, 21, 8, 17), date(2027, 1, 20), "17:17 JST on the 21st"),
        ("Australia/Brisbane", utc(2027, 1, 21, 8, 17), date(2027, 1, 20), "18:17 AEST, no DST"),
        (
            "America/Los_Angeles",
            utc(2027, 1, 21, 8, 17),
            date(2027, 1, 20),
            "00:17 PST on the 21st",
        ),
        (
            "America/Los_Angeles",
            utc(2027, 1, 21, 7, 17),
            date(2027, 1, 19),
            "23:17 PST on the 20th",
        ),
        (
            "America/Los_Angeles",
            utc(2027, 3, 15, 8, 17),
            date(2027, 3, 14),
            "01:17 PDT after 14 Mar",
        ),
        (
            "America/Los_Angeles",
            utc(2027, 11, 8, 8, 17),
            date(2027, 11, 7),
            "00:17 PST after 7 Nov",
        ),
        ("America/Mexico_City", utc(2027, 7, 21, 8, 17), date(2027, 7, 20), "02:17 CST, no DST"),
        ("Pacific/Auckland", utc(2027, 1, 21, 8, 17), date(2027, 1, 20), "21:17 NZDT on the 21st"),
    ],
)
def test_last_complete_day(tz: str, now: datetime, expected: date, why: str) -> None:
    assert last_complete_day(park("p", tz), now) == expected, why


@pytest.mark.parametrize(
    ("tz", "day", "slots", "why"),
    [
        ("America/Los_Angeles", date(2027, 3, 14), 60, "23-hour day; window still 08:00-23:00 PDT"),
        ("America/Los_Angeles", date(2027, 11, 7), 60, "25-hour day; window still 08:00-23:00 PST"),
        ("America/New_York", date(2027, 3, 14), 60, "US spring forward"),
        ("Australia/Sydney", date(2027, 4, 4), 60, "southern hemisphere, clocks back"),
        ("Australia/Sydney", date(2027, 10, 3), 60, "southern hemisphere, clocks forward"),
        ("Australia/Brisbane", date(2027, 4, 4), 60, "no DST"),
        ("America/Mexico_City", date(2027, 4, 4), 60, "no DST since 2022"),
    ],
)
def test_default_window_is_60_slots_on_global_changeover_days(
    tz: str, day: date, slots: int, why: str
) -> None:
    """08:00-23:00 local is 15 hours x 4 = 60 slots whether the local day has 23, 24 or 25 hours,
    because the changeovers happen at night, outside the window."""
    assert len(expected_slots(park("p", tz), day)) == slots, why


def test_us_spring_forward_shifts_the_utc_slots_by_an_hour() -> None:
    """Los Angeles: 13 Mar 2027 is PST (UTC-8), so 08:07 local = 16:07Z. 15 Mar is PDT (UTC-7),
    so 08:07 local = 15:07Z."""
    assert expected_slots(LA, date(2027, 3, 13))[0] == utc(2027, 3, 13, 16, 7)
    assert expected_slots(LA, date(2027, 3, 15))[0] == utc(2027, 3, 15, 15, 7)


def test_a_los_angeles_day_spans_two_utc_dates_and_health_reads_both(storage: Storage) -> None:
    """LA 20 Jan, 08:00-23:00 PST = 16:00Z on the 20th to 07:00Z on the 21st. Slots 16:07..23:52Z
    on the 20th = 32, and 00:07..06:52Z on the 21st = 28. Total 60, across two storage dates."""
    slots = expected_slots(LA, date(2027, 1, 20))
    assert sum(s.date() == date(2027, 1, 20) for s in slots) == 32
    assert sum(s.date() == date(2027, 1, 21) for s in slots) == 28
    for s in slots:
        storage.put_snapshots("queue_times", "dlr", s, [row()])
    report = check_parks(storage, [LA], ["queue_times"], {"dlr": date(2027, 1, 20)})
    assert report.parks[0].completeness == 1.0
