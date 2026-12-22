"""Storage tests against moto's in-memory S3. No real R2 is touched."""

import gzip
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import boto3
import pytest
from moto import mock_aws

from ops_index.models import Snapshot
from ops_index.storage import (
    Storage,
    StorageConfigError,
    raw_response_key,
    slot_for,
    snapshots_key,
)

BUCKET = "ops-index-data"


def utc(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def row(ride: str = "1", wait: int | None = 10, name: str = "Nemesis Inferno") -> Snapshot:
    return Snapshot(
        polled_at="2026-12-21T08:07:03Z",
        source="queue_times",
        park_id="thorpe_park",
        source_park_id="2",
        ride_id=f"src:queue_times:{ride}",
        source_ride_id=ride,
        ride_name=name,
        is_open=wait is not None,
        wait_minutes=wait,
        source_updated_at="2026-12-21T08:05:00.000Z",
        status_raw=None,
    )


@pytest.fixture
def storage() -> Iterator[Storage]:
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield Storage(client, BUCKET)


# ------------------------------------- slots and keys -------------------------------------
@pytest.mark.parametrize(
    ("polled", "slot"),
    [
        (utc(2026, 12, 21, 8, 7, 0), utc(2026, 12, 21, 8, 7)),  # exactly on a cron minute
        (utc(2026, 12, 21, 8, 9, 41), utc(2026, 12, 21, 8, 7)),  # delayed run, same slot
        (utc(2026, 12, 21, 8, 21, 59), utc(2026, 12, 21, 8, 7)),  # last second of the slot
        (utc(2026, 12, 21, 8, 22, 0), utc(2026, 12, 21, 8, 22)),  # next slot starts
        (utc(2026, 12, 21, 8, 36, 0), utc(2026, 12, 21, 8, 22)),
        (utc(2026, 12, 21, 8, 52, 30), utc(2026, 12, 21, 8, 52)),
        (utc(2026, 12, 21, 8, 6, 59), utc(2026, 12, 21, 7, 52)),  # before :07 rolls back an hour
        (utc(2026, 12, 21, 0, 3, 0), utc(2026, 12, 20, 23, 52)),  # rolls back across midnight
        (utc(2027, 1, 1, 0, 6, 0), utc(2026, 12, 31, 23, 52)),  # ...and across the year
    ],
)
def test_slot_for(polled: datetime, slot: datetime) -> None:
    assert slot_for(polled) == slot


def test_slot_for_converts_other_timezones_to_utc() -> None:
    """09:09 at UTC+1 is 08:09 UTC, which is in the 08:07 slot."""
    local = datetime(2026, 12, 21, 9, 9, tzinfo=timezone(timedelta(hours=1)))
    assert slot_for(local) == utc(2026, 12, 21, 8, 7)


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        slot_for(datetime(2026, 12, 21, 8, 7))


def test_key_layout_matches_plan() -> None:
    slot = utc(2026, 3, 5, 9, 22)
    assert snapshots_key("queue_times", "thorpe_park", slot) == (
        "raw/queue_times/2026/03/05/thorpe_park/0922.jsonl.gz"
    )
    assert raw_response_key("themeparks_wiki", "efteling", slot) == (
        "raw_response/themeparks_wiki/2026/03/05/efteling/0922.json.gz"
    )


# --------------------------------------- round trip ---------------------------------------
def test_round_trip(storage: Storage) -> None:
    slot = utc(2026, 12, 21, 8, 7)
    rows = [row("1", 10), row("2", None), row("3", 0, "Le Passage Enchanté d'Aladdin")]
    key = storage.put_snapshots("queue_times", "thorpe_park", slot, rows)
    assert key == "raw/queue_times/2026/12/21/thorpe_park/0807.jsonl.gz"
    assert storage.read_snapshots(key) == rows


def test_stored_object_is_gzipped_jsonl(storage: Storage) -> None:
    key = storage.put_snapshots("queue_times", "thorpe_park", utc(2026, 12, 21, 8, 7), [row()])
    raw = storage._client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
    lines = gzip.decompress(raw).decode().splitlines()
    assert len(lines) == 1 and lines[0].startswith('{"polled_at":"2026-12-21T08:07:03Z"')


def test_rerunning_the_same_slot_overwrites_not_duplicates(storage: Storage) -> None:
    """Idempotence: a second run in the same 15-minute slot replaces the first run's file."""
    first = utc(2026, 12, 21, 8, 7)
    storage.put_snapshots("queue_times", "thorpe_park", first, [row("1", 10)])
    again = slot_for(utc(2026, 12, 21, 8, 12))  # a re-run five minutes later
    storage.put_snapshots("queue_times", "thorpe_park", again, [row("1", 25)])
    keys = storage.list_keys("raw/")
    assert keys == ["raw/queue_times/2026/12/21/thorpe_park/0807.jsonl.gz"]
    assert storage.read_snapshots(keys[0])[0].wait_minutes == 25


def test_different_slots_parks_and_sources_do_not_collide(storage: Storage) -> None:
    storage.put_snapshots("queue_times", "thorpe_park", utc(2026, 12, 21, 8, 7), [row()])
    storage.put_snapshots("queue_times", "thorpe_park", utc(2026, 12, 21, 8, 22), [row()])
    storage.put_snapshots("queue_times", "efteling", utc(2026, 12, 21, 8, 7), [row()])
    storage.put_snapshots("themeparks_wiki", "thorpe_park", utc(2026, 12, 21, 8, 7), [row()])
    assert len(storage.list_keys("raw/")) == 4


def test_raw_response_is_stored_unchanged(storage: Storage) -> None:
    body = '{"lands":[],"note":"Enchanté ™"}'.encode()
    key = storage.put_raw_response("queue_times", "thorpe_park", utc(2026, 12, 21, 8, 7), body)
    assert storage.read_object(key) == body


def test_gzip_output_is_deterministic(storage: Storage) -> None:
    slot = utc(2026, 12, 21, 8, 7)
    k = storage.put_snapshots("queue_times", "thorpe_park", slot, [row()])
    one = storage._client.get_object(Bucket=BUCKET, Key=k)["Body"].read()
    storage.put_snapshots("queue_times", "thorpe_park", slot, [row()])
    two = storage._client.get_object(Bucket=BUCKET, Key=k)["Body"].read()
    assert one == two


def test_empty_snapshot_file_is_refused(storage: Storage) -> None:
    with pytest.raises(ValueError, match="empty"):
        storage.put_snapshots("queue_times", "thorpe_park", utc(2026, 12, 21, 8, 7), [])


def test_list_keys_paginates(storage: Storage) -> None:
    for i in range(1005):  # S3 lists at most 1000 keys per call
        storage._client.put_object(Bucket=BUCKET, Key=f"raw/x/{i:05d}", Body=b"")
    assert len(storage.list_keys("raw/")) == 1005


# ---------------------------------------- config ----------------------------------------
def test_from_env_reports_every_missing_variable() -> None:
    with pytest.raises(StorageConfigError) as exc:
        Storage.from_env({"R2_ACCOUNT_ID": "abc"})
    assert "R2_ACCESS_KEY_ID" in str(exc.value) and "R2_BUCKET" in str(exc.value)
    assert "R2_ACCOUNT_ID" not in str(exc.value)


def test_from_env_never_echoes_secrets() -> None:
    env = {
        "R2_ACCOUNT_ID": "acct",
        "R2_ACCESS_KEY_ID": "AKIDEXAMPLE",
        "R2_SECRET_ACCESS_KEY": "SECRETEXAMPLE",
        "R2_BUCKET": "",
    }
    with pytest.raises(StorageConfigError) as exc:
        Storage.from_env(env)
    assert "SECRETEXAMPLE" not in str(exc.value) and "AKIDEXAMPLE" not in str(exc.value)


def test_from_env_builds_client_for_r2_endpoint() -> None:
    env = {
        "R2_ACCOUNT_ID": "acct123",
        "R2_ACCESS_KEY_ID": "k",
        "R2_SECRET_ACCESS_KEY": "s",
        "R2_BUCKET": BUCKET,
    }
    st = Storage.from_env(env)
    assert st.bucket == BUCKET
    assert st._client.meta.endpoint_url == "https://acct123.r2.cloudflarestorage.com"
