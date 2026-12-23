"""Command-line entry point: `ops-index <command>`.

Commands: discover, collect, schedules, health. The rest named in PLAN §4 arrive later.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from ops_index import __version__
from ops_index.config import REGIONS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ops-index",
        description="ParkWatch tooling.",
    )
    parser.add_argument("--version", action="version", version=f"ops-index {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    discover = sub.add_parser(
        "discover",
        help="Check that every configured park is still listed by each source; write coverage.",
        description=(
            "Looks up every park in config/parks.yaml in each source by its configured ID, counts "
            "the rides it lists and the days of published hours, and lists parks the sources "
            "carry that we don't collect. One request per park per endpoint, 1 second apart. "
            "Exits 1 if any configured park is no longer listed. Needs live network access."
        ),
    )
    discover.add_argument(
        "--output",
        type=Path,
        default=Path("docs/coverage.md"),
        help="Where to write the coverage report (default: docs/coverage.md).",
    )
    discover.add_argument(
        "--region",
        choices=sorted(REGIONS),
        default=None,
        help="Only this region (default: every region).",
    )
    discover.add_argument(
        "--parks",
        type=Path,
        default=Path("config/parks.yaml"),
        help="Park configuration (default: config/parks.yaml).",
    )

    collect = sub.add_parser(
        "collect",
        help="Poll every configured park from every source and store the snapshots.",
        description=(
            "One polling run. Needs CONTACT_EMAIL (sent in the User-Agent) and, unless "
            "--dry-run, the R2_* environment variables. Exits non-zero only if every park fails."
        ),
    )
    collect.add_argument(
        "--parks",
        type=Path,
        default=Path("config/parks.yaml"),
        help="Park configuration (default: config/parks.yaml).",
    )
    collect.add_argument(
        "--ignore-window",
        action="store_true",
        help="Poll every park regardless of its local operating window (for manual runs).",
    )
    collect.add_argument(
        "--dry-run",
        action="store_true",
        help="Make the live requests and parse them, but write nothing to storage.",
    )

    schedules = sub.add_parser(
        "schedules",
        help="Fetch and store each park's published operating hours (does not change polling).",
        description=(
            "Fetches the next ~30 days of ThemeParks.wiki operating hours for every configured "
            "park (one request per park, 1 second apart) and stores them. Needs CONTACT_EMAIL "
            "and, unless --dry-run, the R2_* environment variables. Exits non-zero only if "
            "every park fails."
        ),
    )
    schedules.add_argument(
        "--dry-run",
        action="store_true",
        help="Make the live requests and parse them, but write nothing to storage.",
    )
    schedules.add_argument(
        "--parks",
        type=Path,
        default=Path("config/parks.yaml"),
        help="Park configuration (default: config/parks.yaml).",
    )

    health = sub.add_parser(
        "health",
        help="Check K6 data completeness for a day; exit 10 if any park is under 90%%.",
        description=(
            "Counts stored snapshot files against the expected 15-minute poll slots for each "
            "park's local day. Needs the R2_* environment variables. Exit codes: 0 healthy, "
            "10 gaps found (see --report-file), 1 the check could not run, 2 configuration error."
        ),
    )
    health.add_argument(
        "--date",
        type=date.fromisoformat,
        default=None,
        help="Local date to check, YYYY-MM-DD (default: yesterday, UTC).",
    )
    health.add_argument(
        "--not-before",
        type=date.fromisoformat,
        default=None,
        help="Do not check days before this date (the first full day of collection).",
    )
    health.add_argument(
        "--report-file",
        type=Path,
        default=None,
        help="Write the Markdown report here when problems are found.",
    )
    health.add_argument(
        "--parks",
        type=Path,
        default=Path("config/parks.yaml"),
        help="Park configuration (default: config/parks.yaml).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "discover":
        from ops_index.discover import run_discover

        return run_discover(args.output, args.parks, args.region)
    if args.command == "collect":
        from ops_index.collect_cli import run_collect_command

        return run_collect_command(args.parks, args.dry_run, args.ignore_window)
    if args.command == "schedules":
        from ops_index.schedules_cli import run_schedules_command

        return run_schedules_command(args.parks, args.dry_run)
    if args.command == "health":
        from ops_index.health_cli import run_health_command

        return run_health_command(args.parks, args.date, args.not_before, args.report_file)
    parser.error(f"unknown command {args.command!r}")
    return 2  # pragma: no cover  (parser.error exits)


if __name__ == "__main__":
    sys.exit(main())
