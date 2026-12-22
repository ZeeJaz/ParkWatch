"""Wiring for `ops-index health`: environment, config, exit codes.

Exit codes: 0 healthy (or day not checked), 10 problems found (report written), 3 configuration
error (missing R2_* variables or a bad parks file), 1 the check could not read storage.
2 is left to argparse, which uses it for bad command-line input such as a mistyped --date, so
each failure has its own code and the workflow can say which one happened without copying any
command output (which could contain the account ID) into a public issue. The workflow turns 10
into a GitHub issue, and 1 or 2 into an issue plus a failed job: a check that cannot run means
nobody is watching the collector.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from ops_index.config import ConfigError, load_parks
from ops_index.health import check_day, default_check_date, render_report
from ops_index.sources import ALL_SOURCES
from ops_index.storage import Storage, StorageConfigError

EXIT_OK = 0
EXIT_CHECK_FAILED = 1
EXIT_CONFIG_ERROR = 3
EXIT_PROBLEMS = 10


def run_health_command(
    parks_path: Path,
    day: date | None,
    not_before: date | None,
    report_file: Path | None,
) -> int:
    if day is None:
        # --not-before only guards the automatic "yesterday" check. An explicit --date means the
        # owner asked for that day, so it is always checked (this is how the alert path is tested).
        day = default_check_date()
        if not_before and day < not_before:
            print(f"health: {day} is before collection start ({not_before}); not checked.")
            return EXIT_OK
    try:
        parks = load_parks(parks_path)
        storage = Storage.from_env(os.environ)
    except (ConfigError, StorageConfigError) as e:
        print(f"error: {e}")
        return EXIT_CONFIG_ERROR
    try:
        report = check_day(storage, parks, [s.name for s in ALL_SOURCES], day)
    except (BotoCoreError, ClientError) as e:
        print(f"error: could not read storage: {type(e).__name__}: {e}")
        return EXIT_CHECK_FAILED
    text = render_report(report)
    if report.healthy:
        print(f"health: {day}: all {len(report.parks)} parks at or above 90% completeness.")
        return EXIT_OK
    print(text)
    if report_file:
        report_file.write_text(text, encoding="utf-8")
    return EXIT_PROBLEMS
