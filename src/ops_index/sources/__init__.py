"""Data sources polled by the collector."""

from ops_index.sources.base import Source
from ops_index.sources.queue_times import SOURCE as QUEUE_TIMES
from ops_index.sources.themeparks_wiki import SOURCE as THEMEPARKS_WIKI

ALL_SOURCES: tuple[Source, ...] = (QUEUE_TIMES, THEMEPARKS_WIKI)

__all__ = ["ALL_SOURCES", "QUEUE_TIMES", "THEMEPARKS_WIKI", "Source"]
