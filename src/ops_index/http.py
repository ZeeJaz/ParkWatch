"""Polite HTTP client shared by `discover` and `collect`.

Rules from CLAUDE.md "Collector safety": a descriptive User-Agent that carries the contact email,
a 10s timeout, a 1s gap between requests, and backoff on 429/5xx. Retries are the backoff, so a
failing request can be attempted up to `MAX_RETRIES + 1` times; callers still make one logical
request per park per source per run.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from ops_index import __version__

REQUEST_DELAY_S = 1.0
TIMEOUT_S = 10
MAX_RETRIES = 3


class SourceUnreachable(RuntimeError):
    """The source could not be reached or gave a failing answer (timeout, connection error,
    429/5xx after retries, or a rejected request)."""


class SourceRejected(SourceUnreachable):
    """A permanent 4xx answer (404, 403...). It says something about this one URL, not about the
    source being down, so the collector's circuit breaker does not count it."""


def user_agent(contact: str | None) -> str:
    who = contact if contact else "contact email not configured; set CONTACT_EMAIL"
    return f"ParkWatch/{__version__} (independent research; {who})"


class HttpClient:
    """GET with a 1s gap between requests, a 10s timeout, and backoff on 429/5xx."""

    def __init__(
        self,
        ua: str,
        sleep: Callable[[float], None] = time.sleep,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        self.ua = ua
        self._sleep = sleep
        self._open = opener
        self._last = 0.0
        self.requests_made = 0

    def clone(self) -> HttpClient:
        """A fresh client with the same User-Agent, sleep and opener but its own 1s pacing clock.

        The collector gives each source its own clone and runs the sources in parallel. Each
        source is a different host, so every host still sees one request at a time, 1s apart.
        """
        return HttpClient(self.ua, self._sleep, self._open)

    def get_bytes(self, url: str) -> bytes:
        """Return the response body exactly as received (needed to store raw responses)."""
        last_err: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            wait = REQUEST_DELAY_S - (time.monotonic() - self._last)
            if self._last and wait > 0:
                self._sleep(wait)
            if attempt:
                self._sleep(2.0**attempt)  # 2s, 4s, 8s
            req = urllib.request.Request(
                url, headers={"User-Agent": self.ua, "Accept": "application/json"}
            )
            self._last = time.monotonic()
            self.requests_made += 1
            try:
                with self._open(req, timeout=TIMEOUT_S) as resp:
                    body: bytes = resp.read()
                    return body
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 429 or e.code >= 500:
                    continue
                raise SourceRejected(f"{url}: HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = e
                continue
        raise SourceUnreachable(f"{url}: {last_err}")

    def get_json(self, url: str) -> Any:
        body = self.get_bytes(url)
        try:
            return json.loads(body)
        except json.JSONDecodeError as e:
            raise SourceUnreachable(f"{url}: response is not valid JSON ({e})") from e
