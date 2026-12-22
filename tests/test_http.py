import urllib.error
from typing import Any

import pytest

from ops_index.http import HttpClient, SourceRejected, SourceUnreachable


def err(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "e", {}, None)  # type: ignore[arg-type]


def client_raising(exc: Exception) -> HttpClient:
    def opener(req: Any, timeout: float) -> Any:
        raise exc

    return HttpClient("UA", lambda _s: None, opener)


@pytest.mark.parametrize("code", [400, 403, 404, 410])
def test_permanent_4xx_is_rejected_not_retried(code: int) -> None:
    c = client_raising(err(code))
    with pytest.raises(SourceRejected):
        c.get_bytes("http://x")
    assert c.requests_made == 1


@pytest.mark.parametrize(
    "exc", [err(429), err(500), err(503), urllib.error.URLError("down"), TimeoutError()]
)
def test_transient_failures_are_unreachable_not_rejected(exc: Exception) -> None:
    c = client_raising(exc)
    with pytest.raises(SourceUnreachable) as info:
        c.get_bytes("http://x")
    assert not isinstance(info.value, SourceRejected)
    assert c.requests_made == 4  # first try + 3 retries
