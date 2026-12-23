"""Schedule fetch tests: failure isolation, empty schedules, idempotence, request politeness."""

import json
import urllib.error
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto import mock_aws

from ops_index import schedules_cli
from ops_index.config import Park
from ops_index.fetch_schedules import run_schedules
from ops_index.http import HttpClient
from ops_index.sources import themeparks_wiki_schedule as src
from ops_index.storage import Storage, schedule_key, schedule_raw_key

FIX = Path(__file__).parent / "fixtures"
BUCKET = "ops-index-data"
NOW = datetime(2026, 12, 23, 14, 3, 9, tzinfo=UTC)
TODAY = NOW.date()


def park(key: str, tw_id: str, tz: str = "Europe/Paris") -> Park:
    return Park(key, key, "XX", 1, tw_id, tz, 0.0, 0.0, "europe")


DLP = park("disneyland_paris", "dae968d5-630d-4719-8b06-3d107e944401")
THORPE = park("thorpe_park", "b08d9272-d070-4580-9fcd-375270b191a7", "Europe/London")
ALTON = park("alton_towers", "0d8ea921-37b1-4a9a-b8ef-5b45afea847b", "Europe/London")

BODIES = {
    DLP.key: (FIX / "tw_schedule_dlp_overnight.json").read_bytes(),
    THORPE.key: (FIX / "tw_schedule_thorpe_empty.json").read_bytes(),
    ALTON.key: (FIX / "tw_schedule_alton_gmt.json").read_bytes(),
}


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "err", {}, None)  # type: ignore[arg-type]


class FakeResp:
    def __init__(self, body: bytes) -> None:
        self._b = body

    def read(self) -> bytes:
        return self._b

    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


class Router:
    def __init__(self, routes: dict[str, bytes | Exception]) -> None:
        self.routes, self.calls = routes, []  # type: ignore[var-annotated]

    def __call__(self, req: Any, timeout: float) -> FakeResp:
        self.calls.append((req.full_url, req.get_header("User-agent")))
        item = self.routes[req.full_url]
        if isinstance(item, Exception):
            raise item
        return FakeResp(item)


def routes(*parks: Park) -> dict[str, bytes | Exception]:
    return {src.url(p): BODIES[p.key] for p in parks}


def client(router: Router) -> HttpClient:
    return HttpClient("ParkWatch/test (contact: test@example.org)", lambda _s: None, router)


@pytest.fixture
def storage() -> Iterator[Storage]:
    with mock_aws():
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket=BUCKET)
        yield Storage(c, BUCKET)


def clock() -> datetime:
    return NOW


def test_happy_path_stores_parsed_and_raw_and_counts(storage: Storage) -> None:
    """DLP fixture: 6 entries over 3 dates (3 OPERATING days).
    Thorpe: empty. Alton: 1 entry on 1 day."""
    r = Router(routes(DLP, THORPE, ALTON))
    s = run_schedules([DLP, THORPE, ALTON], client(r), storage, clock=clock)
    assert s.exit_code == 0 and len(s.parks_ok) == 3 and not s.parks_failed
    by = {p.park_id: p for p in s.results}
    assert (by["disneyland_paris"].entries, by["disneyland_paris"].operating_days) == (6, 3)
    assert (by["thorpe_park"].entries, by["thorpe_park"].operating_days) == (0, 0)
    assert (by["alton_towers"].entries, by["alton_towers"].operating_days) == (1, 1)
    assert sorted(storage.list_keys("")) == sorted(
        [schedule_key("themeparks_wiki", p.key, TODAY) for p in (DLP, THORPE, ALTON)]
        + [schedule_raw_key("themeparks_wiki", p.key, TODAY) for p in (DLP, THORPE, ALTON)]
    )
    text = s.render()
    assert "3 parks OK (2 with published hours, 1 empty), 0 failed" in text
    assert "NOTE thorpe_park: no published hours" in text


def test_stored_record_is_readable_and_keeps_the_offsets(storage: Storage) -> None:
    run_schedules([DLP], client(Router(routes(DLP))), storage, clock=clock)
    rec = storage.read_schedule(schedule_key("themeparks_wiki", DLP.key, TODAY))
    assert rec.park_id == "disneyland_paris" and rec.fetched_at == "2026-12-23T14:03:09Z"
    assert rec.schedule_source == "official" and len(rec.entries) == 6
    nye = next(e for e in rec.entries if e.type == "OPERATING" and e.date == "2026-12-31")
    assert nye.closes_at_local == "2027-01-01T01:00:00+01:00"


def test_empty_schedule_is_stored_so_it_is_distinguishable_from_a_failed_fetch(
    storage: Storage,
) -> None:
    run_schedules([THORPE], client(Router(routes(THORPE))), storage, clock=clock)
    rec = storage.read_schedule(schedule_key("themeparks_wiki", THORPE.key, TODAY))
    assert rec.entries == ()


def test_raw_response_is_stored_unchanged(storage: Storage) -> None:
    run_schedules([DLP], client(Router(routes(DLP))), storage, clock=clock)
    raw = storage.read_object(schedule_raw_key("themeparks_wiki", DLP.key, TODAY))
    assert raw == BODIES[DLP.key]


def test_one_request_per_park_with_the_contact_user_agent() -> None:
    r = Router(routes(DLP, THORPE, ALTON))
    run_schedules([DLP, THORPE, ALTON], client(r), None, clock=clock)
    assert len(r.calls) == 3 and len({url for url, _ in r.calls}) == 3
    assert all(ua == "ParkWatch/test (contact: test@example.org)" for _, ua in r.calls)


def test_one_failing_park_never_stops_the_others(storage: Storage) -> None:
    rt = routes(DLP, THORPE, ALTON)
    rt[src.url(DLP)] = http_error(404)
    s = run_schedules([DLP, THORPE, ALTON], client(Router(rt)), storage, clock=clock)
    assert [p.park_id for p in s.parks_failed] == ["disneyland_paris"]
    assert [p.park_id for p in s.parks_ok] == ["thorpe_park", "alton_towers"]
    assert s.exit_code == 0 and "FAIL disneyland_paris" in s.render()
    assert not any(
        "disneyland_paris" in k and k.startswith("schedules/") for k in storage.list_keys("")
    )


def test_exit_code_is_nonzero_only_when_every_park_fails() -> None:
    rt: dict[str, bytes | Exception] = {src.url(p): http_error(404) for p in (DLP, ALTON)}
    s = run_schedules([DLP, ALTON], client(Router(rt)), None, clock=clock)
    assert s.exit_code == 1


def test_unparseable_response_is_kept_raw_but_not_stored_as_a_schedule(storage: Storage) -> None:
    rt = routes(DLP)
    drifted = json.dumps({"new_shape": []}).encode()
    rt[src.url(DLP)] = drifted
    s = run_schedules([DLP], client(Router(rt)), storage, clock=clock)
    assert s.parks_failed and "no 'schedule' list" in (s.results[0].error or "")
    assert storage.read_object(schedule_raw_key("themeparks_wiki", DLP.key, TODAY)) == drifted
    assert not any(k.startswith("schedules/") for k in storage.list_keys(""))


def test_malformed_entries_surface_as_warnings() -> None:
    body = json.loads(BODIES[ALTON.key])
    body["schedule"].append({"date": "2026-12-24", "type": "OPERATING", "openingTime": "10:00"})
    s = run_schedules(
        [ALTON], client(Router({src.url(ALTON): json.dumps(body).encode()})), None, clock=clock
    )
    assert "WARN alton_towers: 1 malformed/duplicate entries skipped" in s.render()


def test_rerun_on_the_same_day_overwrites_and_a_new_day_adds_a_file(storage: Storage) -> None:
    for _ in range(2):
        run_schedules([ALTON], client(Router(routes(ALTON))), storage, clock=clock)
    assert len([k for k in storage.list_keys("schedules/")]) == 1
    tomorrow = datetime(2026, 12, 24, 14, 3, 9, tzinfo=UTC)
    run_schedules([ALTON], client(Router(routes(ALTON))), storage, clock=lambda: tomorrow)
    assert len(storage.list_keys("schedules/")) == 2  # yesterday's file is kept, never rewritten


def test_dead_source_trips_the_breaker_after_three_parks() -> None:
    parks = [park(f"p{i}", f"{i:08d}-0000-0000-0000-000000000000") for i in range(8)]
    rt: dict[str, bytes | Exception] = {src.url(p): urllib.error.URLError("down") for p in parks}
    r = Router(rt)
    s = run_schedules(parks, client(r), None, clock=clock)
    assert len(r.calls) == 3 * 4  # 3 parks x (1 try + 3 retries), then skipped
    assert "skipped: source unreachable" in (s.results[7].error or "")
    assert s.exit_code == 1 and len(s.results) == 8


def test_permanent_4xx_does_not_trip_the_breaker() -> None:
    parks = [park(f"p{i}", f"{i:08d}-0000-0000-0000-000000000000") for i in range(6)]
    rt: dict[str, bytes | Exception] = {src.url(p): http_error(404) for p in parks}
    r = Router(rt)
    run_schedules(parks, client(r), None, clock=clock)
    assert len(r.calls) == 6


def test_deadline_stops_new_requests_and_still_reports() -> None:
    parks = [park(f"p{i}", f"{i:08d}-0000-0000-0000-000000000000") for i in range(5)]
    ticks = {"t": 0.0}

    class Slow(Router):
        def __call__(self, req: Any, timeout: float) -> FakeResp:
            ticks["t"] += 100.0
            return FakeResp(BODIES[ALTON.key].replace(ALTON.themeparks_wiki_id.encode(), b"x"))

    s = run_schedules(
        parks, client(Slow({})), None, clock=clock, monotonic=lambda: ticks["t"], deadline_s=250.0
    )
    assert len(s.results) == 5
    assert "run deadline exceeded" in (s.results[4].error or "")


# ------------------------------------ command wiring ------------------------------------
def test_command_refuses_without_contact_email(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    assert schedules_cli.run_schedules_command(Path("config/parks.yaml"), dry_run=True) == 2
    assert "CONTACT_EMAIL" in capsys.readouterr().out


def test_command_names_missing_r2_variables(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.delenv(k, raising=False)
    repo_parks = Path(__file__).parent.parent / "config" / "parks.yaml"
    assert schedules_cli.run_schedules_command(repo_parks, dry_run=False) == 2
    assert "R2_BUCKET" in capsys.readouterr().out
