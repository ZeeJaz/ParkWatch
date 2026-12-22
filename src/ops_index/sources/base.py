"""What every data source provides: a URL for a park, and a parser for its response."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ops_index.config import Park
from ops_index.models import ParseResult


@dataclass(frozen=True)
class Source:
    name: str  # the `source` column and the storage path segment
    url: Callable[[Park], str]
    # (decoded JSON, park, polled_at) -> rows. Raises ParseError on an unusable response.
    parse: Callable[[Any, Park, str], ParseResult]
