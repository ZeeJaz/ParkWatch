"""Collector tests: failure isolation, request counts, exit codes, storage layout, dry run."""

import itertools
import json
import threading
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
from ops_index.http import HttpClient, SourceUnreachable
from ops_index.sources import ALL_SOURCES, QUEUE_TIMES, THEMEPARKS_WIKI
from ops_index.storage import Storage

FIX = Path(__file__).parent / "fixtures"
BUCKET = "ops-index-data"
DLP_TW = "dae968d5-630d-4719-8b06-3d107e944401"
NOW = datetime(2026, 12, 21, 17, 44, 12, tzinfo=UTC)  # slot 17:37
SLOT_FILE = "1737"


def park(key: str, qt: int, tw: str) -> Park:
    return Park(key, key.title(), "XX", qt, tw, "Europe/Paris", 48.0, 2.0, "europe")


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


def test_one_request_per_park_per_source() -> None:
    """2 parks x 2 sources = exactly 4 requests, all distinct, each with the contact User-Agent.
    The template client makes none itself: each source thread uses its own clone."""
    router = Router(routes_for(DLP, OTHER))
    client, _ = make_client(router)
    run_collect([DLP, OTHER], ALL_SOURCES, client, None, now=NOW, clock=clock)
    assert len(router.calls) == 4 and len(set(router.calls)) == 4
    assert client.requests_made == 0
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


# ------------------------------ operating window, breaker, deadline ------------------------------
def test_parks_outside_their_window_are_not_polled() -> None:
    """17:44 UTC is 17:44 in London (in window) and 18:44 in Paris (in window); at 03:00 UTC both
    are out, so no requests may be made at all and the run still succeeds."""
    from ops_index.schedule import default_window

    router = Router(routes_for(DLP, OTHER))
    client, _ = make_client(router)
    night = datetime(2026, 12, 21, 3, 3, tzinfo=UTC)
    summary = run_collect(
        [DLP, OTHER], ALL_SOURCES, client, None, now=night, clock=clock, window=default_window
    )
    assert router.calls == [] and summary.results == []
    assert summary.outside_window == ["disneyland_paris", "other_park"]
    assert summary.exit_code == 0
    assert "2 outside window" in summary.render()


def test_window_is_per_park_in_local_time() -> None:
    """At 22:37 UTC in winter Paris is 23:37 (out) but a London park is 22:37 (in)."""
    from ops_index.schedule import default_window

    london = Park(
        "london_park",
        "L",
        "UK",
        98,
        "22222222-2222-2222-2222-222222222222",
        "Europe/London",
        51.0,
        0.0,
        "No",
    )
    router = Router(routes_for(DLP, london))
    client, _ = make_client(router)
    when = datetime(2026, 12, 21, 22, 37, tzinfo=UTC)
    summary = run_collect(
        [DLP, london], ALL_SOURCES, client, None, now=when, clock=clock, window=default_window
    )
    assert [r.park_id for r in summary.results] == ["london_park"]
    assert summary.outside_window == ["disneyland_paris"]
    assert len(router.calls) == 2


def test_ignore_window_polls_everything() -> None:
    router = Router(routes_for(DLP))
    client, _ = make_client(router)
    night = datetime(2026, 12, 21, 3, 3, tzinfo=UTC)
    summary = run_collect(
        [DLP], ALL_SOURCES, client, None, now=night, clock=clock, window=lambda _p, _s: True
    )
    assert len(router.calls) == 2 and summary.exit_code == 0


def many_parks(n: int) -> list[Park]:
    return [park(f"park_{i}", 100 + i, f"{i:08d}-0000-0000-0000-000000000000") for i in range(n)]


def test_dead_source_trips_the_breaker_after_three_parks() -> None:
    """Queue-Times is down for every park. After 3 consecutive unreachable parks it is skipped for
    the rest of the run, so only 3 x 4 attempts are spent on it, while ThemeParks.wiki is still
    polled for all 10 parks and every park is still stored from the working source."""
    parks = many_parks(10)
    routes = routes_for(*parks)
    for p in parks:
        routes[QUEUE_TIMES.url(p)] = urllib.error.URLError("connection refused")
    router = Router(routes)
    client, _ = make_client(router)
    summary = run_collect(
        parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True
    )
    qt_calls = [c for c in router.calls if "queue-times" in c]
    tw_calls = [c for c in router.calls if "themeparks" in c]
    assert len(qt_calls) == 3 * 4  # 3 parks x (1 try + 3 retries), then the breaker opens
    assert len(tw_calls) == 10
    assert len(summary.parks_ok) == 10 and summary.exit_code == 0
    assert "skipped: source unreachable" in summary.results[9].errors["queue_times"]


def test_breaker_resets_after_a_success() -> None:
    """Down, down, OK, down, down: never three in a row, so the breaker never opens."""
    parks = many_parks(5)
    routes = routes_for(*parks)
    for i in (0, 1, 3, 4):
        routes[QUEUE_TIMES.url(parks[i])] = urllib.error.URLError("down")
    router = Router(routes)
    client, _ = make_client(router)
    run_collect(parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True)
    assert len([c for c in router.calls if "queue-times" in c]) == 4 * 4 + 1


def test_park_specific_errors_do_not_trip_the_breaker() -> None:
    """404s and parse failures are about one park, not the source, so 6 of them must not open it."""
    parks = many_parks(8)
    routes = routes_for(*parks)
    for p in parks[:6]:
        routes[QUEUE_TIMES.url(p)] = http_error(404)
    router = Router(routes)
    client, _ = make_client(router)
    summary = run_collect(
        parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True
    )
    assert len([c for c in router.calls if "queue-times" in c]) == 8  # all still attempted
    assert len(summary.parks_ok) == 8


def test_deadline_stops_new_requests_and_still_reports() -> None:
    """Fake clock: each request advances time 100s. With a 250s deadline the first 3 requests
    run, then the rest are recorded as skipped and the summary is still returned."""
    parks = many_parks(6)
    router = Router(routes_for(*parks))
    ticks = {"t": 0.0}

    def monotonic() -> float:
        return ticks["t"]

    class SlowRouter(Router):
        def __call__(self, req: Any, timeout: float) -> FakeResp:
            ticks["t"] += 100.0
            return super().__call__(req, timeout)

    slow = SlowRouter(routes_for(*parks))
    client = HttpClient("UA", lambda _s: None, slow)
    summary = run_collect(
        parks,
        ALL_SOURCES,
        client,
        None,
        now=NOW,
        clock=clock,
        window=lambda _p, _s: True,
        monotonic=monotonic,
        deadline_s=250.0,
    )
    assert len(slow.calls) == 3
    assert len(summary.results) == 6  # every park is still listed
    assert "run deadline exceeded" in summary.results[5].errors["queue_times"]
    assert router.calls == []


def test_all_polled_parks_failing_is_nonzero_even_with_some_outside_window() -> None:
    routes = routes_for(DLP)
    routes[QUEUE_TIMES.url(DLP)] = http_error(404)
    routes[THEMEPARKS_WIKI.url(DLP)] = http_error(404)
    client, _ = make_client(Router(routes))
    far = park("far_park", 5, "55555555-5555-5555-5555-555555555555")
    summary = run_collect(
        [DLP, far],
        ALL_SOURCES,
        client,
        None,
        now=NOW,
        clock=clock,
        window=lambda p, _s: p.key == "disneyland_paris",
    )
    assert summary.exit_code == 1 and summary.outside_window == ["far_park"]


def test_unreachable_import_is_the_circuit_breaker_signal() -> None:
    assert issubclass(SourceUnreachable, RuntimeError)


# ------------------------------ parallel sources (ADR-009 step 1) ------------------------------
class TimedRouter(Router):
    """Records (thread name, host, start time) for each request, with a real delay, so the pacing
    and parallelism below are measured on a real clock, not assumed."""

    def __init__(self, routes: dict[str, bytes | Exception], delay_s: float = 0.0) -> None:
        super().__init__(routes)
        self.delay_s = delay_s
        self.log: list[tuple[str, str, float]] = []
        self._lock = threading.Lock()

    def __call__(self, req: Any, timeout: float) -> FakeResp:
        import time as _time

        host = "qt" if "queue-times" in req.full_url else "tw"
        with self._lock:
            self.log.append((threading.current_thread().name, host, _time.monotonic()))
        if self.delay_s:
            _time.sleep(self.delay_s)
        with self._lock:
            return super().__call__(req, timeout)


def test_each_source_keeps_one_second_between_its_own_requests() -> None:
    """Real clock, 3 parks per source.

    Per host: consecutive requests start >= 1s apart (CLAUDE.md).
    Across hosts: the two sources overlap in time. The second source's first request starts
    within 0.5s of the first source's, not 1s after it. That is only possible with a pacing
    clock per source, so this fails if the sources share one client."""
    import time as _time

    parks = many_parks(3)
    router = TimedRouter(routes_for(*parks))
    client = HttpClient("UA", _time.sleep, router)
    run_collect(parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True)
    first = {}
    for host in ("qt", "tw"):
        starts = [t for _, h, t in router.log if h == host]
        assert len(starts) == 3
        gaps = [b - a for a, b in itertools.pairwise(starts)]
        assert all(g >= 0.99 for g in gaps), f"{host} gaps {gaps}"
        first[host] = starts[0]
    assert abs(first["qt"] - first["tw"]) < 0.5, f"sources did not overlap: {first}"


def test_the_two_sources_run_in_parallel_threads() -> None:
    """Each request takes 0.3s and each source has 4 parks. Sequentially that is 8 x 0.3 = 2.4s of
    request time plus 6 x 1s of pacing (8.4s or more). In parallel each source needs 4 x 0.3 + 3 x 1
    = 4.2s, so the whole run must finish well under 8s, and on two different threads."""
    import time as _time

    parks = many_parks(4)
    router = TimedRouter(routes_for(*parks), delay_s=0.3)
    client = HttpClient("UA", _time.sleep, router)
    t0 = _time.monotonic()
    summary = run_collect(
        parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True
    )
    elapsed = _time.monotonic() - t0
    assert summary.exit_code == 0 and len(summary.parks_ok) == 4
    assert elapsed < 7.0, f"took {elapsed:.1f}s: sources did not overlap"
    threads = {(name, host) for name, host, _ in router.log}
    assert len({name for name, _ in threads}) == 2  # one thread per source
    assert all(len({h for n, h in threads if n == name}) == 1 for name, _ in threads)


def test_a_dead_source_does_not_slow_or_stop_the_other_source() -> None:
    """Queue-Times always times out; ThemeParks.wiki still stores every park."""
    parks = many_parks(5)
    routes = routes_for(*parks)
    for p in parks:
        routes[QUEUE_TIMES.url(p)] = urllib.error.URLError("timed out")
    client, _ = make_client(Router(routes))
    summary = run_collect(
        parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True
    )
    assert len(summary.parks_ok) == 5
    assert all(set(r.rides_by_source) == {"themeparks_wiki"} for r in summary.results)


def test_results_keep_config_order_whatever_order_threads_finish() -> None:
    parks = many_parks(6)
    client, _ = make_client(Router(routes_for(*parks)))
    summary = run_collect(
        parks, ALL_SOURCES, client, None, now=NOW, clock=clock, window=lambda _p, _s: True
    )
    assert [r.park_id for r in summary.results] == [p.key for p in parks]


def test_both_sources_merge_into_one_result_per_park(storage: Storage) -> None:
    client, _ = make_client(Router(routes_for(DLP, OTHER)))
    summary = run_collect([DLP, OTHER], ALL_SOURCES, client, storage, now=NOW, clock=clock)
    for r in summary.results:
        assert r.rides_by_source == {"queue_times": 6, "themeparks_wiki": 6}
        assert r.errors == {} and r.not_covered == []


def test_a_park_a_source_does_not_list_is_not_covered_not_failed(storage: Storage) -> None:
    """A ThemeParks.wiki-only park (queue_times_id None): no Queue-Times request is made, the park
    is stored from ThemeParks.wiki, and the summary says 'not covered' instead of FAIL."""
    tw_only = Park(
        "tw_only", "TW only", "SG", None, "33333333-3333-3333-3333-333333333333",
        "Asia/Singapore", 1.25, 103.8, "asia",
    )  # fmt: skip
    routes = routes_for(DLP)
    routes[THEMEPARKS_WIKI.url(tw_only)] = tw_for(tw_only)
    router = Router(routes)
    client, _ = make_client(router)
    summary = run_collect(
        [DLP, tw_only], ALL_SOURCES, client, storage, now=NOW, clock=clock,
        window=lambda _p, _s: True,
    )  # fmt: skip
    r = {x.park_id: x for x in summary.results}["tw_only"]
    assert r.ok and r.not_covered == ["queue_times"] and "queue_times" not in r.errors
    assert not any("/parks/None/" in c for c in router.calls)
    assert len(router.calls) == 3  # DLP x 2 sources + tw_only x 1
    text = summary.render()
    assert "NOTE queue_times: does not list 1 polled park" in text and "FAIL tw_only" not in text


def test_an_unexpected_bug_in_a_source_thread_is_raised_not_hidden() -> None:
    from ops_index.sources.base import Source

    def explode(_payload: Any, _park: Park, _polled: str) -> Any:
        raise RuntimeError("parser bug")

    broken = Source("themeparks_wiki", THEMEPARKS_WIKI.url, explode)
    client, _ = make_client(Router(routes_for(DLP)))
    with pytest.raises(RuntimeError, match="parser bug"):
        run_collect([DLP], [QUEUE_TIMES, broken], client, None, now=NOW, clock=clock)
