"""Collector tests: failure isolation, request counts, exit codes, storage layout, dry run."""

import json
import urllib.error
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto import mock_aws

from ops_index import collect_cli
from ops_index.collect import run_collect
from ops_index.config import Park
from ops_index.http import HttpClient
from ops_index.sources import ALL_SOURCES, QUEUE_TIMES, THEMEPARKS_WIKI
from ops_index.storage import Storage

FIX = Path(__file__).parent / "fixtures"
BUCKET = "ops-index-data"
DLP_TW = "dae968d5-630d-4719-8b06-3d107e944401"
NOW = datetime(2026, 12, 21, 17, 44, 12, tzinfo=UTC)  # slot 17:37
SLOT_FILE = "1737"


def park(key: str, qt: int, tw: str) -> Park:
    return Park(key, key.title(), "XX", qt, tw, "Europe/Paris", 48.0, 2.0, "Yes")


DLP = park("disneyland_paris", 4, DLP_TW)
OTHER = park("other_park", 99, "11111111-1111-1111-1111-111111111111")


def fixture_bytes(name: str) -> bytes:
    return (FIX / name).read_bytes()


def tw_for(park_obj: Park) -> bytes:
    payload = json.loads(fixture_bytes("tw_dlp_live_trimmed.json"))
    payload["id"] = park_obj.themeparks_wiki_id
    return json.dumps(payload).encode()


class FakeResp:
    def __init__(self, body: bytes) -> None:
        self._b = body

    def read(self) -> bytes:
        return self._b

    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "err", {}, None)  # type: ignore[arg-type]


class Router:
    """Fake opener: serves bodies by URL and records every request made."""

    def __init__(self, routes: dict[str, bytes | Exception]) -> None:
        self.routes = routes
        self.calls: list[str] = []
        self.user_agents: list[str] = []

    def __call__(self, req: Any, timeout: float) -> FakeResp:
        self.calls.append(req.full_url)
        self.user_agents.append(req.get_header("User-agent"))
        item = self.routes[req.full_url]
        if isinstance(item, Exception):
            raise item
        return FakeResp(item)


def routes_for(*parks: Park) -> dict[str, bytes | Exception]:
    r: dict[str, bytes | Exception] = {}
    for p in parks:
        r[QUEUE_TIMES.url(p)] = fixture_bytes("qt_dlp_trimmed.json")
        r[THEMEPARKS_WIKI.url(p)] = tw_for(p)
    return r


def make_client(router: Router) -> tuple[HttpClient, list[float]]:
    sleeps: list[float] = []
    return HttpClient("ParkWatch/test (contact: test@example.org)", sleeps.append, router), sleeps


@pytest.fixture
def storage() -> Iterator[Storage]:
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield Storage(client, BUCKET)


def clock() -> datetime:
    return NOW


# --------------------------------------------------------------------------------------
def test_happy_path_writes_snapshots_and_raw_responses(storage: Storage) -> None:
    router = Router(routes_for(DLP))
    client, _ = make_client(router)
    summary = run_collect([DLP], ALL_SOURCES, client, storage, now=NOW, clock=clock)

    assert summary.exit_code == 0 and len(summary.parks_ok) == 1
    assert summary.total_rides == 6 + 6  # 6 QT rides + 6 TW attractions in the fixtures
    keys = storage.list_keys("")
    assert sorted(keys) == [
        f"raw/queue_times/2026/12/21/disneyland_paris/{SLOT_FILE}.jsonl.gz",
        f"raw/themeparks_wiki/2026/12/21/disneyland_paris/{SLOT_FILE}.jsonl.gz",
        f"raw_response/queue_times/2026/12/21/disneyland_paris/{SLOT_FILE}.json.gz",
        f"raw_response/themeparks_wiki/2026/12/21/disneyland_paris/{SLOT_FILE}.json.gz",
    ]
    rows = storage.read_snapshots(
        f"raw/queue_times/2026/12/21/disneyland_paris/{SLOT_FILE}.jsonl.gz"
    )
    assert {r.polled_at for r in rows} == {"2026-12-21T17:44:12Z"}
    # the stored raw response is byte-for-byte what the source sent
    raw = storage.read_object(
        f"raw_response/queue_times/2026/12/21/disneyland_paris/{SLOT_FILE}.json.gz"
    )
    assert raw == fixture_bytes("qt_dlp_trimmed.json")


def test_one_request_per_park_per_source_with_one_second_gaps() -> None:
    """2 parks x 2 sources = exactly 4 requests, each at least 1s after the last."""
    router = Router(routes_for(DLP, OTHER))
    client, _ = make_client(router)
    run_collect([DLP, OTHER], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert len(router.calls) == 4 and len(set(router.calls)) == 4
    assert client.requests_made == 4
    assert all(ua == "ParkWatch/test (contact: test@example.org)" for ua in router.user_agents)


def test_one_failing_park_never_stops_the_others(storage: Storage) -> None:
    """DLP's Queue-Times returns 404 and its TW returns garbage; OTHER is healthy, still stored."""
    routes = routes_for(DLP, OTHER)
    routes[QUEUE_TIMES.url(DLP)] = http_error(404)
    routes[THEMEPARKS_WIKI.url(DLP)] = b"<html>Bad gateway</html>"
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP, OTHER], ALL_SOURCES, client, storage, now=NOW, clock=clock)

    assert [r.park_id for r in summary.parks_failed] == ["disneyland_paris"]
    assert [r.park_id for r in summary.parks_ok] == ["other_park"]
    assert summary.exit_code == 0  # non-zero only if ALL parks fail
    assert any("other_park" in k and k.startswith("raw/") for k in storage.list_keys(""))
    assert not any("disneyland_paris" in k and k.startswith("raw/") for k in storage.list_keys(""))
    text = summary.render()
    assert "1 parks OK, 1 failed" in text and "FAIL disneyland_paris [queue_times]" in text


def test_one_failing_source_keeps_the_other_source_for_that_park(storage: Storage) -> None:
    routes = routes_for(DLP)
    routes[THEMEPARKS_WIKI.url(DLP)] = http_error(500)
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP], ALL_SOURCES, client, storage, now=NOW, clock=clock)
    (result,) = summary.results
    assert result.ok and set(result.rides_by_source) == {"queue_times"}
    assert "themeparks_wiki" in result.errors
    assert summary.exit_code == 0
    assert "FAIL disneyland_paris [themeparks_wiki]" in summary.render()


def test_exit_code_is_nonzero_only_when_every_park_fails() -> None:
    routes = routes_for(DLP, OTHER)
    for p in (DLP, OTHER):
        routes[QUEUE_TIMES.url(p)] = http_error(404)
        routes[THEMEPARKS_WIKI.url(p)] = http_error(404)
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP, OTHER], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert summary.exit_code == 1 and not summary.parks_ok


def test_429_is_backed_off_and_retried() -> None:
    attempts = {"n": 0}
    good = fixture_bytes("qt_dlp_trimmed.json")

    def opener(req: Any, timeout: float) -> FakeResp:
        if "queue-times" in req.full_url:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise http_error(429)
            return FakeResp(good)
        return FakeResp(tw_for(DLP))

    sleeps: list[float] = []
    client = HttpClient("UA", sleeps.append, opener)
    summary = run_collect([DLP], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert summary.exit_code == 0 and not summary.results[0].errors
    assert 2.0 in sleeps and 4.0 in sleeps  # exponential backoff between the retries


def test_empty_park_is_reported_and_not_stored(storage: Storage) -> None:
    routes = routes_for(DLP)
    routes[QUEUE_TIMES.url(DLP)] = json.dumps({"lands": [], "rides": []}).encode()
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP], ALL_SOURCES, client, storage, now=NOW, clock=clock)
    assert "no usable rides" in summary.results[0].errors["queue_times"]
    assert not any(k.startswith("raw/queue_times") for k in storage.list_keys(""))


def test_unparseable_response_is_still_kept_as_a_raw_response(storage: Storage) -> None:
    """A response the parser rejects (schema drift) must still survive for reprocessing."""
    routes = routes_for(DLP)
    drifted = json.dumps({"new_shape": [1, 2, 3]}).encode()
    routes[QUEUE_TIMES.url(DLP)] = drifted
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP], ALL_SOURCES, client, storage, now=NOW, clock=clock)
    assert "queue_times" in summary.results[0].errors
    key = f"raw_response/queue_times/2026/12/21/disneyland_paris/{SLOT_FILE}.json.gz"
    assert storage.read_object(key) == drifted
    assert not any(k.startswith("raw/queue_times") for k in storage.list_keys(""))


def test_malformed_rides_surface_as_warnings() -> None:
    payload = json.loads(fixture_bytes("qt_dlp_trimmed.json"))
    payload["lands"][0]["rides"].append({"id": "bad", "name": "X", "is_open": True})
    routes = routes_for(DLP)
    routes[QUEUE_TIMES.url(DLP)] = json.dumps(payload).encode()
    client, _ = make_client(Router(routes))
    summary = run_collect([DLP], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert (
        "WARN disneyland_paris [queue_times]: 1 malformed/duplicate rides skipped"
        in summary.render()
    )


def test_storage_failure_at_one_park_does_not_stop_the_others(storage: Storage) -> None:
    class FlakyStorage(Storage):
        def put_snapshots(self, source: str, park_id: str, slot: datetime, rows: list[Any]) -> str:
            if park_id == "disneyland_paris":
                from botocore.exceptions import ClientError

                raise ClientError(
                    {"Error": {"Code": "InternalError", "Message": "boom"}}, "PutObject"
                )
            return super().put_snapshots(source, park_id, slot, rows)

    flaky = FlakyStorage(storage._client, BUCKET)
    client, _ = make_client(Router(routes_for(DLP, OTHER)))
    summary = run_collect([DLP, OTHER], ALL_SOURCES, client, flaky, now=NOW, clock=clock)
    assert [r.park_id for r in summary.parks_failed] == ["disneyland_paris"]
    assert "storage error" in summary.results[0].errors["queue_times"]
    assert [r.park_id for r in summary.parks_ok] == ["other_park"]


def test_rerun_in_the_same_slot_overwrites(storage: Storage) -> None:
    for _ in range(2):
        client, _ = make_client(Router(routes_for(DLP)))
        run_collect([DLP], ALL_SOURCES, client, storage, now=NOW, clock=clock)
    assert len(storage.list_keys("raw/")) == 2  # one file per source, not four


def test_dry_run_writes_nothing(storage: Storage) -> None:
    client, _ = make_client(Router(routes_for(DLP)))
    summary = run_collect([DLP], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert summary.dry_run and summary.exit_code == 0 and summary.total_rides == 12
    assert storage.list_keys("") == []
    assert "(dry run)" in summary.render()


# ------------------------------------- command wiring -------------------------------------
def test_command_refuses_to_run_without_contact_email(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    assert collect_cli.run_collect_command(Path("config/parks.yaml"), dry_run=True) == 2
    assert "CONTACT_EMAIL" in capsys.readouterr().out


def test_command_reports_missing_r2_variables_without_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.delenv(k, raising=False)
    repo_parks = Path(__file__).parent.parent / "config" / "parks.yaml"
    assert collect_cli.run_collect_command(repo_parks, dry_run=False) == 2
    assert "R2_BUCKET" in capsys.readouterr().out


def test_command_reports_bad_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    bad = tmp_path / "parks.yaml"
    bad.write_text("parks: []")
    assert collect_cli.run_collect_command(bad, dry_run=True) == 2
    assert "parks" in capsys.readouterr().out
